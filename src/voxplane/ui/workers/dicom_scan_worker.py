from voxplane.i18n.messages import error_message
from voxplane.i18n import message as _msg
import logging
import time
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from threading import Event

from PySide6.QtCore import QObject, Slot, Signal, QThread

from isotome_core.errors import IsotomeValueError
from isotome_core.source_identity import FileRevision, file_revision
from voxplane.application.series_catalog import ImportInputs
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.local_import import LocalImportSource, LocalImportStore, ImportCancelled, ImportErrorDetail
from voxplane.core.series_import import SeriesImportIndex, merge_import_snapshot

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _RecheckSources:
    paths: frozenset[Path]
    file_ids: frozenset[tuple[int, int]] = frozenset()
    revisions: frozenset[FileRevision] = frozenset()

    @classmethod
    def scanned(cls, paths, snapshot, cancelled, *, selected=()):
        # Merge considers only the incoming studies. A readable replacement
        # from a different patient can occupy an open frame's path without
        # changing its old catalog row. Index only the raw incoming batch.
        skipped = set(paths)
        revisions = set()
        for series in snapshot.series:
            if cancelled():
                return ()
            if not skipped:
                break
            for item in series.instances:
                if item.path in skipped and item.source_revision is not None:
                    revisions.add(item.source_revision)
                    skipped.remove(item.path)
                    if not skipped:
                        break
        ids = {(r.device, r.inode) for r in revisions if r.inode}
        # Unreadable headers and discarded duplicates have no indexed
        # revision. Probe only those paths for aliases such as hard links.
        for path in skipped:
            if cancelled():
                return ()
            try:
                info = path.stat()
            except OSError:
                continue  # The original path still requires a revision check.
            if info.st_ino:
                ids.add((info.st_dev, info.st_ino))
        # Staging omits deleted files and replaces archives with their
        # extracted paths. Keep the original selection as well.
        return cls(frozenset(chain(paths, selected)), frozenset(ids), frozenset(revisions))

    def _covers(self, path):
        return path in self.paths or any(parent in self.paths for parent in path.parents)

    @classmethod
    def rejected(cls, paths, displayed_revisions):
        # Preparation can fail before a single staged path is returned. Check
        # only displayed sources under this selection, off the UI thread. A
        # broken sibling must not interrupt a healthy image or its cine.
        scope = cls(frozenset(paths))
        revisions = set()
        for revision in displayed_revisions:
            path = Path(revision.path)
            if scope._covers(path):
                try:
                    revisions.add(file_revision(path))
                except (OSError, IsotomeValueError):
                    continue  # The render worker will report the unavailable image.
                except Exception:
                    # A failed probe must not suppress the original failed signal,
                    # which also tells the scan thread to exit.
                    logger.exception("Could not verify an open source after a rejected import")
        return replace(scope, revisions=frozenset(revisions))

    def __contains__(self, item):
        revision = item.source_revision
        if revision in self.revisions:
            return False
        return self._covers(item.path) or (revision is not None
                                          and (revision.device, revision.inode) in self.file_ids)


class DicomScanWorker(QObject):
    finished = Signal(object)
    failed = Signal(object)
    process = Signal(object)
    inputsResolved = Signal(object)
    status = Signal(object)
    progress = Signal(int, int, int, int)
    first_preview_interval = 0.12
    large_import_preview_interval = 0.03
    process_report_interval = 0.75
    first_view_timeout = 0.25

    def __init__(self, paths, store=None, *, base_series=None, excluded_recent_roots=(), displayed_revisions=()):
        super().__init__()
        self.paths = (paths,) if isinstance(paths, (str, Path, LocalImportSource)) else tuple(paths)
        self.store = store or LocalImportStore()
        self._base_series = SeriesImportIndex(base_series if base_series is not None else ())
        self._phase_reference_series = dict(self._base_series)
        self._process_pending = Event()
        self._preview_resume: Event | None = None
        self._excluded_recent_roots = excluded_recent_roots
        self._displayed_revisions = displayed_revisions
        self.recent_paths = []
        self.recent_directories = set()
        self.recent_directory = ''
        self.recheck_sources = ()

    def acknowledge_process(self):
        self._process_pending.clear()

    def prioritize_first_view(self) -> Event | None:
        """Give the first 2D page a single turn without competing for Python callbacks."""
        if self._preview_resume is not None:
            return None
        self._preview_resume = Event()
        return self._preview_resume

    def resume_scan(self) -> None:
        if self._preview_resume is not None:
            self._preview_resume.set()

    def _merge_snapshot(self, result):
        # All sorting, duplicate merging and phase linking happen off the GUI thread.
        merged = merge_import_snapshot(result, self._base_series,
                                       phase_reference_series=self._phase_reference_series)
        self._phase_reference_series.update({s.series_instance_uid: s for s in merged.series})
        return merged

    def _inspect_inputs(self, cancelled):
        # Retain selection order for history. Reuse the root probes to guard
        # pending inputs without enumerating or statting the tree on save.
        selected, directories, identities = {}, set(), set()
        # Finish checking the entire batch on error. Otherwise a missing first
        # entry can leave later files untyped on retry.
        sources, error = [], None
        for item in self.paths:
            if cancelled():
                raise ImportCancelled()
            try:
                path = Path(item).expanduser().resolve()
                if path not in selected:
                    selected[path] = None
                    info = path.stat()
                    if info.st_ino:
                        identities.add((info.st_dev, info.st_ino))
                    directory = S_ISDIR(info.st_mode)
                    if directory:
                        directories.add(path)
                    if directory or S_ISREG(info.st_mode):
                        selected[path] = LocalImportSource(str(path), directory)
                    else:
                        error = error or 'text.0197'
            except (FileNotFoundError, NotADirectoryError):
                error = error or 'text.0195'
                sources.append(item)
                continue
            except (OSError, ValueError, RuntimeError):
                error = error or 'text.0545'
                sources.append(item)
                continue
            # Check even duplicate selections. On retry preserve every explicit
            # kind and bind dropped URLs to their first successful inspection.
            observed = selected[path]
            if isinstance(item, LocalImportSource):
                if observed is not None and item.directory != observed.directory:
                    error = error or 'text.0545'
                sources.append(item)
            else:
                sources.append(observed or item)
        self.paths = tuple(sources)
        self.inputsResolved.emit(ImportInputs(frozenset(selected), frozenset(directories), frozenset(identities)))
        return selected, directories, error

    @Slot()
    def run(self):
        latest = None
        files = selected = ()
        cancelled = QThread.currentThread().isInterruptionRequested

        def failed(reason):
            if self._base_series and selected:
                self.recheck_sources = _RecheckSources.rejected(chain(files, selected), self._displayed_revisions)
            self.failed.emit(reason)

        try:
            # Resolve/probe inputs here, never on startup or the GUI thread.
            selected, directories, error = self._inspect_inputs(cancelled)
            if error:
                # Recheck open images even when a selected root has vanished.
                raise ImportErrorDetail(_msg(error))
            excluded = [Path(root).resolve() for root in self._excluded_recent_roots]
            found = set()

            def image_found(path):
                # Once every selected source yielded an image the history is
                # complete. Avoid resolving every path again on large stacks.
                if len(found) == len(selected):
                    return
                source = self.store.source_for(path)
                private_roots = [*excluded, *([self.store._root] if self.store._root else [])]
                if any(source.is_relative_to(root) for root in private_roots):
                    return
                if source in selected:
                    found.add(source)
                found.update(parent for parent in source.parents if parent in directories)

            with self.store.staged_inputs(
                tuple(selected.values()), cancelled=cancelled, progress=self.status.emit,
            ) as (files, retain):
                def retain_snapshot(snapshot):
                    if snapshot is not None:
                        retain(i.path for series in snapshot.series for group in (series, *series.phases)
                               for i in group.instances)

                self.status.emit(_msg('text.0546'))
                last_progress = 0.0
                last_preview = time.monotonic()
                preview_due = False
                interval = self.process_report_interval
                first_interval = interval
                if not self._base_series:
                    # Show large studies sooner. Keep the longer grace period on
                    # small inputs that often finish without building a preview.
                    first_interval = min(interval, self.first_preview_interval)
                    if len(files) >= 512:
                        first_interval = min(first_interval, self.large_import_preview_interval)

                def report(processed, dicom, skipped):
                    nonlocal last_progress, preview_due
                    gate = self._preview_resume
                    if gate is not None and not gate.is_set() and processed < len(files):
                        # Yield only the worker and only once. A delayed UI
                        # event or a closed window cannot stall the scan.
                        gate.wait(self.first_view_timeout)
                        gate.set()
                    now = time.monotonic()
                    # Offer a useful first row early only in an empty workspace
                    # with most of the scan still ahead. The final snapshot is
                    # unconditional, so don't rebuild it on the last file.
                    early = latest is None and 2 * processed < len(files)
                    preview_due = (dicom > 0 and processed < len(files)
                                   and now - last_preview >= (first_interval if early else interval))
                    if now - last_progress >= 0.15 or processed == len(files):
                        last_progress = now
                        self.progress.emit(processed, len(files), dicom, skipped)

                existing_studies = {s.study_instance_uid for s in self._base_series.values()}
                existing_sources = {group.instances[0].series_instance_uid
                                    for s in self._base_series.values()
                                    for group in (s, *s.phases) if group.instances}
                deferred = result = None
                for result in DicomFolderScanner().scan_files(
                    files, folder=Path(self.paths[0]).parent, cancelled=cancelled,
                    snapshot_interval=first_interval,
                    can_publish=lambda: preview_due and deferred is None and not self._process_pending.is_set(),
                    progress=report,
                    image_found=image_found,
                ):
                    # Extending an existing study can affect an open reconstruction
                    # or its temporal peers. Only publish the validated final grid,
                    # never a prefix which a later slice might invalidate.
                    if (deferred is not None
                            or any(s.study_instance_uid in existing_studies for s in result.series)
                            or any(study in existing_studies or (not study and uid in existing_sources)
                                   for study, uid, _, _ in result.unreadable_sources)):
                        deferred = result
                        continue
                    latest = self._merge_snapshot(result)
                    if not self._process_pending.is_set():
                        # At most one preview waits in the GUI event queue.
                        self._process_pending.set()
                        retain_snapshot(latest)
                        self.process.emit(latest)
                        last_preview = time.monotonic()
                if deferred is not None and not cancelled():
                    latest = self._merge_snapshot(deferred)
                retain_snapshot(latest)
            if not cancelled():
                if self._base_series and result is not None:
                    self.recheck_sources = _RecheckSources.scanned(files, result, cancelled, selected=selected)
                accepted = [path for path in selected if path in found]
                self.recent_paths = [str(path) for path in accepted]
                self.recent_directories = {str(path) for path in accepted if path in directories}
                if accepted:
                    first = accepted[0]
                    self.recent_directory = str(first if first in directories else first.parent)
            self.finished.emit(latest)
        except ImportCancelled:
            self.finished.emit(latest)
        except IsotomeValueError as error:
            failed(error_message(error))
        except ImportErrorDetail as error:
            logger.exception("Local import rejected")
            failed(error_message(error))
        except Exception:
            logger.exception("Local import failed")
            failed(_msg('text.0547'))
