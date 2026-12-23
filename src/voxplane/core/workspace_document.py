"""Workspace manifests reference original files/archives, never temporary extracts."""
from voxplane.i18n import message as _msg
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
from itertools import groupby, zip_longest
from isotome_core.header_recovery import coalesce_observations, matches_header, valid_observation
from isotome_core.local_import import LocalImportSource
from isotome_core.source_identity import check_source_revision, file_revision
from pathlib import Path
from sys import float_info
from dataclasses import replace

from voxplane.core.dicom_scanner import (
    DicomFolderScanner, _build_series_from_map, _build_series_record, _instance_sort_key,
    is_legacy_capture_stack, series_gaps,
)
from voxplane.core.workspace_state import loads, MAX_DOCUMENT_BYTES
from voxplane.model import DicomFolderScanSnapshot, DicomPhaseRecord

# Stable on-disk protocol identifier; keep released workspaces readable in both directions.
FORMAT = "VoxenraWorkspace"
VERSION = 2
# Older readers ignore unknown series fields. Only documents that need the
# incomplete-source guard require a newer reader.
INCOMPLETE_VERSION = 3
MAX_TABS = 64


def instance_signature(instance):
    result = {key: getattr(instance, key, None) for key in (
        "sop_instance_uid", "rows", "columns", "number_of_frames",
        "image_position_patient", "image_orientation_patient", "pixel_spacing")}
    if instance.content_digest:
        result["content_digest"] = instance.content_digest
    if instance.frame_index is not None:
        result["frame_index"] = instance.frame_index
    if instance.file_identity[1] != instance.sop_instance_uid:
        result["media_storage_sop_instance_uid"] = instance.file_identity[1]
    return result


def _valid_digest(digest):
    return isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)


def _signature_file_identity(signature):
    uid = signature["sop_instance_uid"]
    return (uid, signature.get("media_storage_sop_instance_uid") or uid, signature.get("content_digest", ""))


class SourceDigests:
    """One content check per physical file per operation, even for multi-frame studies."""

    def __init__(self, previous=None, cancelled=lambda: False):
        self._previous = previous or {}
        self._seen = {}
        self.by_revision = {}
        self.archive_revisions = {}
        self._cancelled = cancelled

    def before_archive(self, path):
        # A surviving extract cannot establish that the outer archive still
        # exists or contains the same study once scanning has completed.
        self.archive_revisions[path] = file_revision(path)

    def verify_unchanged(self):
        # Earlier sources can change while hashing a later one or flushing a
        # large workspace. Check each physical file only once at publication.
        for path, revision in self._seen.items():
            self._check_cancelled()
            if file_revision(path) != revision:
                raise ValueError(_msg("results.changedSource"))
        _verify_sources(self.archive_revisions, self._cancelled)

    def _check_cancelled(self):
        if self._cancelled():
            from voxplane.core.local_import import ImportCancelled
            raise ImportCancelled(_msg("text.0421"))

    def _read(self, instance):
        self._check_cancelled()
        path = instance.path
        revision = check_source_revision(instance)
        digest = self._previous.get(revision)
        if not digest:
            with path.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            if file_revision(path) != revision:
                raise ValueError(_msg("results.changedSource"))
        return path, revision, digest

    def prepare(self, instances):
        # Only parallelize sizeable sets of new physical files. The caller
        # still validates each frame's scan revision and writes manifest order.
        pending = {}
        for item in instances:
            if item.path not in self._seen and item.source_revision not in self._previous:
                pending.setdefault(item.path, item)
        if len(pending) < 32:
            return

        def read_batch(batch):
            return [self._read(item) for item in batch]

        # Bound both open files and queued work, including when the input is
        # a large folder. Only this thread publishes results to the cache.
        files = list(pending.values())
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="workspace-hash") as pool:
            for start in range(0, len(files), 256):
                self._check_cancelled()
                end = min(start + 256, len(files))
                batches = (files[i:i + 8] for i in range(start, end, 8))
                for results in pool.map(read_batch, batches):
                    for path, revision, digest in results:
                        self.by_revision[revision] = digest
                        self._seen[path] = revision

    def digest(self, instance):
        if instance.path in self._seen:
            self._check_cancelled()
            revision = check_source_revision(instance, self._seen[instance.path])
            return self.by_revision[revision]
        path, revision, digest = self._read(instance)
        self.by_revision[revision] = digest
        self._seen[path] = revision
        return digest


def _resolve_signature(signature, candidates, digests):
    # Older documents may omit the file-meta UID and content digest. Compare
    # every candidate for this SOP/frame before accepting a unique match.
    matches = []
    for candidate in candidates:
        actual = instance_signature(candidate)
        if "media_storage_sop_instance_uid" not in signature:
            actual.pop("media_storage_sop_instance_uid", None)
        if "content_digest" not in signature:
            actual.pop("content_digest", None)
        else:
            actual["content_digest"] = digests.digest(candidate)
        if actual == signature:
            matches.append(candidate)
    return matches[0] if len(matches) == 1 else None


def _source_frame(instance):
    # Some exports reuse both SOP UIDs at each slice index across series.
    # A frame identity is unique within its source series, not across a
    # workspace or a set of linked phases. Keep the on-disk format intact.
    return instance.study_instance_uid, instance.series_instance_uid, instance.frame_identity


def source_manifest(series, store, document_path, *, digests=None):
    if digests is None:
        digests = SourceDigests()
    instances = {_source_frame(i): i for group in (series, *series.phases) for i in group.instances}
    paths = {store.source_for(i.path) for i in instances.values()}
    sources = []
    for source in sorted(paths):
        relative = ""
        try:
            relative = source.relative_to(Path(document_path).parent).as_posix()
        except ValueError:
            pass
        sources.append({"path": str(source), "relative": relative})
    digests.prepare(instances.values())
    result = {"uid": series.series_instance_uid, "sources": sources,
              "instances": [dict(instance_signature(i), content_digest=digests.digest(i))
                            for i in instances.values()]}
    # A retained archive can still contain the original damaged member. Bind
    # its observation to the digest-checked replacement, not just to SOP UIDs.
    repairs = [[index, item.repaired_observation] for index, item in enumerate(instances.values())
               if item.repaired_observation and matches_header(item, item.repaired_observation)]
    if repairs:
        result["repairedHeaders"] = repairs
    if gaps := series.unreadable_instances:
        # Broken siblings are not loadable sources. Retain their identities so
        # reopening just the good files cannot silently authorize reconstruction.
        source = series.instances[0]
        result["unreadableGroup"] = [source.study_instance_uid, source.series_instance_uid]
        result["unreadableInstances"] = [list(pair) for pair in gaps]
        if series.unreadable_evidence:
            result["unreadableEvidence"] = [list(item) for item in series.unreadable_evidence]
    if series.phases:
        indexes = {identity: index for index, identity in enumerate(instances)}
        result["phases"] = [{"identifier": phase.phase_identifier,
                             "instances": [indexes[_source_frame(i)] for i in phase.instances]}
                            for phase in series.phases]
    return result


def _gap_uid(uid):
    return (isinstance(uid, str) and len(uid) <= 128
            and (not uid or re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", uid) is not None))


def _possible_display_uid(uid):
    # MR and enhanced CT display IDs encode a 128-bit hash in decimal.
    match = re.fullmatch(r"2\.25\.(0|[1-9][0-9]{0,38})", uid)
    return match is not None and int(match[1]) < (1 << 128)


def _unreadable_instances(record):
    pairs = record.get("unreadableInstances", [])
    if (not isinstance(pairs, list) or len(pairs) > 100000
            or any(not isinstance(pair, list) or len(pair) != 2
                   or any(not _gap_uid(uid) for uid in pair) or bool(pair[0]) != bool(pair[1])
                   for pair in pairs)):
        raise ValueError(_msg("text.0215"))
    if "unreadableGroup" in record:
        group = record["unreadableGroup"]
        if (not pairs or not isinstance(group, list) or len(group) != 2
                or not group[1] or not all(map(_gap_uid, group))
                or (record["uid"] != group[1] and not _possible_display_uid(record["uid"]))):
            raise ValueError(_msg("text.0215"))
    if pairs and record.get("phases"):
        raise ValueError(_msg("import.incompleteSeries"))
    identities = tuple(tuple(pair) for pair in pairs)
    observations = record.get("unreadableEvidence", [])
    if not isinstance(observations, list) or len(observations) > 100000:
        raise ValueError(_msg("text.0215"))
    known = set(identities)
    for item in observations:
        if (not isinstance(item, list) or len(item) != 3 or not valid_observation(item[2])
                or not all(isinstance(uid, str) for uid in item[:2]) or tuple(item[:2]) not in known):
            raise ValueError(_msg("text.0215"))
    # A v3 document without a failure digest cannot distinguish the original
    # gap from another damaged object seen during relocation under the same UIDs.
    if ("", "") not in known and known.difference(tuple(item[:2]) for item in observations):
        return (*identities, ("", ""))
    return identities


def _repair_proofs(record):
    entries = record.get("repairedHeaders", [])
    signatures = record["instances"]
    if not isinstance(entries, list) or len(entries) > len(signatures):
        raise ValueError(_msg("text.0215"))
    proofs = {}
    for entry in entries:
        if (not isinstance(entry, list) or len(entry) != 2 or type(entry[0]) is not int
                or not 0 <= entry[0] < len(signatures) or entry[0] in proofs
                or not _valid_digest(signatures[entry[0]].get("content_digest"))
                or not valid_observation(entry[1], require_header=True)):
            raise ValueError(_msg("text.0215"))
        proofs[entry[0]] = entry[1]
    return proofs


def _gap_group(record, resolved):
    """Resolve the original DICOM group even if only part of a saved row survived."""
    verified = {(item.study_instance_uid, item.series_instance_uid) for item in resolved if item is not None}
    if len(verified) > 1:
        raise ValueError(_msg("results.changedSource"))
    if saved := record.get("unreadableGroup"):
        if verified and tuple(saved) not in verified:
            raise ValueError(_msg("results.changedSource"))
        return tuple(saved)
    if verified:
        return verified.pop()
    # Earlier v3 manifests only stored the display UID. MR and enhanced CT
    # groups may be identified by a 128-bit hash under the 2.25 namespace.
    # A possible display alias cannot identify missing DICOM source files.
    uid = record["uid"]
    if uid and _gap_uid(uid) and not _possible_display_uid(uid):
        return "", uid
    return None


def _pending_gaps(document):
    """Unmatched headers have no display row. Keep only scanner UIDs and evidence hashes."""
    sources = document.get("pendingSources", [])
    evidence = document.get("pendingEvidence", [])
    if any(not isinstance(items, list) or len(items) > 100000 for items in (sources, evidence)):
        raise ValueError(_msg("text.0215"))
    known = set()
    for item in sources:
        # The study can be missing. The scanner uses a pair of empty SOP UIDs
        # for an unknown object and for collisions requiring a fresh import.
        if (not isinstance(item, list) or len(item) != 4 or not item[1]
                or not all(map(_gap_uid, item))
                or bool(item[2]) != bool(item[3]) or tuple(item) in known):
            raise ValueError(_msg("text.0215"))
        known.add(tuple(item))
    observations = set()
    for item in evidence:
        if (not isinstance(item, list) or len(item) != 5 or not valid_observation(item[4])
                or not all(isinstance(uid, str) for uid in item[:4])
                or tuple(item[:4]) not in known or tuple(item) in observations):
            raise ValueError(_msg("text.0215"))
        observations.add(tuple(item))
    for source in known.difference(item[:4] for item in observations):
        known.add((*source[:2], "", ""))
    return frozenset(known), frozenset(observations)


def _rescan_pending(pending, observations, latest, skipped_groups):
    """Carry new damage in an already tracked group through another save.

    A relocation folder may contain unrelated studies. A missing Study UID
    on either side can only be matched by the original Series UID.
    """
    if not latest or not latest.unreadable_sources:
        return pending, observations
    groups = {entry[:2] for entry in pending} | skipped_groups
    unknown = {uid for study, uid in groups if not study}
    groups |= {("", uid) for _, uid in groups}
    matched = frozenset(entry for entry in latest.unreadable_sources
                        if entry[:2] in groups or entry[1] in unknown)
    stamps = frozenset(entry for entry in latest.unreadable_evidence if entry[:4] in matched)
    return pending | matched, coalesce_observations(observations | stamps)


def _validate_phase_manifest(record):
    if "phases" not in record:
        return
    phases = record["phases"]
    if not isinstance(phases, list) or not phases or len(phases) > len(record["instances"]):
        raise ValueError(_msg('text.0215'))
    identifiers, used = set(), set()
    for phase in phases:
        if (not isinstance(phase, dict) or type(phase.get("identifier")) is not int
                or phase["identifier"] in identifiers or not isinstance(phase.get("instances"), list)
                or not phase["instances"]):
            raise ValueError(_msg('text.0215'))
        identifiers.add(phase["identifier"])
        for index in phase["instances"]:
            if type(index) is not int or not 0 <= index < len(record["instances"]) or index in used:
                raise ValueError(_msg('text.0215'))
            used.add(index)
    if len(used) != len(record["instances"]):
        raise ValueError(_msg('text.0215'))


def _read_version(path, expected_digest):
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_DOCUMENT_BYTES + 1)
    except OSError as exc:
        if expected_digest is None:
            raise
        raise ValueError(_msg("workspace.open.changed")) from exc
    digest = sha256(data).digest()
    if expected_digest is not None and digest != expected_digest:
        raise ValueError(_msg("workspace.open.changed"))
    return data, digest


def read_document_version(path, *, expected_digest=None):
    """The returned digest identifies the exact bytes parsed by this load."""
    data, digest = _read_version(path, expected_digest)
    return validate_document(loads(data)), digest


def pending_source_revisions(snapshot, digests):
    """Retain scan versions even for older workspaces without content hashes."""
    revisions = dict(digests.archive_revisions)
    if snapshot is not None:
        for series in snapshot.series:
            for group in (series, *series.phases):
                for instance in group.instances:
                    known = revisions.get(instance.path, instance.source_revision)
                    revisions[instance.path] = check_source_revision(instance, known)
    return revisions


def _verify_sources(revisions, cancelled):
    for source, expected in revisions.items():
        if cancelled():
            from voxplane.core.local_import import ImportCancelled
            raise ImportCancelled(_msg("text.0421"))
        try:
            current = file_revision(source)
        except OSError as exc:
            raise ValueError(_msg("workspace.open.sourceChanged")) from exc
        if current != expected:
            raise ValueError(_msg("workspace.open.sourceChanged"))


def verify_pending_sources(path, digest, revisions, cancelled):
    """Recheck once per file on the worker, without extracting the study again."""
    _verify_sources(revisions, cancelled)
    _read_version(path, digest)


def read_document(path):
    return read_document_version(path)[0]


def validate_document(document):
    """Apply the same manifest contract before saving and after decoding."""
    if (isinstance(document, dict) and document.get("format") == FORMAT
            and type(document.get("version")) is int and document["version"] == 1):
        # v1 has no CPR tab; keep the original caller's decoded values untouched.
        legacy_tabs = document.get("tabs")
        if not isinstance(legacy_tabs, list) or any(isinstance(tab, dict) and tab.get("type") == "cpr" for tab in legacy_tabs):
            raise ValueError(_msg('text.0210'))
        document = dict(document, version=VERSION)
    if (not isinstance(document, dict) or document.get("format") != FORMAT
            or type(document.get("version")) is not int
            or document.get("version") not in (VERSION, INCOMPLETE_VERSION)):
        raise ValueError(_msg('text.0210'))
    series, tabs = document.get("series"), document.get("tabs")
    if (not isinstance(series, list) or not isinstance(tabs, list)
            or len(series) > 10000):
        raise ValueError(_msg('text.0211'))
    if len(tabs) > MAX_TABS:
        raise ValueError(_msg('workspace.tabLimit', limit=MAX_TABS))
    active = document.get("activeTab", 0)
    if type(active) is not int or not 0 <= active < max(1, len(tabs)):
        raise ValueError(_msg('workspace.invalidActiveTab'))
    instances_by_uid = {}
    pending, _ = _pending_gaps(document)
    count = len(pending)
    for record in series:
        if not isinstance(record, dict) or not isinstance(record.get("uid"), str) or record["uid"] in instances_by_uid:
            raise ValueError(_msg('text.0212'))
        if not isinstance(record.get("sources"), list) or not record["sources"]:
            raise ValueError(_msg('text.0213'))
        for source in record["sources"]:
            if not isinstance(source, dict):
                raise ValueError(_msg('text.0213'))
            for key in ("path", "relative"):
                value = source.get(key)
                if not isinstance(value, str) or len(value) > 32768 or "\0" in value:
                    raise ValueError(_msg('text.0214'))
        signatures = record.get("instances")
        if not isinstance(signatures, list) or not signatures or any(
                not isinstance(sig, dict) or not isinstance(sig.get("sop_instance_uid"), str)
                or not isinstance(sig.get("media_storage_sop_instance_uid", ""), str)
                or ("content_digest" in sig and not _valid_digest(sig["content_digest"]))
                for sig in signatures):
            raise ValueError(_msg('text.0215'))
        instances_by_uid[record["uid"]] = signatures
        count += len(signatures) + len(_unreadable_instances(record))
        _repair_proofs(record)
        _validate_phase_manifest(record)
    if count > 100000:
        raise ValueError(_msg('text.0216'))
    closed_ids = [tab.get("closedId") for tab in tabs if isinstance(tab, dict) and "closedId" in tab]
    if any(not isinstance(key, str) for key in closed_ids) or len(set(closed_ids)) != len(closed_ids):
        raise ValueError(_msg('text.0217'))
    for tab in tabs:
        if (not isinstance(tab, dict) or not isinstance(tab.get("series"), list)
                or any(uid not in instances_by_uid for uid in tab["series"])
                or tab.get("type") not in ("2d", "compare2d", "comparempr", "mpr", "cpr", "3d", "4d", "montage", "tag", "petctfusion", "settings", "pacs", "manual")):
            raise ValueError(_msg('text.0217'))
        _validate_tab(tab)
        if "tag" in tab:
            if tab["type"] != "tag" or len(tab["series"]) != 1:
                raise ValueError(_msg('text.0222'))
            _validate_tag_browser(tab["tag"], instances_by_uid[tab["series"][0]])
    for key in ("sidebar", "selected", "collapsed"):
        if not isinstance(document.get(key, []), list) or any(not isinstance(x, str) for x in document.get(key, [])):
            raise ValueError(_msg('text.0218'))
    if (not isinstance(document.get("search", ""), str)
            or not isinstance(document.get("activeSeries", ""), str)
            or not isinstance(document.get("layout", {}), dict)):
        raise ValueError(_msg('text.0219'))
    sidebar = document.get("sidebarLayout", {"width": 300., "collapsed": False})
    if (not isinstance(sidebar, dict) or type(sidebar.get("width")) not in (int, float)
            or not 200 <= sidebar["width"] <= 350 or type(sidebar.get("collapsed")) is not bool):
        raise ValueError(_msg('text.0220'))
    if pending or any(record.get("unreadableInstances") for record in series):
        return dict(document, version=INCOMPLETE_VERSION)
    if document["version"] == INCOMPLETE_VERSION:
        raise ValueError(_msg('text.0215'))
    return document


def _validate_tag_browser(state, instances):
    if not isinstance(state, dict):
        raise ValueError(_msg('text.0222'))
    # The metadata browser pages through files, including for multiframe images.
    file_count = len({_signature_file_identity(sig) for sig in instances})
    page, scroll = state.get("page", 1), state.get("scroll", 0)
    expanded = state.get("expanded", [])
    if (type(page) is not int or not 1 <= page <= file_count
            or type(scroll) not in (int, float) or not 0 <= scroll <= float_info.max
            or any(not isinstance(state.get(k, ""), str) for k in ("query", "selected"))
            or not isinstance(expanded, list) or any(not isinstance(key, str) for key in expanded)):
        raise ValueError(_msg('text.0222'))


def _validate_region_summaries(summaries):
    from math import isfinite
    fields = {"pixel_count", "volume_cm3", "threshold", "mean", "std", "minimum", "maximum"}
    if not isinstance(summaries, dict):
        raise ValueError(_msg("text.0225"))
    for summary in summaries.values():
        if not isinstance(summary, dict) or not _valid_digest(summary.get("revision")):
            raise ValueError(_msg("text.0225"))
        source, metrics = summary.get("source"), summary.get("metrics")
        if (not isinstance(summary.get("version"), str) or not isinstance(summary.get("fingerprint"), str)
                or not isinstance(source, dict) or not _valid_digest(source.get("mask_sha256"))
                or not all(isinstance(source.get(k), list) and len(source[k]) == 3
                           and all(type(n) is int and n >= 0 for n in source[k])
                           for k in ("mask_shape_kji", "mask_offset_kji"))
                or not isinstance(metrics, dict) or set(metrics) != fields
                or type(metrics["pixel_count"]) is not int or metrics["pixel_count"] < 0
                or any(v is not None and (type(v) not in (float, int) or not isfinite(v))
                       for v in metrics.values())):
            raise ValueError(_msg("text.0225"))


def _validate_tab(tab):
    from math import isfinite
    from voxplane.model import ViewportState, MprState, MprProjectionSettings, WindowLevel, WindowLevelChange
    from voxplane.model.measure import LengthMeasurement, AngleMeasurement, RoiMeasurement
    from voxplane.ui.controller.viewport.controller.text_annotation_controller import TextAnnotation
    if "closedId" in tab and (not isinstance(tab["closedId"], str)
                               or not 1 <= len(tab["closedId"]) <= 4096):
        raise ValueError(_msg('text.0221'))
    _validate_region_summaries(tab.get("regionResults", {}))
    if "ctAnalysis" in tab:
        from voxplane.core.ct_analysis_state import validate_state
        if tab["type"] not in ("mpr", "4d"):
            raise ValueError(_msg('text.0221'))
        validate_state(tab["ctAnalysis"])
    utility = tab["type"] in ("settings", "pacs", "manual")
    if tab["type"] == "cpr":
        from voxplane.core.cpr_session import validate_cpr_session
        session = validate_cpr_session(tab.get("edits", {}).get("cpr"))
        if len(tab["series"]) != 1 or session["source"]["seriesUid"] != tab["series"][0]:
            raise ValueError(_msg('text.0221'))
    if (not isinstance(tab.get("label"), str) or len(tab["series"]) not in ((0,) if utility else range(1, 37) if tab["type"] == "2d" else (2, 3, 4) if tab["type"] == "compare2d" else (1, 2))):
        raise ValueError(_msg('text.0221'))
    if "twoDLayout" in tab:
        from voxplane.core.scene_layout import validate_scene
        validate_scene(tab["twoDLayout"], tab["series"])
    if tab["type"] == "comparempr":
        record = tab.get("mprCompare")
        if (len(tab["series"]) != 2 or len(set(tab["series"])) != 2
                or not isinstance(record, dict)
                or record.get("pairPlane") not in ("", "axial", "coronal", "sagittal")
                or any(type(record.get(key)) is not bool for key in ("positionLinked", "rotationLinked"))
                or not isinstance(record.get("groups"), list) or len(record["groups"]) != 2):
            raise ValueError(_msg('text.0222'))
        scales = record.get("zoomScales", {})
        if (any(type(record.get(key, False)) is not bool for key in ("windowLinked", "zoomLinked"))
                or not isinstance(scales, dict)
                or any(key not in ("axial", "coronal", "sagittal") or type(value) not in (int, float)
                       or not isfinite(value) or value <= 0 for key, value in scales.items())):
            raise ValueError(_msg('text.0222'))
        for uid, group in zip(tab["series"], record["groups"]):
            if (not isinstance(group, dict) or group.get("type") != "mpr"
                    or group.get("series") != [uid] or "mprCompare" in group):
                raise ValueError(_msg('text.0222'))
            _validate_tab(group)
    if tab["type"] == "compare2d":
        from voxplane.core.compare import SYNC_OPERATIONS
        sync = tab.get("compareSync", {})
        if (not 2 <= len(tab["series"]) <= 4 or len(set(tab["series"])) != len(tab["series"])
                or tab.get("compareScrollMode", "relative") not in ("relative", "spatial")
                or not isinstance(sync, dict) or any(key not in SYNC_OPERATIONS or type(value) is not bool
                                                   for key, value in sync.items())):
            raise ValueError(_msg('text.0222'))
    if utility or tab["type"] == "tag":
        return
    if "phaseIdentifiers" in tab:
        identifiers = tab["phaseIdentifiers"]
        if (tab["type"] != "4d" or not isinstance(identifiers, (tuple, list))
                or len(identifiers) < 2 or any(type(value) is not int for value in identifiers)
                or len(set(identifiers)) != len(identifiers)
                or type(tab.get("phase")) is not int or not 0 <= tab["phase"] < len(identifiers)):
            raise ValueError(_msg('text.0222'))
    if (not isinstance(tab.get("views"), dict) or not isinstance(tab.get("edits"), dict)
            or not isinstance(tab.get("projection"), MprProjectionSettings)
            or tab.get("mpr") is not None and not isinstance(tab["mpr"], MprState)
            or tab.get("linkedWindow") is not None and not isinstance(tab["linkedWindow"], WindowLevelChange)
            or type(tab.get("phase")) is not int or tab["phase"] < 0
            or type(tab.get("cineSourceTiming", True)) is not bool
            or type(tab.get("fps")) not in (int, float) or not 1 <= tab["fps"] <= 60):
        raise ValueError(_msg('text.0222'))
    from voxplane.model import MprFrame
    for state in tab["views"].values():
        if not isinstance(state, dict): raise ValueError(_msg('text.0222'))
        source = state.get("independentSource")
        if source is not None:
            from voxplane.ui.measurement_source import restore_request, validate_cpr_source
            try:
                if not isinstance(source, dict) or source.get("kind") != "mpr":
                    raise ValueError("Invalid independent plane")
                request = restore_request(source, "validate")
                metadata = validate_cpr_source(source)
                if (tab["type"] == "cpr" and metadata is not None
                        and metadata["fingerprint"] != session["source"]["fingerprint"]):
                    raise ValueError("Invalid CPR source identity")
                if (request.series_uid not in tab["series"] or not isinstance(request.mpr_frame, MprFrame)
                        or source.get("navigation") is not None and not isinstance(source["navigation"], MprState)):
                    raise ValueError("Invalid independent source")
            except (KeyError, TypeError, ValueError):
                raise ValueError(_msg('text.0222')) from None
        if (grid := state.get("sliceGrid")) is not None:
            from voxplane.core.mpr_sampling import valid_plane_grid
            if not valid_plane_grid(grid):
                raise ValueError(_msg('text.0222'))
        if state.get("sliceFrame") is not None and not isinstance(state["sliceFrame"], MprFrame):
            raise ValueError(_msg('text.0222'))
        from voxplane.core.analysis_records import validate_analysis_records
        validate_analysis_records(state.get("analyses", {}))
        image = state.get("image")
        if image is not None and (not isinstance(image, ViewportState) or image.zoom <= 0
                                  or image.slice_index is not None and image.slice_index < 0):
            raise ValueError(_msg('text.0223'))
        if "stackReset" in state:
            reset = state["stackReset"]
            if (tab["type"] != "2d" or image is None or not isinstance(reset, dict)
                    or type(reset.get("index")) is not int or type(image.slice_count) is not int
                    or not 0 <= reset["index"] < image.slice_count
                    or type(reset.get("preferVoiLut")) is not bool
                    or not isinstance(window := reset.get("window"), WindowLevel)
                    or any(type(v) not in (int, float) or not isfinite(v) for v in (window.center, window.width))
                    or window.width <= 0):
                raise ValueError(_msg("text.0223"))
    edits = tab["edits"]
    if not isinstance(edits.get("views"), dict): raise ValueError(_msg('text.0224'))
    for state in edits["views"].values():
        if not isinstance(state, dict): raise ValueError(_msg('text.0224'))
        presentation = state.get("presentation", {})
        if (not isinstance(presentation, dict) or any(not isinstance(v, dict)
                or not isinstance(v.get("name", ""), str) or len(v.get("name", "")) > 120
                or type(v.get("hidden", False)) is not bool or type(v.get("locked", False)) is not bool
                or type(v.get("ordinal", 1)) is not int for v in presentation.values())):
            raise ValueError(_msg('text.0225'))
        sources = state.get("sources", {})
        if not isinstance(sources, dict) or any(not isinstance(v, dict) for v in sources.values()):
            raise ValueError(_msg('text.0225'))
        planes = state.get("annotationPlanes", {})
        if not isinstance(planes, dict):
            raise ValueError(_msg("text.0225"))
        for key, plane in planes.items():
            from voxplane.ui.measurement_source import restore_request
            try:
                if (not isinstance(plane, dict) or plane.get("kind") != "mpr" or plane.get("cpr")
                        or key not in state.get("annotations", {})):
                    raise ValueError
                request = restore_request(plane, "validate")
                if (request.series_uid not in tab["series"] or not isinstance(request.mpr_frame, MprFrame)
                        or not isinstance(plane.get("pixelFingerprint"), str) or len(plane["pixelFingerprint"]) != 32):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                raise ValueError(_msg("text.0225")) from None
        pixels = state.get("annotationPixels", {})
        if (not isinstance(pixels, dict) or any(not isinstance(v, str) or len(v) != 32
                or not all(c in "0123456789abcdef" for c in v) for v in pixels.values())):
            raise ValueError(_msg('text.0225'))
        from voxplane.ui.measurement_source import restore_request, validate_cpr_source
        for source in sources.values():
            metadata = validate_cpr_source(source)
            if source.get("kind") == "mpr":
                try:
                    request = restore_request(source, "validate")
                    if request.series_uid not in tab["series"]:
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise ValueError(_msg('text.0225')) from None
            if metadata is not None and (
                    source["parameters"].get("series_uid") not in tab["series"]
                    or tab["type"] == "cpr" and metadata["fingerprint"] != session["source"]["fingerprint"]):
                raise ValueError(_msg('text.0225'))
        for field, classes in (("measurements", (LengthMeasurement, AngleMeasurement, RoiMeasurement)),
                               ("annotations", (TextAnnotation,))):
            items = state.get(field, {})
            if not isinstance(items, dict) or any(not isinstance(item, classes) for item in items.values()):
                raise ValueError(_msg('text.0225'))


def _validate_presentation_order(resolved):
    """Each saved physical source occurs once with all its original frames."""
    seen = set()
    for identity, group in groupby(resolved, key=lambda item: item.file_identity):
        items = list(group)
        if identity in seen:
            raise ValueError(_msg('results.changedSource'))
        seen.add(identity)
        first = items[0]
        if first.frame_index is None:
            if len(items) != 1:
                raise ValueError(_msg('results.changedSource'))
        elif (len(items) != first.number_of_frames
              or any(item.frame_index != n for n, item in enumerate(items))):
            raise ValueError(_msg('results.changedSource'))


def _scanned_frame(item):
    # Only within this scan. Different source series can reuse both SOP UIDs.
    return item.path, item.frame_index


def _stack_groups(instances):
    # The scanner's final sort component is the file name. Relocation may
    # permute whole files within a tie, never the frames inside each file.
    for rank, frames in groupby(instances, key=lambda i: _instance_sort_key(i)[:-1]):
        yield rank, frozenset((path, tuple(i.frame_index for i in group))
                              for path, group in groupby(frames, key=lambda i: i.path))


def _check_stack_order(current, saved):
    if len(current) != len(saved):
        raise ValueError(_msg("results.changedSource"))
    if all(a is b for a, b in zip(current, saved)):
        return
    if any(a != b for a, b in zip_longest(_stack_groups(current), _stack_groups(saved))):
        raise ValueError(_msg("results.changedSource"))


def _file_order(item):
    return str(item.path), item.frame_index or 0


def load_referenced_series(document, path, store, *, extra_paths=(), cancelled=lambda: False,
                           progress=lambda text: None, digests=None, missing_gap_groups=None, legacy_hashes=None):
    if digests is None:
        digests = SourceDigests(cancelled=cancelled)
    pending, observations = _pending_gaps(document)
    legacy_matches = {}
    # Keep the picker's file/directory decision until the import store
    # dispatches each path, even if the filesystem changes in the meantime.
    paths = {Path(value): value for value in extra_paths}
    for record in document["series"]:
        for source in record["sources"]:
            relative = Path(path).parent / source["relative"] if source["relative"] else None
            candidate = relative if relative is not None and relative.is_file() else Path(source["path"])
            if candidate.is_file():
                paths.setdefault(candidate, LocalImportSource(str(candidate), False))
    files = store.prepare([paths[key] for key in sorted(paths)],
                          cancelled=cancelled, progress=progress, before_archive=digests.before_archive) if paths else ()
    latest = None
    progress(_msg('text.0226'))
    for latest in DicomFolderScanner().scan_files(files, folder=Path(path).parent,
                                                cancelled=cancelled, can_publish=lambda: False):
        pass
    available = {s.series_instance_uid: s for s in latest.series} if latest else {}
    # Older mixed CT scans gave classic CT a derived ID. Pre-grouping MR
    # workspaces already use the raw ID for MR, so a later capture gets its
    # own ID. File signatures, digests and phase membership are checked below.
    display_aliases = {}
    wanted = {record["uid"] for record in document["series"]}
    if wanted - available.keys():
        from voxplane.core.ct import legacy_classic_ct_uid
        from voxplane.core.mr import mr_capture_uid
        for uid, series in list(available.items()):
            old = mr_capture_uid(series) or (legacy_classic_ct_uid(series) if uid not in wanted else None)
            if old in wanted and old not in available:
                display_aliases[uid] = old
                available[old] = replace(available.pop(uid), series_instance_uid=old)
    missing, verified_frames, legacy_groups, saved_phases = [], set(), {}, {}
    repaired_frames = {}
    skipped, skipped_evidence, skipped_groups = set(), set(), set()
    saved_order = {}
    unreadable = defaultdict(set)
    evidence = defaultdict(set)
    # Apply observations before the catalog drops pending entries for a
    # represented study/series, including relinked and split display groups.
    for study, uid, sop, media in pending:
        unreadable[study, uid].add((sop, media))
    for study, uid, sop, media, observation in observations:
        evidence[study, uid].add((sop, media, observation))
    # One saved tab can depend on several CT source series. Include scan
    # failures in every referenced phase, even if only one sidebar row was saved.
    if latest:
        for study, uid, sop, media in latest.unreadable_sources:
            unreadable[study, uid].add((sop, media))
        for study, uid, sop, media, observation in latest.unreadable_evidence:
            evidence[study, uid].add((sop, media, observation))

    def gaps_for(instance):
        group = instance.study_instance_uid, instance.series_instance_uid
        return series_gaps(group, unreadable, evidence, groups[group])

    legacy_captures = set()
    grouped = defaultdict(list)
    for peer in available.values():
        if peer.instances and peer.series_instance_uid != peer.instances[0].series_instance_uid:
            grouped[peer.instances[0].series_instance_uid].append(peer)
    # Older workspaces could link CT series by timestamps alone. Look up
    # peers within this study only for an explicitly saved, digest-bound
    # partition. Actual grouping is rechecked after all signatures resolve.
    saved_ct = set()
    for record in document["series"]:
        series = available.get(record["uid"])
        if series is None:
            # Earlier classic-MR workspaces used the original Series UID. Match
            # saved source identities before rebuilding that display group.
            legacy = [i for group in grouped.get(record["uid"], ()) if group.modality.upper() == "MR"
                      for i in group.instances if not i.image_facts and i.frame_index is None]
            if legacy:
                series = _build_series_record(legacy)
        current = {_source_frame(i): i for group in (series, *series.phases)
                   for i in group.instances} if series else {}
        # A previous scanner could combine MR or enhanced CT with a screen
        # capture under the raw UID. Only extend the lookup for a digest-bound
        # manifest, never borrowing from another series or a selected group.
        peers = grouped.get(record["uid"])
        if (series and peers and any(i.image_facts for i in series.instances)
                and all(_valid_digest(sig.get("content_digest")) for sig in record["instances"])):
            # One saved echo must not hide a different legacy echo when a
            # capture in the relocation directory occupies the raw UID.
            current.update((_source_frame(i), i) for peer in peers
                           if peer.series_instance_uid not in wanted for i in peer.instances)
        if (series and series.modality.upper() == "CT" and record.get("phases")
                and all(_valid_digest(sig.get("content_digest")) for sig in record["instances"])):
            saved_ct.add(record["uid"])
            if not series.phases:
                for peer in available.values():
                    if (peer.modality.upper() == "CT" and peer.study_instance_uid == series.study_instance_uid
                            and peer.frame_of_reference_uid == series.frame_of_reference_uid):
                        current.update((_source_frame(i), i) for i in peer.instances)
        candidates = defaultdict(list)
        for instance in current.values():
            candidates[instance.sop_instance_uid, instance.frame_index].append(instance)
        # For a retry the caller has verified the same document bytes. The
        # series and manifest index still refer to exactly the same frame.
        signatures = record["instances"]
        if legacy_hashes:
            signatures = [dict(sig, content_digest=legacy_hashes[record["uid"], index])
                          if (record["uid"], index) in legacy_hashes else sig
                          for index, sig in enumerate(signatures)]
        groups = [(sig, candidates[sig["sop_instance_uid"], sig.get("frame_index")])
                  for sig in signatures]
        digests.prepare(item for sig, group in groups if "content_digest" in sig for item in group)
        resolved = [_resolve_signature(sig, group, digests) for sig, group in groups]
        if legacy_hashes is not None:
            for index, (sig, item) in enumerate(zip(signatures, resolved)):
                if item is not None and "content_digest" not in sig:
                    legacy_matches[record["uid"], index] = item
        unavailable = series is None or any(instance is None for instance in resolved)
        if gaps := _unreadable_instances(record):
            group = _gap_group(record, resolved)
            if unavailable:
                # A skipped row loses its sidebar entry. Keep its known gaps
                # for both the next ordinary import and a partial Save As.
                if missing_gap_groups is not None:
                    missing_gap_groups[record["uid"]] = group
                elif group is None:
                    raise ValueError(_msg("workspace.relocateIncomplete"))
            if group is not None:
                stamps = [tuple(item) for item in record.get("unreadableEvidence", ())]
                unreadable[group].update(gaps)
                evidence[group].update(stamps)
                if unavailable:
                    # A skipped row also loses the duplicate baseline. Its
                    # previous good file must not repair a sibling sharing
                    # both SOP UIDs when that same file is imported again.
                    if not set(gaps).isdisjoint(_signature_file_identity(sig)[:2] for sig in record["instances"]):
                        unreadable[group].add(("", ""))
                        skipped.add((*group, "", ""))
                    skipped.update((*group, *pair) for pair in gaps)
                    skipped_evidence.update((*group, *entry) for entry in stamps)
        if unavailable:
            # A formerly complete row may have acquired damage during this
            # rescan. Only bind new observations to actual verified siblings.
            for item in resolved:
                if item is None:
                    continue
                group = item.study_instance_uid, item.series_instance_uid
                skipped_groups.add(group)
                if any(item.file_identity[:2] in unreadable.get(key, ()) for key in (group, ("", group[1]))):
                    unreadable[group].add(("", ""))
                    skipped.add((*group, "", ""))
            missing.append(record["uid"])
            continue
        verified = {_scanned_frame(i) for i in resolved}
        if len(verified) != len(resolved):
            raise ValueError(_msg("results.changedSource"))
        for index, stamp in _repair_proofs(record).items():
            item = resolved[index]
            key = _scanned_frame(item)
            if (not matches_header(item, stamp) or (key in repaired_frames
                    and repaired_frames[key].repaired_observation != stamp)):
                raise ValueError(_msg("results.changedSource"))
            resolved[index] = repaired_frames[key] = replace(item, repaired_observation=stamp)
        verified_frames.update(verified)
        saved_order[record["uid"]] = tuple(resolved)
        if any(item.image_facts for item in resolved):
            if is_legacy_capture_stack(resolved):
                _validate_presentation_order(sorted(resolved, key=_file_order))
                legacy_captures.add(record["uid"])
            else:
                _validate_presentation_order(resolved)
        elif (resolved and series.modality.upper() == "MR" and
              all(i.series_instance_uid == record["uid"] and i.frame_index is None for i in resolved)):
            # The selected folder can contain a newer capture with the raw
            # UID. Decide from the verified tab contents, not the folder.
            legacy_groups[record["uid"]] = resolved
        _validate_phase_manifest(record)
        if "phases" in record:
            saved_phases[record["uid"]] = tuple(DicomPhaseRecord(
                phase["identifier"], tuple(resolved[index] for index in phase["instances"]))
                for phase in record["phases"])
    # Preserve the scanner's frame order within each Enhanced object. Seeding
    # a stable sort from the manifest would make it validate its own order.
    groups = {}
    for source in available.values():
        for instance in source.instances:
            key = _scanned_frame(instance)
            if key in verified_frames:
                instance = repaired_frames.get(key, instance)
                groups.setdefault((instance.study_instance_uid, instance.series_instance_uid), []).append(instance)
    # An old mixed stack was sorted spatially from physical file order.
    # The new phase groups can interleave at equal positions in one object.
    for (_, uid), instances in groups.items():
        if uid in legacy_captures:
            instances.sort(key=_file_order)
    previous = (saved_phases[uid] for uid in saved_ct if uid in saved_phases)
    series = []
    for rebuilt in _build_series_from_map(groups, saved_ct_phases=previous,
                                          legacy_capture_uids=legacy_captures,
                                          unreadable=unreadable, evidence=evidence):
        if rebuilt.series_instance_uid in display_aliases:
            rebuilt = replace(rebuilt, series_instance_uid=display_aliases[rebuilt.series_instance_uid])
        if rebuilt.series_instance_uid in saved_order:
            series.append(rebuilt)
    for uid, instances in legacy_groups.items():
        if uid in saved_order:
            legacy = _build_series_record(instances)
            gaps, stamps = gaps_for(instances[0])
            if gaps:
                legacy = replace(legacy, unreadable_instances=gaps, unreadable_evidence=stamps)
            series.append(legacy)
    if len(series) != len(saved_order) or {s.series_instance_uid for s in series} != saved_order.keys():
        raise ValueError(_msg("results.changedSource"))
    for index, record in enumerate(series):
        order = saved_order[record.series_instance_uid]
        if any(i.image_facts for i in order):
            # The scanner's path tie-breaker may reverse equal-number clips
            # after relocation. Saved viewport and annotation indices refer
            # to the manifest order, not to the new file names.
            if record.phases or record.series_instance_uid in saved_phases:
                raise ValueError(_msg('results.changedSource'))
            _check_stack_order(record.instances, order)
            series[index] = replace(_build_series_record(order, preserve_order=True),
                                    series_instance_uid=record.series_instance_uid,
                                    unreadable_instances=record.unreadable_instances,
                                    unreadable_evidence=record.unreadable_evidence)
            continue
        phases = saved_phases.get(record.series_instance_uid)
        # A temporal manifest begins with the direct 2D stack and then
        # lists any additional frame sources needed for its phases.
        stack = order if phases is None else order[:len(record.instances)]
        _check_stack_order(record.instances, stack)
        if phases is not None:
            if any(gaps_for(p.instances[0])[0] for p in phases):
                raise ValueError(_msg("import.incompleteSeries"))
            # Restore saved identifiers only when each complete source group
            # still matches the scanner's geometry and temporal grouping.
            if len(phases) != len(record.phases):
                raise ValueError(_msg('results.changedSource'))
            membership = {_scanned_frame(i): p.instances for p in record.phases for i in p.instances}
            for phase in phases:
                _check_stack_order(membership.get(_scanned_frame(phase.instances[0]), ()), phase.instances)
        series[index] = replace(record, instances=stack, phases=phases if phases is not None else record.phases)
    if missing and legacy_matches:
        # Even a partially available old series must keep its first observed
        # content through wrong-folder retries. No extra hashing on normal opens.
        digests.prepare(legacy_matches.values())
        legacy_hashes.update((key, digests.digest(item)) for key, item in legacy_matches.items())
    digests.verify_unchanged()
    file_count = len({path for path, _ in verified_frames})
    pending, observations = _rescan_pending(pending | skipped, observations | skipped_evidence,
                                             latest, skipped_groups)
    if not paths and not pending:
        return None, missing
    return DicomFolderScanSnapshot(Path(path).parent, len(files), file_count, 0, series,
        unreadable_sources=pending, unreadable_evidence=observations), missing
