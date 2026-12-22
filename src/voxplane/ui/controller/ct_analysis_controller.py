"""Run optional CT tools off the GUI thread and retain results on the source tab."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from uuid import uuid4
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import weakref

from PySide6.QtCore import QObject, Property, Signal, Slot
from shiboken6 import isValid

from voxplane.core.ai_tasks import TASKS
from voxplane.core.ct_analysis_state import DECISIONS, group_key, review_rows, selected_run, task_runs
from voxplane.core.nrrd_exchange import write_nrrd
from voxplane.i18n import error_message, localize, message
from voxplane.i18n.qt import translated_property
from voxplane.i18n.widgets import QFileDialog
from voxplane.infrastructure.local_inference_process import run_process
from voxplane.ui.background import submit_job
from voxplane.ui.reading_identity import job_source_label, private_ct_title, tab_hides_identity
from .tab.analysis_source import analysis_source, analysis_start_source, same_source
from .tab.disposal import disconnect_disposal, watch_disposal


def _context(tab, *, starting=False):
    return analysis_start_source(tab) if starting else analysis_source(tab, require_ready=False)


def _source_title(series, phase):
    title = (series.series_description if series else '') or 'CT'
    if phase is not None:
        title += ' · ' + message('autoSeg.phase', phase=phase + 1)
    return title


def _mask_record(voi, volume):
    record = voi._record()
    if (not record or record['kind'] != 'segmentation' or record['series'] != volume.series_uid
            or not voi.in_displayed_run(record, volume)):
        return None
    if 'mask' in record:
        return dict(record)
    result = voi.evaluations.get(record['id'])
    if result is None:
        return None
    return dict(record, mask=result.mask, mask_offset=result.offset,
                mask_affine=result.geometry.voxel_to_patient)


def _analyze(tool, paths, volume, phase, record, cancel):
    from voxplane.core import ct_radiomics, nodule_detection

    if tool == 'renalCysts':
        from voxplane.core.renal_cysts import run_renal_cysts
        return run_renal_cysts(paths, volume, phase, cancel)

    with TemporaryDirectory(prefix='voxplane-ct-analysis-') as temporary:
        folder = Path(temporary)
        from isotome_ai import bridge_path
        if tool == 'nodules':
            pixels = nodule_detection.prepare_detection_pixels(volume, 'CT')
            write_nrrd(folder / 'source.nrrd', pixels,
                       volume.geometry.voxel_to_patient, cancelled=cancel.is_set, compression_level=1)
            request = {'bundle': str(paths.models), 'device': 'auto'}
            (folder / 'request.json').write_text(json.dumps(request), encoding='utf-8')
            command = [str(paths.python), str(bridge_path('nodule_detection_bridge.py')), 'run', str(folder)]
        else:
            provenance = ct_radiomics.prepare_inputs(folder, volume, record, modality='CT',
                                                     phase=phase, cancelled=cancel.is_set)
            command = [str(paths.python), str(bridge_path('radiomics_bridge.py')), str(folder)]
        errors = []
        def on_event(event):
            if event.get('event') == 'error':
                errors.append(str(event.get('reason', '')))
        try:
            run_process(command, folder / 'worker.log', cancel, on_event, env=paths.env)
        except RuntimeError as exc:
            raise RuntimeError(errors[-1] if errors and errors[-1] else str(exc)) from exc
        if cancel.is_set():
            raise InterruptedError()
        if tool == 'nodules':
            result = json.loads((folder / 'result.json').read_text(encoding='utf-8'))
            result['affine'] = volume.geometry.voxel_to_patient.tolist()
            result['shape'] = list(volume.modality_pixels.shape)
            result['candidates'] = nodule_detection.validate_candidates(
                result, volume.geometry.voxel_to_patient, volume.modality_pixels.shape)
        else:
            result = ct_radiomics.read_result(folder, provenance)
            result.update(maskId=record['id'], maskName=record['name'])
        result.update(series=volume.series_uid, phase=phase, fingerprint=volume.fingerprint,
                      completed=datetime.now(timezone.utc).isoformat(timespec='seconds'))
        return result


@dataclass
class Batch:
    target: tuple
    series: object
    key: str
    id: str
    remaining: list
    states: dict
    cancelled: bool = False


class CtAnalysisController(QObject):
    changed = Signal()
    preparingPackageChanged = Signal()
    resultsChanged = Signal()
    lesionReviewRequested = Signal(QObject, str)
    _finished = Signal(object)
    _progress = Signal(object)
    _statusTranslated = Signal()

    def __init__(self, catalog, segmentation, parent=None, *, root=None):
        super().__init__(parent)
        self.catalog, self.segmentation, self.root = catalog, segmentation, root
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ct-analysis')
        self._closed = False
        self._tool = ''
        self._message = ''
        self._message_tool = ''
        self._installation_tool = ''
        self._preparing_package = ''
        self._download_percent = -1
        self._message_scope = None
        self._csv_failure = None
        self._source_series = None
        self._cancel = Event()
        self._target = None
        self._owner_connections = []
        self._source_title = ''
        self._footer_label = None
        self._revision = 0
        self._observed_tabs = weakref.WeakSet()
        self._foreground_cache = None
        self._batch = None
        self._task_states = weakref.WeakKeyDictionary()
        self._settings = segmentation.settings if segmentation is not None else None
        if self._settings:
            self._settings.sectionChanged.connect(self._settings_changed)
            segmentation.ct_job_busy = lambda: self.busy
        self._finished.connect(self._receive)
        self._progress.connect(self._progress_message)

    @property
    def busy(self):
        return bool(self._tool or self._batch)

    @Property(str, notify=changed)
    def activeTool(self):
        return self._tool

    @Property(str, notify=changed)
    def activeSourceTitle(self):
        return localize(self._footer_label(self._source_title, self._settings)) if self._footer_label else ""

    @translated_property(str, notify=_statusTranslated, notify_name="_statusTranslated", source_notify="changed")
    def statusMessage(self):
        return self._message

    @Property(str, notify=changed)
    def messageTool(self):
        return self._message_tool

    @Property(str, notify=changed)
    def installationTool(self):
        return self._installation_tool

    @Property(str, notify=preparingPackageChanged)
    def preparingPackage(self):
        return self._preparing_package

    def _set_preparing_package(self, package):
        # Model status reads the filesystem. Notify its consumers at the
        # installation boundary even if the same tool continues into analysis.
        if self._preparing_package != package:
            self._preparing_package = package
            self.preparingPackageChanged.emit()

    @Slot(result=str)
    def preparationElapsed(self):
        """Let the visible installer poll time without refreshing unrelated UI."""
        if not self._preparing_package:
            return ''
        elapsed = int(monotonic() - self._preparation_start)
        if elapsed < 5:
            return ''
        hours, rest = divmod(elapsed, 3600)
        minutes, seconds = divmod(rest, 60)
        return (f'{hours}:' if hours else '') + f'{minutes:02d}:{seconds:02d}'

    @Property(int, notify=changed)
    def downloadPercent(self):
        return self._download_percent

    @Property(int, notify=changed)
    def revision(self):
        return self._revision

    @Slot(object)
    def _set_message(self, value):
        self._message = value
        self.changed.emit()

    def _ai_enabled(self):
        return bool(self._settings and self._settings.section('services').get('aiEnabled'))

    @Slot(str)
    def _settings_changed(self, section):
        if section == "privacy" and self._tool:
            self.changed.emit()
        if section == 'services' and self._tool and self._tool != 'radiomics' and not self._ai_enabled():
            self.cancel()

    @Slot(object)
    def _progress_message(self, progress):
        owner, state, text, percent = progress
        if owner is not self._cancel or owner.is_set() or not self._tool or self._closed:
            return
        self._download_percent = percent
        if state == 'running':
            self._set_preparing_package('')
        if self._batch:
            self._batch.states[self._tool] = dict(state=state, message=text)
        self._set_message(text)

    @Property('QVariantList', constant=True)
    def taskCatalog(self):
        return list(TASKS)

    def observe_tab(self, tab):
        voi = getattr(tab, "_voi_controller", None)
        if voi is not None and tab not in self._observed_tabs:
            voi.analysisChanged.connect(self._notify_analysis)
            self._observed_tabs.add(tab)

    @Slot(QObject, result=bool)
    def supportsAnalysis(self, tab):
        self.observe_tab(tab)
        context = _context(tab)
        if not context:
            return False
        _, volume = context
        series = self.catalog.get_series(volume.series_uid)
        return bool(series and series.modality == 'CT' and volume.pixel_value_meta.unit.upper() == 'HU')

    @Slot(QObject, result=bool)
    def canAnalyzeNow(self, tab):
        return self.supportsAnalysis(tab) and bool(_context(tab, starting=True))

    @Slot(QObject, result='QVariantMap')
    def taskStates(self, tab):
        context = _context(tab)
        if not context:
            return {}
        voi, volume = context
        states = self._task_states.get(tab, {}).get(group_key(volume, voi._phase), {})
        return {key: dict(state=value['state'], message=localize(value['message']))
                for key, value in states.items()}

    @Slot(QObject, 'QVariantList')
    def runTasks(self, tab, ids):
        if (not self._ai_enabled() or self._closed or self._tool or self._batch
                or self.segmentation.busy or not self.supportsAnalysis(tab)):
            return
        valid_ids = {task['id'] for task in TASKS}
        if not ids or not all(isinstance(task, str) and task in valid_ids for task in ids):
            return
        tasks = list(dict.fromkeys(ids))
        context = _context(tab, starting=True)
        if not context:
            self._set_message(message('autoSeg.noTarget'))
            return
        voi, volume = context
        key = group_key(volume, voi._phase)
        states = self._task_states.setdefault(tab, {}).setdefault(key, {})
        states.update({task: dict(state='queued', message='') for task in tasks})
        self._batch = Batch((weakref.ref(tab), volume, voi._phase, None),
                            self.catalog.get_series(volume.series_uid), key, uuid4().hex, tasks, states)
        self._next_task()

    def _next_task(self):
        batch = self._batch
        if batch.cancelled or not self._valid_source(batch.target, batch.series):
            for task in batch.remaining:
                batch.states[task] = dict(state='cancelled', message=message('ctAi.cancelled'))
            batch.remaining.clear()
        if not batch.remaining:
            self._batch = None
            self.changed.emit()
            return
        task = batch.remaining.pop(0)
        self._message_scope = (batch.target[0], batch.key, '')
        self._source_series = batch.series
        self._start(task, batch.target)

    @Slot(QObject, str, result='QVariantList')
    def runsFor(self, tab, task):
        return [dict(id=r.get('runId', 'legacy'), completed=r.get('completed', ''),
                     model=r.get('model', ''), version=r.get('bundle_version') or r.get('version', ''),
                     findingCount=len(review_rows(r, task)))
                for r in reversed(task_runs(self._group(tab), task))]

    @Slot(QObject, str, str)
    def selectRun(self, tab, task, run_id):
        group = self._group(tab)
        voi = getattr(tab, "voiController", None)
        if voi is not None:
            voi.select_analysis_run(group, task, run_id)

    @Slot(str, result=str)
    def installationState(self, tool):
        from voxplane.infrastructure import managed_ai
        return managed_ai.status(tool, root=self.root)

    @Slot(QObject, str, result=bool)
    def ownsMessage(self, tab, tool):
        # Settings-only installs have no source tab or mask to own the action.
        if self._installation_tool or self._message_tool != tool:
            return False
        if self._message_scope is None:
            return True
        owner, key, mask_id = self._message_scope
        context = _context(tab)
        if owner() is not tab or not context:
            return False
        voi, volume = context
        return key == group_key(volume, voi._phase) and (tool != 'radiomics' or mask_id == voi.selectedId)

    @Slot(str, result='QVariantMap')
    def requirements(self, tool):
        from voxplane.infrastructure import managed_ai
        return managed_ai.requirements(tool)

    @Slot(QObject, result=bool)
    def hasVolumetricMask(self, tab):
        context = _context(tab)
        record = _mask_record(*context) if context else None
        if record is None or not self.supportsAnalysis(tab):
            return False
        from voxplane.core.ct_radiomics import mask_on_ct_grid, validate_foreground
        voi, volume = context
        try:
            crop, mask, offset, _ = mask_on_ct_grid(volume, record, modality="CT", phase=voi._phase)
        except ValueError:
            return False
        # Editing or recomputing a threshold replaces the mask. Rebinding QML
        # can recheck this same foreground many times without rescanning pixels.
        cache = self._foreground_cache
        position = tuple(offset)
        if cache and cache[0]() is mask and cache[1]() is volume.modality_pixels and cache[2] == position:
            return cache[3]
        try:
            validate_foreground(crop, mask)
            valid = True
        except ValueError:
            valid = False
        self._foreground_cache = weakref.ref(mask), weakref.ref(volume.modality_pixels), position, valid
        return valid

    @Slot(QObject, result=str)
    def sourceTitle(self, tab):
        context = _context(tab)
        if not context:
            return ''
        voi, volume = context
        if (self._settings and self._settings.section('privacy').get('hideIdentity')) or tab_hides_identity(tab):
            return localize(private_ct_title(volume.series_uid, voi._phase))
        series = self.catalog.get_series(volume.series_uid)
        return localize(_source_title(series, voi._phase))

    @Slot(str)
    def install(self, tool):
        if tool in ('nodules', 'radiomics', 'totalseg') and (tool == 'radiomics' or self._ai_enabled()):
            if not self._batch and not (self.segmentation and self.segmentation.busy):
                self._start(tool, None)

    @Slot(str, QObject)
    def analyze(self, tool, tab):
        if tool in ('nodules', 'renalCysts'):
            self.runTasks(tab, [tool])
            return
        if self._tool or self._batch or tool != 'radiomics':
            return
        self._message_tool = tool
        self._installation_tool = ''
        context = _context(tab)
        self._message_scope = None
        if context:
            voi, volume = context
            self._message_scope = weakref.ref(tab), group_key(volume, voi._phase), voi.selectedId
        if self.segmentation and self.segmentation.busy:
            self._set_message(message('ai.busy'))
            return
        if not _context(tab, starting=True):
            self._set_message(message('autoSeg.noTarget'))
            return
        if not self.supportsAnalysis(tab):
            self._set_message(message('autoSeg.unsupported'))
            return
        record = _mask_record(voi, volume)
        if record is None:
            self._set_message(message('ctAi.selectMask'))
            return
        if not self.hasVolumetricMask(tab):
            self._set_message(message('ctAi.selectMask'))
            return
        self._source_series = self.catalog.get_series(volume.series_uid)
        self._start(tool, (weakref.ref(tab), volume, voi._phase, record))

    def _start(self, tool, target):
        if self._closed or self._tool:
            return
        from voxplane.infrastructure import managed_ai
        self._message_tool = tool
        self._installation_tool = tool if target is None else ''
        if target is None:
            self._message_scope = None
        self._tool, self._target = tool, target
        self._cancel = cancel = Event()
        if target is not None:
            tab = target[0]()
            self._source_title = _source_title(self._source_series, target[2])
            if target[3] is not None:
                self._source_title += ' · ' + target[3]['name']
            def owner_closed():
                if self._cancel is cancel:
                    disconnect_disposal(self._owner_connections)
                    self.cancel()
            self._owner_connections = watch_disposal(tab, owner_closed)
            self._footer_label = job_source_label(tab, target[1].series_uid, target[2],
                                                  self._owner_connections, self.changed.emit)
        else:
            self._footer_label = None
            self._source_title = ''
        package = next((t['tool'] for t in self.taskCatalog if t['id'] == tool), tool)
        self._preparation_start = monotonic()
        self._download_percent = -1
        self._set_preparing_package(package)
        if self._batch:
            self._batch.states[tool] = dict(state='installing', message=message('ctAi.preparing'))
        self._set_message(message('ctAi.preparing'))
        options = {'root': self.root}
        if package == 'totalseg' and self._settings:
            services = self._settings.section('services')
            options['segmentation_config'] = (services['segmentationPython'], services['segmentationWeights'])

        stage_label = message('ctAi.preparing')
        def report(stage):
            nonlocal stage_label
            if isinstance(stage, managed_ai.DownloadProgress):
                size = f'{stage.received / 2**20:.1f}'
                percent = -1
                if stage.total > 0 and stage.received <= stage.total:
                    percent = 100 * stage.received // stage.total
                    detail = message('ai.fileProgress', size=size, total=f'{stage.total / 2**20:.1f}', percent=percent)
                else:
                    detail = message('ai.bytesReceived', size=size)
                self._progress.emit((cancel, 'installing', stage_label + ' · ' + detail, percent))
                return
            fixed = {'Checking existing TotalSegmentator': 'ai.checkExisting', 'Using compatible Python': 'ai.usePython',
                     'Using existing CT fast model': 'ai.useWeights', 'Retrying via TUNA': 'ai.mirrorRetry',
                     'Unpacking model': 'ai.unpack', 'Downloading models/model.pt': 'ai.fetchModel',
                     'Downloading CT fast model 297': 'ai.fetchModel', 'Downloading configs/inference.json': 'ai.fetchConfig',
                     'Preparing verified installer': 'ctAi.preparing', 'Installing locked dependencies': 'ctAi.dependencies',
                     'Checking installed runtime': 'ctAi.check'}
            if stage in fixed:
                stage = message(fixed[stage])
            elif stage.startswith('Installing Python '):
                stage = message('ctAi.python', version=stage.removeprefix('Installing Python '))
            elif stage.startswith('Downloading '):
                stage = message('ctAi.download', file=stage.removeprefix('Downloading '))
            stage_label = stage
            self._progress.emit((cancel, 'installing', stage, -1))

        def work():
            try:
                paths = managed_ai.install(package, cancel, report, **options)
                if cancel.is_set():
                    raise InterruptedError()
                result = None
                if target is not None:
                    self._progress.emit((cancel, 'running', message('ctAi.running'), -1))
                    result = _analyze(tool, paths, *target[1:], cancel)
                return paths, result, ''
            except InterruptedError:
                return None, None, message('ctAi.cancelled')

        def done(future):
            if self._closed:
                return
            try:
                payload = future.result()
            except Exception as error:
                payload = None, None, error_message(error)
            self._finished.emit((cancel, *payload))

        submit_job(self.executor, work, done)

    @Slot(object)
    def _receive(self, payload):
        owner, paths, result, error = payload
        if self._closed or owner is not self._cancel or not self._tool:
            return
        disconnect_disposal(self._owner_connections)
        tool, target = self._tool, self._target
        source_series, self._source_series = self._source_series, None
        self._tool, self._target = '', None
        self._footer_label = None
        self._download_percent = -1
        self._set_preparing_package('')
        batch = self._batch
        cancelled = self._cancel.is_set()
        if cancelled:
            error = message('ctAi.cancelled')
        if not error:
            try:
                if tool == 'totalseg' and target is None:
                    self.segmentation.settings.setValue('services', 'segmentationPython', str(paths.python))
                    self.segmentation.settings.setValue('services', 'segmentationWeights', str(paths.models))
                    self.segmentation.checkEnvironment()
                elif target is not None:
                    self._publish(tool, result, target, source_series)
            except (ValueError, RuntimeError, OSError) as exc:
                error = error_message(exc)
        text = error or message('ctAi.finished' if target else 'ctAi.installed')
        if not error and not target and tool == 'totalseg':
            from voxplane.infrastructure.existing_totalseg import ExistingRuntime
            if isinstance(paths, ExistingRuntime):
                text = message('ai.reused')
        if batch:
            state = 'cancelled' if cancelled else 'failed' if error else 'completed'
            batch.states[tool] = dict(state=state, message=text)
        self._set_message(text)
        if batch:
            self._next_task()

    def _valid_source(self, target, series):
        ref, volume, phase, _ = target
        tab = ref()
        if tab is None or not isValid(tab) or self.catalog.get_series(volume.series_uid) is not series:
            return False
        voi = getattr(tab, '_voi_controller', None)
        if voi is None or voi._closed:
            return False
        if voi._phase != phase or not voi._phase_ready:
            return True
        return same_source(voi.sources.get(volume.series_uid), volume)

    def _publish(self, tool, result, target, series):
        if not self._valid_source(target, series):
            raise ValueError(message('autoSeg.changed'))
        ref, volume, phase, _ = target
        tab = ref()
        key = group_key(volume, phase)
        groups = getattr(tab, '_ct_analysis', {})
        group = groups.get(key, {})
        if tool == 'radiomics':
            group.setdefault('radiomics', {})[result['maskId']] = result
        else:
            previous = selected_run(group, tool)
            records, evaluations = [], {}
            if tool == 'renalCysts':
                result, records, evaluations = result
            elif previous.get('checkpoint_sha256') == result.get('checkpoint_sha256'):
                reviews = {tuple(row['box_lps_mm']): row['review'] for row in previous.get('candidates', [])
                           if 'review' in row}
                for row in result['candidates']:
                    decision = reviews.get(tuple(row['box_lps_mm']))
                    if decision:
                        row['review'] = decision
            catalog = next(t for t in self.taskCatalog if t['id'] == tool)
            run_id = uuid4().hex
            result.update(runId=run_id, batchId=self._batch.id, series=volume.series_uid, phase=phase,
                          fingerprint=volume.fingerprint, model=result.get('model') or catalog['model'],
                          version=result.get('version') or result.get('bundle_version') or catalog['version'],
                          completed=datetime.now(timezone.utc).isoformat(timespec='seconds'))
            if len(task_runs(group, tool)) >= 4096:
                raise ValueError(message('seg.tooLarge'))
            if records:
                from voxplane.core.workspace_state import MAX_MASK_VOXELS, dumps
                voi = tab.voiController
                if sum(r['mask'].size for r in [*voi.records, *records] if 'mask' in r) > MAX_MASK_VOXELS:
                    raise ValueError(message('seg.tooLarge'))
                for record in records:
                    record['analysis_run_id'] = run_id
                dumps({'voi': [*voi.records, *records]})
            group.setdefault('runs', {}).setdefault(tool, []).append(result)
            group.setdefault('selectedRuns', {})[tool] = run_id
            if tool == 'nodules':
                group.pop('selectedCandidate', None)
        groups[key] = group
        tab._ct_analysis = groups
        if tool == 'renalCysts':
            voi = tab.voiController
            if records:
                voi.add_masks(records, evaluations, select_first=False)
            else:
                voi.reconcile_run_selection()
                voi.itemsChanged.emit()
                voi.changed.emit()
        self._updated(tab)

    def _updated(self, tab):
        tab._voi_controller._overlay_cache.clear()
        tab._voi_controller.overlaysChanged.emit()
        self._notify_analysis(True)

    @Slot(bool)
    def _notify_analysis(self, modified):
        self._revision += 1
        if modified:
            self.resultsChanged.emit()
        self.changed.emit()

    def _group(self, tab):
        self.observe_tab(tab)
        context = _context(tab)
        if context:
            voi, volume = context
            return getattr(tab, '_ct_analysis', {}).get(group_key(volume, voi._phase), {})
        return {}

    @Slot(QObject, str, result='QVariantMap')
    def resultFor(self, tab, tool):
        group = self._group(tab)
        if tool in ('nodules', 'renalCysts'):
            return selected_run(group, tool)
        if tool == 'radiomics' and group:
            voi, volume = _context(tab)
            result = group.get('radiomics', {}).get(voi.selectedId)
            if result:
                record = _mask_record(voi, volume)
                return dict(result, stale=not self._matches_mask(result, record))
        return {}

    def _matches_mask(self, result, record):
        if record is None:
            return False
        # Editors replace masks. Cache the digest by array identity without retaining the volume.
        mask = record['mask']
        source = result['source']
        if (list(record['mask_offset']) != source['mask_offset_kji']
                or list(mask.shape) != source['mask_shape_kji']):
            return False
        cache = getattr(self, '_digest_cache', None)
        if not cache or cache[0]() is not mask:
            from voxplane.core.ct_radiomics import mask_digest
            cache = weakref.ref(mask), mask_digest(mask)
            self._digest_cache = cache
        return cache[1] == source['mask_sha256']

    def _remember_review_target(self, tab, task, index):
        group = self._group(tab)
        run = selected_run(group, task)
        target = dict(task=task, runId=run.get("runId", "legacy"), lesionIndex=index,
                      maskId=tab.voiController.selectedId)
        if group.get("reviewTarget") != target or run.get("lesionIndex", 0) != index:
            group["reviewTarget"] = target
            run["lesionIndex"] = index
            self._updated(tab)

    @Slot(QObject, result=bool)
    def canReturnToLesion(self, tab):
        group = self._group(tab)
        target = group.get("reviewTarget")
        if not target:
            return False
        record = tab.voiController._record()
        if record is None or record["id"] != target["maskId"]:
            return False
        task = target["task"]
        run = next((r for r in task_runs(group, task) if r.get("runId", "legacy") == target["runId"]), {})
        rows, index = review_rows(run, task), target["lesionIndex"]
        if not 0 <= index < len(rows):
            return False
        if task == "renalCysts":
            return record["id"] == rows[index]["id"]
        return record.get("nodule_candidate") == dict(fingerprint=run.get("fingerprint"),
            checkpoint=run.get("checkpoint_sha256", ""), box=rows[index]["box_lps_mm"])

    @Slot(QObject)
    def returnToLesion(self, tab):
        if not self.canReturnToLesion(tab):
            return
        target = self._group(tab)["reviewTarget"]
        self.selectRun(tab, target["task"], target["runId"])
        self.locateLesion(tab, target["task"], target["lesionIndex"])
        self.lesionReviewRequested.emit(tab, target["task"])

    @Slot(QObject, result="QVariantList")
    def lesionMaskExtent(self, tab):
        context = _context(tab)
        if not context or not self.canReturnToLesion(tab):
            return []
        voi, volume = context
        record = _mask_record(voi, volume)
        if record is None:
            return []
        from voxplane.core.ct_radiomics import foreground_counts
        mask = record["mask"]
        draft = voi._draft
        if draft and draft.get("mode") == "brush" and draft.get("id") == record["id"]:
            mask = draft["mask"]
        cache = getattr(self, "_extent_cache", None)
        if cache is None or cache[0]() is not mask:
            cache = self._extent_cache = weakref.ref(mask), foreground_counts(mask)
        return cache[1]

    @Slot(QObject, int)
    def locate(self, tab, index):
        group = self._group(tab)
        rows = selected_run(group, 'nodules').get('candidates', [])
        if 0 <= index < len(rows):
            if not tab.voiController.enabled:
                tab.voiController.setEnabled(True)
            selected_run(group, 'nodules')['lesionIndex'] = index
            group['selectedCandidate'] = index
            tab.locate_mpr_point(tuple(rows[index]['center_lps_mm']))
            self._updated(tab)

    @Slot(QObject, int, result=bool)
    def editCandidate(self, tab, index):
        context = _context(tab, starting=True)
        detection = selected_run(self._group(tab), 'nodules')
        candidates = detection.get('candidates', [])
        if not context or not 0 <= index < len(candidates):
            return False
        voi, volume = context
        source = dict(fingerprint=volume.fingerprint, checkpoint=detection.get('checkpoint_sha256', ''),
                      box=candidates[index]['box_lps_mm'])
        if not self.selectLesionMask(tab, 'nodules', index):
            name = localize(message('ctAi.lesionNumber', number=index + 1))
            if not voi.create_empty_segment(name, nodule_candidate=source):
                return False
            self._remember_review_target(tab, "nodules", index)
        else:
            voi.setEditMode('paint')
        self.locate(tab, index)
        return True

    @Slot(QObject)
    def hideBox(self, tab):
        group = self._group(tab)
        if group.pop('selectedCandidate', None) is not None:
            self._updated(tab)

    @Slot(QObject, int, str)
    def review(self, tab, index, decision):
        self.reviewLesion(tab, 'nodules', index, decision)

    def _lesion(self, tab, task, index):
        result = selected_run(self._group(tab), task)
        rows = review_rows(result, task)
        return rows[index] if 0 <= index < len(rows) else None

    @Slot(QObject, str, int, str)
    def reviewLesion(self, tab, task, index, decision):
        row = self._lesion(tab, task, index)
        if row is not None and decision in DECISIONS:
            row['review'] = decision
            self._updated(tab)

    @Slot(QObject, str, int)
    def locateLesion(self, tab, task, index):
        row = self._lesion(tab, task, index)
        if row is None:
            return
        if task == 'nodules':
            self.locate(tab, index)
        else:
            run = selected_run(self._group(tab), task)
            if run.get("lesionIndex", 0) != index:
                run["lesionIndex"] = index
                self._updated(tab)
            self.hideBox(tab)
            self.setLesionVisible(tab, task, index, True)
            tab.locate_mpr_point(tuple(row['center_lps_mm']))

    @Slot(QObject, str, int, bool)
    def setLesionVisible(self, tab, task, index, visible):
        row = self._lesion(tab, task, index)
        if task != 'renalCysts' or not row:
            return
        voi = tab.voiController
        mask = next((r for r in voi.current_records if r['id'] == row['id']), None)
        if mask is not None:
            if visible and not voi.enabled:
                voi.setEnabled(True)
            if mask['visible'] != visible:
                voi.toggleVisible(mask['id'])

    @Slot(QObject, str, int, result=bool)
    def selectLesionMask(self, tab, task, index):
        row = self._lesion(tab, task, index)
        context = _context(tab, starting=True)
        if not row or not context:
            return False
        voi, volume = context
        if task == 'nodules':
            detection = selected_run(self._group(tab), task)
            source = dict(fingerprint=volume.fingerprint, checkpoint=detection.get('checkpoint_sha256', ''),
                          box=row['box_lps_mm'])
            mask = next((r for r in voi.current_records if r['series'] == volume.series_uid
                         and r.get('nodule_candidate') == source), None)
        else:
            mask = next((r for r in voi.current_records if r['id'] == row['id']
                         and r['series'] == volume.series_uid), None)
        if mask is None:
            return False
        voi.select(mask['id'])
        if not mask['visible']:
            voi.toggleVisible(mask['id'])
        if not voi.enabled:
            voi.setEnabled(True)
        self._remember_review_target(tab, task, index)
        return True

    @Slot(QObject, str, int, result=bool)
    def editLesion(self, tab, task, index):
        if task == 'nodules':
            return self.editCandidate(tab, index)
        if not self.selectLesionMask(tab, task, index):
            return False
        tab.voiController.setEditMode('paint')
        self.locateLesion(tab, task, index)
        return True

    @Slot(QObject, result=str)
    def csvError(self, tab):
        if not self._csv_failure:
            return ""
        owner, key, mask_id, detail = self._csv_failure
        context = _context(tab)
        if owner() is tab and context:
            voi, volume = context
            if key == group_key(volume, voi._phase) and mask_id == voi.selectedId:
                return localize(detail)
        return ""

    def _radiomics_for_export(self, tab):
        # QML refreshes can reuse a digest while the mask object is stable.
        # At each save boundary, also detect edits made to that same array.
        self._digest_cache = None
        return self.resultFor(tab, 'radiomics')

    @Slot(QObject)
    def exportResults(self, tab):
        context = _context(tab)
        if self._closed or not context:
            return
        voi, volume = context
        key, mask_id = group_key(volume, voi._phase), voi.selectedId
        scope = weakref.ref(tab), key, mask_id
        result = deepcopy(self._radiomics_for_export(tab))
        if not result or result['stale'] or not _context(tab, starting=True):
            self._csv_failure = (*scope, message("inventory.changed"))
            self.changed.emit()
            return
        unchanged = self.catalog.source_check([volume.series_uid])
        path, _ = QFileDialog.getSaveFileName(None, message('ctAi.export'), 'radiomics.csv', 'CSV (*.csv)')
        if not path or not isValid(self) or self._closed or not isValid(tab):
            return
        current = _context(tab, starting=True)
        if (not unchanged() or not current or current[0] is not voi or current[1] is not volume
                or group_key(volume, voi._phase) != key or voi.selectedId != mask_id
                or self._radiomics_for_export(tab) != result):
            self._csv_failure = (*scope, message("inventory.changed"))
        else:
            from voxplane.core.ct_radiomics import export_csv
            try:
                self.catalog.check_output_path(path)
                export_csv(Path(path), result)
            except (OSError, ValueError) as exc:
                self._csv_failure = (*scope,
                                     message("analysis.csvFailed", reason=error_message(exc)))
            else:
                self._csv_failure = None
        self.changed.emit()

    @Slot()
    def cancel(self):
        if self._batch:
            self._batch.cancelled = True
        if self._tool or self._batch:
            self._cancel.set()
            self._set_message(message('autoSeg.cancelling'))

    def shutdown(self):
        self._closed = True
        disconnect_disposal(self._owner_connections)
        self._cancel.set()
        self.executor.shutdown(wait=True)
