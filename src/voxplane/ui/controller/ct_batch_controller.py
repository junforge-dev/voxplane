"""One local research queue shared by all viewer windows."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, Property, QStandardPaths, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from isotome_core.errors import error_code
from voxplane.i18n import message
from voxplane.i18n.widgets import QFileDialog
from voxplane.ui.background import submit_job


class CtBatchController(QObject):
    changed = Signal()
    openRequested = Signal()
    _progress = Signal(object)
    _finished = Signal(object)

    def __init__(self, parent=None, *, root=None, tools_root=None):
        super().__init__(parent)
        self.root = Path(root) if root else Path(
            QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "ct-batches"
        self.tools_root = tools_root
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ct-batch")
        self._closed = False
        self._cancel, self._pause = Event(), Event()
        self._manifest = self._output = ""
        self._features = False
        self._plan = self._run = None
        self._operation = self._error = ""
        self._state = "idle"
        self._details = {}
        self._progress.connect(self._update)
        self._finished.connect(self._receive)

    @Property(bool, notify=changed)
    def busy(self):
        return bool(self._operation)

    @Property("QVariantMap", notify=changed)
    def stateSnapshot(self):
        feature_list = ""
        if self._features:
            from voxplane.application.ct_batch_queue import FEATURE_UNITS
            feature_list = "  ·  ".join(f"{key.split('_')[-1]} ({unit})" for key, unit in FEATURE_UNITS.items())
        return dict(self._details, featureList=feature_list, status=self._state, error=self._error, busy=self.busy,
                    manifest=self._manifest, output=self._output, features=self._features,
                    workspaceCopy=Path(self._manifest).parent.parent == self.root / "selections",
                    canCheck=bool(self._manifest and not self.busy),
                    canRun=bool(self._plan and self._plan.jobs and not self._plan.tool_missing
                                and self._output and not self.busy),
                    canRetry=bool(self._run and not self.busy and any(
                        f.task != "preflight" and f.reason != "extent" for f in self._run.failures)),
                    hasCopies=(self.root / "selections").is_dir(),
                    canRecover=(self.root / "last.json").is_file() and not self.busy,
                    running=self._operation == "running", pauseRequested=self._pause.is_set())

    def _reset(self):
        self._plan = self._run = None
        self._state, self._error, self._details = "idle", "", {}
        self.changed.emit()

    @Slot()
    def chooseManifest(self):
        if not self.busy:
            path, _ = QFileDialog.getOpenFileName(None, message("batch.manifest"), "", "CSV (*.csv)")
            if path:
                self._check_manifest(path)

    def _check_manifest(self, path):
        if self._manifest and path != self._manifest:
            self._output = ""
        self._manifest = path
        self.preflight()

    @Slot(str)
    def loadManifest(self, path):
        if path and not self.busy:
            self._check_manifest(path)
            self.openRequested.emit()

    @Slot()
    def chooseOutput(self):
        if not self.busy:
            path = QFileDialog.getExistingDirectory(None, message("batch.output"), self._output)
            if path and path != self._output:
                self._output = path
                self._error = ""
                if self._run:
                    # A previous folder and Retry must not masquerade as results
                    # in the newly chosen destination.
                    self._run = None
                    self._state = "ready"
                    self._details = self._preview(self._plan)
                self.changed.emit()

    @Slot(bool)
    def setFeatures(self, enabled):
        if not self.busy and enabled != self._features:
            self._features = enabled
            self._reset()

    def prepareSelection(self, collect):
        """collect(cancel: Event) returns a frozen, private workspace CSV path."""
        if self.busy or self._closed:
            return False
        self._manifest = self._output = ""
        self._reset()
        started = self._submit("preparing", collect)
        self.openRequested.emit()
        return started

    @Slot()
    def recover(self):
        if self.busy:
            return
        try:
            saved = json.loads((self.root / "last.json").read_text(encoding="utf-8"))
            manifest, output, features = saved["manifest"], saved["output"], saved["features"]
            if not isinstance(manifest, str) or not isinstance(output, str) or type(features) is not bool:
                raise ValueError
        except (KeyError, OSError, ValueError, TypeError):
            self._error = "manifest"
            self.changed.emit()
            return
        self._manifest, self._output, self._features = manifest, output, features
        self._reset()
        self.preflight()

    @Slot()
    def preflight(self):
        if not self.stateSnapshot["canCheck"]:
            return
        self._reset()
        manifest, features = self._manifest, self._features

        def check(cancel):
            from voxplane.application.ct_batch_queue import preflight
            return preflight(manifest, features=features, tools_root=self.tools_root, root=self.root,
                             cancel=cancel, progress=self._progress.emit)
        self._submit("checking", check)

    @Slot()
    def start(self):
        self._execute(None)

    @Slot()
    def retry(self):
        if self.stateSnapshot["canRetry"]:
            self._execute(self._run)

    def _execute(self, retry):
        if not self.stateSnapshot["canRun"]:
            return
        plan, output = self._plan, self._output
        self._run = None
        self._details = self._preview(plan)

        def run(cancel):
            from voxplane.application.ct_batch_queue import execute
            return execute(plan, self.root, output, cancel=cancel, pause=self._pause,
                           progress=self._progress.emit, retry=retry)
        self._submit("running", run)

    def _submit(self, operation, work):
        if self._closed:
            return False
        self._cancel, self._pause = Event(), Event()
        self._operation = self._state = operation
        self._error = ""
        job = partial(work, self._cancel)
        self.changed.emit()

        def done(future):
            if not self._closed:
                self._finished.emit(future)

        return submit_job(self._executor, job, done) is not None

    @Slot()
    def togglePause(self):
        if self._operation == "running" and not self._cancel.is_set():
            if self._pause.is_set():
                self._pause.clear()
                self._state = "running"
            else:
                self._pause.set()
                self._state = "pausing"
            self.changed.emit()

    @Slot()
    def cancel(self):
        if self.busy:
            self._state = "cancelling"
            self._cancel.set()
            self.changed.emit()

    @Slot(object)
    def _update(self, event):
        if not self._closed and self.busy and not self._cancel.is_set():
            if "paused" in event:
                self._state = "paused" if event["paused"] else "running"
            self._details.update(event)
            self.changed.emit()

    @staticmethod
    def _preview(plan):
        # The viewer numbers phases from 1. Keep the zero-based manifest
        # index visible alongside it without changing any exported fields.
        sample = dict(plan.sample, phaseNumber=plan.sample["phase"] + 1) if plan.sample else {}
        return dict(plan.counts, sample=sample, issues=[vars(i) for i in plan.issues],
                    toolMissing=plan.tool_missing, version=plan.engine.versions["version"] if plan.engine else "")

    @Slot(object)
    def _receive(self, future):
        if self._closed:
            return
        from voxplane.application.ct_batch import InputError
        operation, self._operation = self._operation, ""
        try:
            result = future.result()
        except InterruptedError:
            self._state = "cancelled"
        except Exception as exc:
            self._state = "failed"
            self._error = {"preparing": "selection", "checking": "manifest", "running": "output"}[operation]
            if error_code(exc) == "errors.workerStart":
                self._error = "worker"
            elif isinstance(exc, MemoryError):
                self._error = "memory"
            elif isinstance(exc, InputError) and str(exc) == "changed":
                self._error = "changed"
                self._plan = None
                self._details.clear()
        else:
            if operation in ("preparing", "checking") and self._cancel.is_set():
                self._state = "cancelled"
            elif operation == "preparing":
                self._check_manifest(str(result))
                return
            elif operation == "checking":
                self._plan = result
                self._state = "ready"
                self._details = self._preview(result)
            else:
                self._run = result
                self._state = "complete"
                self._details.update(folder=str(result.output), rows=len(result.rows),
                                     failures=len(result.failures), issues=[vars(i) for i in result.failures],
                                     seconds=round(result.elapsed, 2))
        self._pause.clear()
        self.changed.emit()

    @Slot()
    def manageCopies(self):
        if not self.busy:
            self._show_folder(self.root / "selections")

    def _show_folder(self, folder):
        if not folder.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self._error = "output"
            self.changed.emit()

    @Slot(bool)
    def reveal(self, private):
        if self._run:
            self._show_folder(self._run.mapping.parent if private else self._run.output)

    def shutdown(self):
        self._closed = True
        self._cancel.set()
        self._executor.shutdown(wait=True, cancel_futures=True)
