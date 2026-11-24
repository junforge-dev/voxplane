"""Run optional CT tools off the GUI thread and retain results on the source tab."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import weakref

from PySide6.QtCore import QObject, Property, Signal, Slot

from voxplane.core.ct_analysis_state import group_key
from voxplane.core.nrrd_exchange import write_nrrd
from voxplane.i18n import error_message, localize, message
from voxplane.i18n.qt import translated_property
from voxplane.i18n.widgets import QFileDialog
from voxplane.infrastructure.local_inference_process import run_process


def _context(tab, *, starting=False):
    voi = getattr(tab, '_voi_controller', None)
    view = getattr(tab, 'activeViewport', None)
    volume = getattr(view, '_voi_volume', None)
    if (voi is None or volume is None or voi._closed or not voi._phase_ready
            or getattr(view, '_voi_phase', voi.phaseIndex) != voi.phaseIndex
            or (starting and (voi._draft or getattr(view, 'render_pending', False)))
            or str(tab.tab_config.tab_type) not in ('mpr', '4d')):
        return None
    return voi, volume


def _mask_record(voi, volume):
    record = voi._record()
    if not record or record['kind'] != 'segmentation' or record['series'] != volume.series_uid:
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

    with TemporaryDirectory(prefix='voxplane-ct-analysis-') as temporary:
        folder = Path(temporary)
        bridges = Path(__file__).resolve().parents[2] / 'infrastructure'
        if tool == 'nodules':
            pixels = nodule_detection.prepare_detection_pixels(volume, 'CT')
            write_nrrd(folder / 'source.nrrd', pixels,
                       volume.geometry.voxel_to_patient, cancelled=cancel.is_set)
            request = {'bundle': str(paths.models), 'device': 'auto'}
            (folder / 'request.json').write_text(json.dumps(request), encoding='utf-8')
            command = [str(paths.python), str(bridges / 'nodule_detection_bridge.py'), 'run', str(folder)]
        else:
            provenance = ct_radiomics.prepare_inputs(folder, volume, record, modality='CT',
                                                     phase=phase, cancelled=cancel.is_set)
            command = [str(paths.python), str(bridges / 'radiomics_bridge.py'), str(folder)]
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


class CtAnalysisController(QObject):
    changed = Signal()
    resultsChanged = Signal()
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
        self._message_scope = None
        self._source_series = None
        self._cancel = Event()
        self._target = None
        self._revision = 0
        self._finished.connect(self._receive)
        self._progress.connect(self._set_message)

    @Property(str, notify=changed)
    def activeTool(self):
        return self._tool

    @translated_property(str, notify=_statusTranslated, notify_name="_statusTranslated", source_notify="changed")
    def statusMessage(self):
        return self._message

    @Property(str, notify=changed)
    def messageTool(self):
        return self._message_tool

    @Property(int, notify=changed)
    def revision(self):
        return self._revision

    @Slot(object)
    def _set_message(self, value):
        self._message = value
        self.changed.emit()

    @Slot(str, result=str)
    def installationState(self, tool):
        from voxplane.infrastructure import managed_ai
        return managed_ai.status(tool, root=self.root)

    @Slot(QObject, str, result=bool)
    def ownsMessage(self, tab, tool):
        if self._message_tool != tool:
            return False
        if self._message_scope is None:
            return True
        owner, phase = self._message_scope
        voi = getattr(tab, '_voi_controller', None)
        return owner() is tab and voi is not None and voi._phase == phase

    @Slot(str, result='QVariantMap')
    def requirements(self, tool):
        from voxplane.infrastructure import managed_ai
        return managed_ai.requirements(tool)

    @Slot(QObject, result=bool)
    def hasVolumetricMask(self, tab):
        context = _context(tab)
        record = _mask_record(*context) if context else None
        # Stored masks are cropped to their occupied bounds. The worker also
        # validates foreground extent and geometry against the original CT.
        return record is not None and min(record['mask'].shape) >= 2

    @Slot(QObject, result=str)
    def sourceTitle(self, tab):
        context = _context(tab)
        if not context:
            return ''
        voi, volume = context
        series = self.catalog.get_series(volume.series_uid)
        title = (series.series_description if series else '') or 'CT'
        if voi._phase is not None:
            title += ' · ' + message('autoSeg.phase', phase=voi._phase + 1)
        return localize(title)

    @Slot(str)
    def install(self, tool):
        if tool in ('nodules', 'radiomics', 'totalseg'):
            self._start(tool, None)

    @Slot(str, QObject)
    def analyze(self, tool, tab):
        if self._tool or tool not in ('nodules', 'radiomics'):
            return
        self._message_tool = tool
        self._message_scope = ((weakref.ref(tab), getattr(getattr(tab, '_voi_controller', None), '_phase', None))
                               if tab is not None else None)
        context = _context(tab, starting=True)
        if context is None:
            self._set_message(message('autoSeg.noTarget'))
            return
        voi, volume = context
        series = self.catalog.get_series(volume.series_uid)
        if series is None or series.modality != 'CT' or volume.pixel_value_meta.unit.upper() != 'HU':
            self._set_message(message('autoSeg.unsupported'))
            return
        record = _mask_record(voi, volume) if tool == 'radiomics' else None
        if tool == 'radiomics' and record is None:
            self._set_message(message('ctAi.selectMask'))
            return
        self._source_series = series
        self._start(tool, (weakref.ref(tab), volume, voi._phase, record))

    def _start(self, tool, target):
        if self._closed or self._tool or (tool == 'totalseg' and self.segmentation.busy):
            return
        from voxplane.infrastructure import managed_ai
        self._message_tool = tool
        if target is None:
            self._message_scope = None
        self._tool, self._target = tool, target
        self._cancel = cancel = Event()
        self._set_message(message('ctAi.preparing'))
        def report(stage):
            fixed = {'Preparing verified installer': 'ctAi.preparing', 'Installing locked dependencies': 'ctAi.dependencies',
                     'Checking installed runtime': 'ctAi.check'}
            if stage in fixed:
                stage = message(fixed[stage])
            elif stage.startswith('Installing Python '):
                stage = message('ctAi.python', version=stage.removeprefix('Installing Python '))
            elif stage.startswith('Downloading '):
                stage = message('ctAi.download', file=stage.removeprefix('Downloading '))
            self._progress.emit(stage)

        def work():
            try:
                paths = managed_ai.install(tool, cancel, report, root=self.root)
                if cancel.is_set():
                    raise InterruptedError()
                result = None
                if target is not None:
                    self._progress.emit(message('ctAi.running'))
                    result = _analyze(tool, paths, *target[1:], cancel)
                return paths, result, ''
            except InterruptedError:
                return None, None, message('ctAi.cancelled')
            except Exception as exc:
                return None, None, error_message(exc)
        future = self.executor.submit(work)
        future.add_done_callback(lambda f: self._finished.emit(f.result()) if not self._closed else None)

    @Slot(object)
    def _receive(self, payload):
        if self._closed:
            return
        paths, result, error = payload
        tool, target = self._tool, self._target
        source_series, self._source_series = self._source_series, None
        self._tool, self._target = '', None
        if self._cancel.is_set():
            error = message('ctAi.cancelled')
        if error:
            self._set_message(error)
            return
        if tool == 'totalseg':
            self.segmentation.settings.setValue('services', 'segmentationPython', str(paths.python))
            self.segmentation.settings.setValue('services', 'segmentationWeights', str(paths.models))
            self.segmentation.checkEnvironment()
        if target is not None:
            tab, volume, phase, _ = target
            tab = tab()
            voi = getattr(tab, '_voi_controller', None)
            from shiboken6 import isValid
            if (tab is None or not isValid(tab) or voi is None or voi._closed
                    or self.catalog.get_series(volume.series_uid) is not source_series):
                self._set_message(message('autoSeg.changed'))
                return
            current = voi.sources.get(volume.series_uid) if voi._phase == phase and voi._phase_ready else None
            if current is not None and (current.fingerprint != volume.fingerprint
                    or current.geometry != volume.geometry
                    or (not volume.fingerprint and current.modality_pixels is not volume.modality_pixels)):
                self._set_message(message('autoSeg.changed'))
                return
            key = group_key(volume, phase)
            if not hasattr(tab, '_ct_analysis'):
                tab._ct_analysis = {}
            group = tab._ct_analysis.setdefault(key, {})
            if tool == 'radiomics':
                group.setdefault('radiomics', {})[result['maskId']] = result
            else:
                previous = group.get('nodules', {})
                if previous.get('checkpoint_sha256') == result.get('checkpoint_sha256'):
                    reviews = {tuple(row['box_lps_mm']): row['review'] for row in previous.get('candidates', [])
                               if 'review' in row}
                    for row in result['candidates']:
                        decision = reviews.get(tuple(row['box_lps_mm']))
                        if decision:
                            row['review'] = decision
                group['nodules'] = result
                group.pop('selectedCandidate', None)
            self._updated(tab)
        self._set_message(message('ctAi.finished' if target else 'ctAi.installed'))

    def _updated(self, tab):
        tab._voi_controller._overlay_cache.clear()
        tab._voi_controller.overlaysChanged.emit()
        self._revision += 1
        self.resultsChanged.emit()
        self.changed.emit()

    def _group(self, tab):
        context = _context(tab)
        if context:
            voi, volume = context
            return getattr(tab, '_ct_analysis', {}).get(group_key(volume, voi._phase), {})
        return {}

    @Slot(QObject, str, result='QVariantMap')
    def resultFor(self, tab, tool):
        group = self._group(tab)
        if tool == 'nodules':
            return group.get('nodules', {})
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

    @Slot(QObject, int)
    def locate(self, tab, index):
        group = self._group(tab)
        rows = group.get('nodules', {}).get('candidates', [])
        if 0 <= index < len(rows):
            group['selectedCandidate'] = index
            tab._handle_crosshair_center_change_requested(tuple(rows[index]['center_lps_mm']))
            self._updated(tab)

    @Slot(QObject, int, result=bool)
    def editCandidate(self, tab, index):
        context = _context(tab, starting=True)
        detection = self._group(tab).get('nodules', {})
        candidates = detection.get('candidates', [])
        if not context or not 0 <= index < len(candidates):
            return False
        voi, volume = context
        source = dict(fingerprint=volume.fingerprint, checkpoint=detection.get('checkpoint_sha256', ''),
                      box=candidates[index]['box_lps_mm'])
        mask = next((r for r in voi.current_records if r['series'] == volume.series_uid
                     and r.get('nodule_candidate') == source), None)
        if mask is None:
            name = localize(message('ctAi.lesionNumber', number=index + 1))
            if not voi.create_empty_segment(name, nodule_candidate=source):
                return False
        else:
            voi.select(mask['id'])
            if not mask['visible']:
                voi.toggleVisible(mask['id'])
            if not voi.enabled:
                voi.setEnabled(True)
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
        rows = self._group(tab).get('nodules', {}).get('candidates', [])
        if 0 <= index < len(rows) and decision in ('pending', 'accepted', 'dismissed'):
            rows[index]['review'] = decision
            self._updated(tab)

    @Slot(QObject)
    def exportResults(self, tab):
        result = self.resultFor(tab, 'radiomics')
        if not result or result['stale']:
            return
        path, _ = QFileDialog.getSaveFileName(None, message('ctAi.export'), 'radiomics.csv', 'CSV (*.csv)')
        if path:
            from voxplane.core.ct_radiomics import export_csv
            try:
                export_csv(Path(path), result)
            except (OSError, ValueError) as exc:
                self._set_message(str(exc))

    @Slot()
    def cancel(self):
        if self._tool:
            self._cancel.set()
            self._set_message(message('autoSeg.cancelling'))

    def shutdown(self):
        self._closed = True
        self._cancel.set()
        self.executor.shutdown(wait=True)
