"""Keep existing 2D work on its original frames when an import adds slices."""
from dataclasses import replace

from voxplane.application.view_capabilities import can_reopen_stack, original_only_reason
from voxplane.core.workspace_state import dumps, loads
from voxplane.i18n import message
from voxplane.model import TabType


class StackRefresh:
    def __init__(self, previous, current, *, status_only=False, source_hashes=None, recheck_sources=()):
        self.uid = current.series_instance_uid
        self.current = current
        self.status_only = status_only
        self.recheck_sources = recheck_sources
        self.completeness_changed = original_only_reason(previous) != original_only_reason(current)
        self.unreadable = frozenset(getattr(current, "unreadable_instances", ()))
        self.old = previous.instances
        self._pages = None
        self.orthogonal = None
        self.count = len(current.instances)
        self._qa_tokens = {}
        # The import merger keeps distinct objects with reused UIDs
        # separate. A source may be renamed or replaced by a verified copy.
        lookup = {(i.path, i.frame_index): (index, i) for index, i in enumerate(current.instances)}
        identities = None
        collisions = set()
        self.positions = {}
        for index, before in enumerate(self.old):
            entry = lookup.get((before.path, before.frame_index))
            if entry is None:
                if identities is None:
                    identities = {}
                    for n, item in enumerate(current.instances):
                        identities[item.frame_identity] = n, item
                        if item.content_digest:
                            collisions.add(item.file_identity[:2])
                entry = identities.get(before.frame_identity)
                if entry is None and before.file_identity[:2] in collisions:
                    # A verified copy can move paths in the same batch that first
                    # splits a reused UID. Resolve it only from an existing digest
                    # bound to the old revision. Never hash files on the UI thread.
                    revision = before.source_revision
                    digest = (source_hashes or {}).get(revision) or getattr(revision, "change", None)
                    if not before.content_digest and isinstance(digest, str):
                        before = replace(before, content_digest=digest)
                        entry = identities.get(before.frame_identity)
                    if entry is None:
                        raise ValueError(message("results.changedSource"))
                if entry is None:
                    continue
                # Only the path and its scan revision may change here.
                before = replace(before, path=entry[1].path, source_revision=entry[1].source_revision)
            new_index, after = entry
            if not before.content_digest and after.content_digest:
                # The scanner adds a digest to the existing file on its first
                # UID collision. Its scan revision and all other fields must match.
                before = replace(before, content_digest=after.content_digest)
            if before == after:
                self.positions[index] = new_index
        self.moved = any(i != j for i, j in self.positions.items())
        self.grid_changed = self.moved or len(self.positions) != len(self.old) or len(self.old) != self.count

    def can_keep_source(self, item):
        # A bad sibling does not change the displayed frame. A failed import
        # of that frame itself must run the normal source revision check. Use
        # the local scan's full paths when available, even if UIDs were reused.
        if self.recheck_sources:
            return self.status_only and item not in self.recheck_sources
        return self.status_only and item.file_identity[:2] not in self.unreadable

    def tag_page(self, page):
        # Tag pages enumerate physical objects, not Enhanced frames.
        if self._pages is None:
            old = {item.file_identity: i for i, item in enumerate(self.old)}
            new = {key: i for i, key in enumerate(
                dict.fromkeys(item.file_identity for item in self.current.instances), 1)}
            self._pages = {
                p: new[self.current.instances[self.positions[i]].file_identity]
                for p, i in enumerate(old.values(), 1) if i in self.positions
            }
            # Old, unversioned tag snapshots only navigate documents. A
            # rescan can add a revision without changing that document key.
            for number, (key, index) in enumerate(old.items(), 1):
                if self.old[index].source_revision is None and key in new:
                    self._pages.setdefault(number, new[key])
        if page not in self._pages:
            raise ValueError(message("results.changedSource"))
        return self._pages[page]

    def matches(self, view_key):
        return view_key.startswith(self.uid + "|stack|")

    def frame(self, key):
        if not key or len(key) < 3 or key[0] != self.uid:
            return key
        index = key[2]
        if index not in self.positions or self.old[index].sop_instance_uid != key[1]:
            return key
        return (*key[:2], self.positions[index], *key[3:])

    def measurements(self, record):
        changed = False
        for mid, item in record.get("measurements", {}).items():
            key = record.get("frames", {}).get(mid)
            source = record.get("sources", {}).get(mid, {})
            new = self.frame(key)
            if (key == new or key[1:3] != (item.sop_instance_uid, item.slice_index)
                    or source.get("frameIndex", self.old[key[2]].frame_index) != self.old[key[2]].frame_index):
                continue
            record["measurements"][mid] = replace(item, slice_index=new[2])
            record["frames"][mid] = new
            if source.get("kind") == "stack":
                record["sources"][mid] = dict(source, parameters=dict(source["parameters"], slice_index=new[2]))
            changed = True
        return changed

    def annotations(self, annotations):
        result = {}
        for mid, note in annotations.items():
            frame = self.frame(note.frame_key)
            result[mid] = note if frame == note.frame_key else replace(note, slice_index=frame[2], frame_key=frame)
        return result

    def index_qa_frame(self, frame):
        new = self.frame(frame)
        if new != frame:
            self._qa_tokens[repr(frame)] = repr(new)
        return new

    def qa_token(self, token):
        return self._qa_tokens.get(token, token)

    def qa_record(self, record):
        if record is None:
            return None
        return dict(record, key=self.index_qa_frame(record["key"]))

    def qa_records(self, records):
        # Removed ROIs leave a tombstone in undo history. Resolve its token
        # from the original record without parsing arbitrary workspace strings.
        indexed = [(token, self.qa_record(record)) for token, record in records.items()]
        return {self.qa_token(token): record for token, record in indexed}

    def edits(self, state):
        if self.orthogonal:
            self.orthogonal.edits(state)
        for key, record in state.get("views", {}).items():
            if self.matches(key):
                self.measurements(record)
                if "qa" in record:
                    record["qa"]["records"] = self.qa_records(record["qa"].get("records", {}))
                if "annotations" in record:
                    record["annotations"] = self.annotations(record["annotations"])

    def analysis(self, state):
        if not self.measurements(state.get("roi", {})):
            return False
        for mid, record in state.get("records", {}).items():
            roi = state["roi"]["measurements"].get(mid)
            if roi is not None and record["roi"].slice_index != roi.slice_index:
                state["records"][mid] = dict(record, roi=roi, frame=self.frame(record["frame"]),
                    source=dict(record.get("source", {}), sliceIndex=roi.slice_index))
        return True

    def closed(self, snapshot):
        if self.uid not in snapshot["series"]:
            return False
        if "tag" in snapshot:
            snapshot["tag"]["page"] = self.tag_page(snapshot["tag"].get("page", 1))
            return True
        touched = False
        for key, view in snapshot.get("views", {}).items():
            if self.orthogonal and key.startswith(self.uid + "|") and "sliceFrame" in view:
                self.orthogonal.preserve_cell_grid(snapshot, key, view)
                touched = True
            if not self.matches(key):
                continue
            touched = True
            if "image" in view:
                image = view["image"]
                view["image"] = replace(image, slice_index=self.positions.get(image.slice_index, image.slice_index),
                                        slice_count=self.count)
                if "stackReset" in view:
                    # Reset targets the first decoded source, independent of the saved slice.
                    reset = view["stackReset"]
                    if reset["index"] not in self.positions:
                        raise ValueError(message("results.changedSource"))
                    reset["index"] = self.positions[reset["index"]]
            analyses = view.get("analyses", {})
            for kind in ("mtf", "fwhm"):
                self.analysis(analyses.get(kind, {}))
            if qa := analyses.get("qa"):
                qa["records"] = [self.qa_record(record) for record in qa.get("records", ())]
                qa["airAttempted"] = [self.qa_token(key) for key in qa.get("airAttempted", ())]
        if touched:
            self.edits(snapshot.get("edits", {}))
        return touched


def _validate_phases(previous, current, tabs, saved):
    """A 4D tab can represent a subset, even after new phases arrive."""
    pinned = {i for t in tabs if t.tab_config.tab_type == TabType.FOUR_D for i in t._phase_identifiers}
    for record in saved:
        if record["type"] == TabType.FOUR_D:
            pinned.update(record.get("phaseIdentifiers", previous.phase_identifiers))
    for identifier in pinned:
        old, new = previous.phase_by_identifier(identifier), current.phase_by_identifier(identifier)
        if old is None or new is None or len(old.instances) != len(new.instances):
            raise ValueError(message("import.keepReconstruction"))
        # Physical paths can change on a verified PACS reimport. A new
        # phase may also cause a digest to be added to a prior UID.
        for a, b in zip(old.instances, new.instances):
            if (a.series_instance_uid != b.series_instance_uid or
                    (a.frame_identity != b.frame_identity and
                     (a.path, a.frame_index) != (b.path, b.frame_index))):
                raise ValueError(message("import.keepReconstruction"))


def _uses_fusion(tabs, saved):
    def paired(kind, series):
        return kind == TabType.PETCT_FUSION or (kind == TabType.THREE_D and len(series) > 1)

    return (any(paired(t.tab_config.tab_type, t.tab_config.series_metas) for t in tabs)
            or any(paired(r["type"], r["series"]) for r in saved.values()))


def _fusion_owners(series):
    # The summary is ambiguous both before and after a partial import. Check
    # every header so that a late issuer or spelling change cannot be hidden.
    return {(i.patient_id, i.patient_id_issuer, i.patient_id_scope, i.patient_name)
            for i in series.instances}


def _validate_volume_edits(workspace, tabs, saved):
    """Do not apply a different voxel grid to path, crop or registration history."""
    for tab in tabs:
        kind = tab.tab_config.tab_type
        if kind == TabType.THREE_D:
            view = tab.activeViewport
            if (view.editBusy or getattr(view, "_drawing", False) or
                    (getattr(view, "isFusionVolume", False) and not view.source_workspace)):
                raise ValueError(message("import.keepReconstruction"))
        elif kind == TabType.CPR:
            if tab._edit_transaction_active:
                raise ValueError(message("import.keepReconstruction"))
        elif hasattr(tab, "pet_display"):
            # Reset sets the draft matrix to identity before the linked panes
            # accept it. The current grid still owns the previous registration.
            if tab._registration_dragging or tab.registration_pending:
                raise ValueError(message("import.keepReconstruction"))
        elif kind == TabType.MPR and getattr(tab, "_ct_analysis", None):
            raise ValueError(message("import.keepReconstruction"))
        else:
            continue
        if workspace._has_editing_work(tab):
            raise ValueError(message("import.keepReconstruction"))
    for key, record in saved.items():
        if key in workspace._session_only_closed:
            continue
        if record["type"] in (TabType.THREE_D, TabType.CPR) or "pet" in record or record.get("ctAnalysis"):
            raise ValueError(message("import.keepReconstruction"))


def _stack_sources(workspace, refreshed=()):
    for tab in workspace._tab_dict.values():
        for view in tab.viewports_by_id.values():
            if not hasattr(view, "refresh_stack") or view in refreshed:
                continue
            series = workspace._series_catalog.get_series(view.viewport_config.series_uid)
            index = view.sliceIndex
            if series and 0 <= index < len(series.instances):
                yield view, series.instances[index]


def displayed_stack_revisions(workspace):
    return frozenset(item.source_revision for _, item in _stack_sources(workspace)
                     if item.source_revision is not None)


def recheck_stack_sources(workspace, sources, refreshed=()):
    # A lost header or a repeat failure need not produce a catalog change.
    # Inspect only open stacks. The render worker verifies revisions off-thread.
    if not sources:
        return
    for view, item in _stack_sources(workspace, refreshed):
        if item in sources:
            view._pause_cine()
            view.request_render()


def prepare_refresh(workspace, replacements, *, recheck_sources=()):
    """Validate every changed grid before publishing any of the new catalog."""
    from voxplane.core.volume_manager import VolumeBuildError
    from voxplane.ui.reconstruction_refresh import ReconstructionRefresh

    closed = {}
    changes = []
    for previous, current in replacements:
        uid = current.series_instance_uid
        tabs = [tab for tab in workspace._tab_dict.values()
                if any(m.series_uid == uid for m in tab.tab_config.series_metas)]
        saved = {}
        for key, data in workspace._closed_tab_snapshots.items():
            if key in workspace._unresolved_tabs or uid.encode() not in data:
                continue
            record = loads(closed.get(key, data))
            if uid in record["series"]:
                saved[key] = record
        if not tabs and not saved:
            continue
        restriction = original_only_reason(current)
        kinds = {t.tab_config.tab_type for t in tabs} | {r["type"] for r in saved.values()}
        has_planes = any(hasattr(view, "slice_frame") and view.viewport_config.series_uid == uid
                         for tab in tabs for view in tab.viewports_by_id.values()) or any(
            key.startswith(uid + "|") and "sliceFrame" in view
            for record in saved.values() for key, view in record.get("views", {}).items())
        # A failed header can leave the grid unchanged. Reject a replacement
        # before it reaches any derived view, including cached 2D planes.
        if restriction and (has_planes or kinds - {TabType.TWO_D, TabType.TAG}):
            raise ValueError(message(restriction) + "\n" + message("import.keepReconstruction"))
        if any(not can_reopen_stack(current, kind) for kind in kinds):
            raise ValueError(message("import.keepStackViews"))
        if previous.phases != current.phases:
            _validate_phases(previous, current, tabs, saved.values())
        same_instances = previous.instances == current.instances
        if (same_instances and original_only_reason(previous) == restriction
                and getattr(previous, "unreadable_instances", ()) == getattr(current, "unreadable_instances", ())):
            continue
        if not same_instances and _uses_fusion(tabs, saved) and _fusion_owners(previous) != _fusion_owners(current):
            # Approval belongs to the pair seen by the user, including any
            # linked volume. Do not replace either half of the catalog.
            raise ValueError(message("import.fusionIdentityChanged"))
        document = getattr(workspace.parent(), "workspaceDocumentController", None)
        change = StackRefresh(previous, current, status_only=same_instances,
                              source_hashes=getattr(document, "_source_hashes", None), recheck_sources=recheck_sources)
        for tab in tabs:
            if tab.tab_config.tab_type == TabType.TAG:
                change.tag_page(tab.tagController.currentPage)
        reconstruction = None
        if change.grid_changed:
            _validate_volume_edits(workspace, tabs, saved)
        if has_planes or kinds & {TabType.MPR, TabType.COMPARE_MPR, TabType.PETCT_FUSION, TabType.THREE_D, TabType.CPR}:
            try:
                reconstruction = ReconstructionRefresh(previous, current, change.positions)
            except (ValueError, VolumeBuildError) as exc:
                raise ValueError(message("import.keepReconstruction")) from exc
            if reconstruction.offset is None:
                raise ValueError(message("import.keepReconstruction"))
        if has_planes:
            change.orthogonal = reconstruction
        for key, record in saved.items():
            if record["type"] == TabType.CPR and change.grid_changed:
                record["edits"]["cpr"]["source"]["fingerprint"] = ""
            elif not (change.closed(record) or (reconstruction and reconstruction.closed(record))):
                continue
            closed[key] = dumps(record)
        changes.append((tabs, change, reconstruction))

    def apply():
        workspace._closed_tab_snapshots.update(closed)
        refreshed = set()
        for tabs, change, reconstruction in changes:
            meta = workspace._series_catalog.get_series_display_meta(change.uid)
            for tab in tabs:
                kind = tab.tab_config.tab_type
                if kind == TabType.FOUR_D:
                    # The session owns an explicit, ordered subset of phase identifiers.
                    continue
                tab._tab_config = replace(tab.tab_config, series_metas=tuple(
                    meta if m.series_uid == change.uid else m for m in tab.tab_config.series_metas))
                if kind == TabType.TAG:
                    tab.tagController.refresh_series(change.current, change)
                    continue
                if kind == TabType.MONTAGE:
                    tab.activeViewport.refresh_montage(meta)
                    tab.toolController.set_series_capabilities(meta)
                    continue
                if hasattr(tab, "pet_display"):
                    tab.refresh_pet_series(change, meta, reconstruction)
                    continue
                if kind in (TabType.MPR, TabType.COMPARE_MPR):
                    reconstruction.refresh(tab, meta)
                    continue
                if kind == TabType.CPR:
                    if change.grid_changed:
                        tab.refresh_references(meta)
                    continue
                if kind == TabType.THREE_D:
                    view = tab.activeViewport
                    if change.grid_changed and not getattr(view, "isFusionVolume", False):
                        view.refresh_volume(meta)
                    elif view.viewport_config.series_uid == change.uid:
                        # The fusion source supplies pixels, but its CT metadata
                        # must follow the same catalog revision as the 3D tab.
                        view.viewport_config = replace(view.viewport_config, series_meta=meta)
                    continue
                views = [v for v in tab.viewports_by_id.values()
                         if v.viewport_config.series_uid == change.uid and hasattr(v, "refresh_stack")]
                planes = [v for v in tab.viewports_by_id.values()
                          if v.viewport_config.series_uid == change.uid and hasattr(v, "slice_frame")]
                referenced = set()
                if (planes or views and change.moved) and tab.historyController is not None:
                    for view in views:
                        view.qaController.index_history_frames(change)
                    referenced = tab.historyController.reindex_stack(change)
                for view in views:
                    view.refresh_stack(meta, change)
                    refreshed.add(view)
                if views and tab.activeViewport in views:
                    tab.toolController.set_series_capabilities(tab.activeViewport.viewport_config.series_meta)
                if views and hasattr(tab, "refresh_window_link"):
                    tab.refresh_window_link()
                if (change.grid_changed or change.completeness_changed) and hasattr(tab, "twoDLayout"):
                    tab.twoDLayout.cellsChanged.emit()
                for view in planes:
                    reconstruction.refresh_plane(view, meta, referenced)
        recheck_stack_sources(workspace, recheck_sources, refreshed)
    return apply
