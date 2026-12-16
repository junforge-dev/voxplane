"""Scope and validate source files used by frozen reports."""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from isotome_core.source_identity import FileRevision, check_source_revision, file_revision
from voxplane.i18n import message as _msg


def _scope(row):
    return row["_series_uid"], row.get("_phase_identifier"), row.get("_stack_index")


def report_instances(catalog, row):
    """A stack result only uses one frame. A reconstruction needs its entire phase."""
    uid, phase, index = _scope(row)
    series = catalog.get_series(uid)
    if series is None:
        raise ValueError(_msg("results.invalidSource"))
    if index is not None:
        if not 0 <= index < len(series.instances):
            raise ValueError(_msg("report.analysisUnavailable", id=row["id"]))
        return (series.instances[index],)
    group = series.phase_by_identifier(phase) if phase is not None else series
    if not group or not group.instances:
        raise ValueError(_msg("report.analysisUnavailable", id=row["id"]))
    return group.instances


@dataclass(frozen=True)
class ReportSources:
    """Freeze the selected files in the worker, without decoding a volume for a table."""

    _files: dict[Path, tuple[FileRevision, str]]
    _check_output: Callable[[Path], None] | None = None

    @classmethod
    def frame(cls, revision, check_output=None):
        return cls({Path(revision.path): (revision, "QA")} if revision else {}, check_output)

    @classmethod
    def capture(cls, rows, catalog, cancelled, check_output=None):
        files = {}
        seen = set()
        for row in rows:
            if _scope(row) in seen:
                continue
            seen.add(_scope(row))
            for item in report_instances(catalog, row):
                if cancelled.is_set():
                    raise InterruptedError()
                try:
                    if item.path in files:
                        check_source_revision(item, files[item.path][0])
                    else:
                        files[item.path] = check_source_revision(item), row["id"]
                except (ValueError, OSError) as exc:
                    # Legacy workspaces may lack a recorded revision and an
                    # archived illustration. Rendering handles that warning.
                    if item.source_revision is None and isinstance(exc, FileNotFoundError):
                        continue
                    raise ValueError(_msg("report.analysisUnavailable", id=row["id"])) from exc

        return cls(files, check_output)

    def verify(self, target=None):
        """Called after generation, just before replacement, also on preview save."""
        destination = None
        if target is not None:
            if self._check_output is not None:
                self._check_output(target)
            try:
                destination = Path(target).stat()
            except FileNotFoundError:
                pass
        for path, (revision, identifier) in self._files.items():
            try:
                same = file_revision(path) == revision
            except OSError:
                same = False
            if not same:
                raise ValueError(_msg("report.analysisUnavailable", id=identifier))
            if destination and (destination.st_dev, destination.st_ino) == (revision.device, revision.inode):
                raise ValueError(_msg("report.protectSource"))
