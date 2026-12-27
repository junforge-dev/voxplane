from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from voxplane.core.clip_index import ClipIndex, EMPTY, clip_index
from voxplane.core.series_import import SeriesImportIndex
from voxplane.model import DicomFolderScanSnapshot, DicomSeriesRecord, SeriesDisplayMeta


@dataclass(frozen=True, slots=True)
class DisplaySeries(SeriesDisplayMeta):
    clip_index: ClipIndex = EMPTY
    original_only_reason: str = ""
    volume_reason: str = ""
    # Only mixed stacks need a per-slice table. Keys stay local to this series.
    window_domains: tuple[int, ...] = field(default=(), repr=False)


def _window_domains(series):
    items = series.instances
    if len(items) < 2 or series.modality.upper() == "PT":
        return ()
    first = items[0].fallback_calibration
    if all(i.fallback_calibration == first for i in items):
        return ()
    domains = {}
    return tuple(domains.setdefault(i.fallback_calibration, len(domains)) for i in items)


@dataclass(frozen=True, slots=True)
class ImportInputs:
    """A local selection is at risk before its first catalogue update."""
    paths: frozenset[Path] | None = None
    directories: frozenset[Path] = frozenset()
    identities: frozenset[tuple[int, int]] = frozenset()

    def covers(self, path, info):
        if self.paths is None:
            return True  # Still resolving. Only new destinations are safe.
        if path in self.paths or (info.st_dev, info.st_ino) in self.identities:
            return True
        if self.directories:
            # A hard link may refer to an unvisited member of the tree.
            if info.st_nlink > 1:
                return True
            # Also catch alternate spellings of a directory on case-insensitive volumes.
            for parent in path.parents:
                if parent in self.directories:
                    return True
                directory = parent.stat()
                if (directory.st_dev, directory.st_ino) in self.identities:
                    return True
        return False


class SeriesCatalog:
    def __init__(self) -> None:
        self._series_by_uid = SeriesImportIndex()
        self._archives = frozenset()
        self.import_inputs: ImportInputs | None = None
        self._workspace_generation = 0

    @property
    def workspace_generation(self) -> int:
        """A new or restored workspace invalidates open file dialogs, even with identical UIDs."""
        return self._workspace_generation

    def source_check(self, uids: Iterable[str]) -> Callable[[], bool]:
        """Keep a dialog bound to the immutable series records it started with."""
        generation = self._workspace_generation
        records = {uid: self.get_series(uid) for uid in set(uids)}

        def unchanged():
            return generation == self._workspace_generation and all(
                record is not None and self.get_series(uid) is record for uid, record in records.items())

        return unchanged

    def update(self, process: DicomFolderScanSnapshot, *, archives=()) -> None:
        self._archives = self._archives.union(archives)
        self._series_by_uid.accept(process)

    def replace(self, process: DicomFolderScanSnapshot | None, *, archives=()) -> None:
        self._workspace_generation += 1
        self._archives = frozenset(archives)
        self._series_by_uid = SeriesImportIndex()
        if process is not None:
            self._series_by_uid.accept(process)

    def references_directory(self, root: Path) -> bool:
        return (any(path.is_relative_to(root) for path in self._archives)
                or any(instance.path.is_relative_to(root)
                       for series in self._series_by_uid.values()
                       for group in (series, *series.phases) for instance in group.instances))

    def check_output_path(self, target):
        """Guard all open inputs, independently of which results were selected."""
        from voxplane.i18n import message
        target = Path(target)
        try:
            destination = target.stat()
        except FileNotFoundError:
            return  # The usual new export needs no catalog walk.
        resolved = target.resolve()
        pending = self.import_inputs
        if pending is not None and pending.covers(resolved, destination):
            raise ValueError(message("output.importPending"))
        error = message("output.protectSource")

        def matches(path, revision=None):
            if path == target or path == resolved:
                return True
            if revision is not None and revision.inode and destination.st_ino:
                return (revision.device, revision.inode) == (destination.st_dev, destination.st_ino)
            try:
                return path.samefile(target)
            except OSError:
                return False

        if any(matches(path) for path in self._archives):
            raise ValueError(error)
        # Scans include a physical file ID. Avoid one stat per frame on
        # large series, and include phases linked from other series.
        for record in self.snapshot().values():
            for group in (record, *record.phases):
                if any(matches(i.path, i.source_revision) for i in group.instances):
                    raise ValueError(error)

    def snapshot(self):
        """Copy the index for background import; records are replaced, not mutated."""
        return self._series_by_uid.copy()

    def get_series(self, series_uid: str) -> DicomSeriesRecord | None:
        return self._series_by_uid.get(series_uid)

    def get_series_display_meta(self, series_uid: str) -> SeriesDisplayMeta | None:
        series = self._series_by_uid.get(series_uid, None)
        if series is None:
            return None
        clips = clip_index(series)
        first_instance = series.instances[clips.initial] if series.instances else None
        from voxplane.core.ct import ct_hu_tools_supported
        from voxplane.application.view_capabilities import view_capabilities, physical_spacing
        caps = view_capabilities(series)
        color = any(i.samples_per_pixel > 1 or i.photometric_interpretation == "PALETTE COLOR" for i in series.instances)
        calibrated = all(physical_spacing(i) for i in series.instances)
        modality = series.modality.upper()
        hu_ct = modality == "CT" and ct_hu_tools_supported(series)
        return DisplaySeries(
            clip_index=clips,
            original_only_reason=caps.original_only_reason,
            volume_reason=caps.volume_reason,
            window_domains=() if caps.presentation_only or hu_ct else _window_domains(series),
            presentation_only=caps.presentation_only,
            presentation_calibrated=caps.presentation_only and calibrated,
            pixel_aspect=first_instance.image_facts.pixel_aspect if first_instance and first_instance.image_facts else 1.,
            is_color=color, color_calibrated=bool(calibrated),
            supports_ct_analysis=(not caps.presentation_only and not color
                                  and (hu_ct or modality in ("MR", "PT"))),
            scalar_ct=bool(series.modality.upper() == "CT" and first_instance
                           and first_instance.ct_scalar_domain and all(
                               i.ct_scalar_domain == first_instance.ct_scalar_domain for i in series.instances)),
            series_uid=series.series_instance_uid,
            patient_name=series.patient_name,
            patient_id=series.patient_id,
            patient_id_issuer=series.patient_id_issuer,
            patient_id_scope=series.patient_id_scope,
            modality=caps.modality,
            study_description=series.study_description,
            series_description=series.series_description,
            phase_identifiers=series.phase_identifiers,
            phase_descriptions=tuple((p.phase_identifier, p.instances[0].series_description)
                                     for p in series.phases if p.instances),
            supports_four_d=series.supports_four_d and caps.permits("4d"),
            initial_phase_identifier=series.initial_phase_identifier,
            slice_count=series.dicom_file_count,
            study_uid=series.study_instance_uid,
            study_date=series.study_date,
            study_time=series.study_time,
            frame_of_reference_uid="" if caps.presentation_only else series.frame_of_reference_uid,
            slice_geometries=() if caps.presentation_only else tuple(
                (i.image_position_patient, i.image_orientation_patient, i.pixel_spacing, i.rows, i.columns)
                for i in series.instances),
            rows=series.rows,
            columns=series.columns,
            series_number=series.series_number,
            pixel_spacing=(
                physical_spacing(first_instance)
                if first_instance else None
            ),
            mr_parameters=first_instance.mr_parameters if first_instance and not caps.presentation_only else None,
            patient_sex=(
                first_instance.patient_sex if first_instance else ""
            ),
            patient_age=(
                first_instance.patient_age if first_instance else ""
            ),
            acquisition_datetime=(
                first_instance.acquisition_datetime
                if first_instance else ""
            ),
            kvp=first_instance.kvp if first_instance else None,
            tube_current_ma=(
                first_instance.tube_current_ma
                if first_instance else None
            ),
            slice_thickness=(
                first_instance.slice_thickness
                if first_instance else None
            ),
        )
