"""Cross-phase ownership and cancellation for CT tool jobs."""
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest

from test_dicom_tags import qt_app, wait_until
from test_four_d_tools import temporal
from voxplane.ui.controller import ct_analysis_controller as module
from voxplane.infrastructure import managed_ai


@pytest.fixture
def running_job(temporal, monkeypatch, tmp_path):
    tab, _, (_, workspace) = temporal
    prefs = tab.toolController.settingsController
    prefs.setValue("services", "aiEnabled", True)
    controller = module.CtAnalysisController(workspace._series_catalog, SimpleNamespace(settings=prefs, busy=False), root=tmp_path)
    started, finish = Event(), Event()
    monkeypatch.setattr(managed_ai, 'install', lambda *args, **kwargs: SimpleNamespace())
    def analyze(tool, paths, volume, phase, record, cancel):
        started.set()
        assert finish.wait(10)
        return dict(candidates=[], phase=phase, series=volume.series_uid, fingerprint=volume.fingerprint)
    monkeypatch.setattr(module, '_analyze', analyze)
    try:
        controller.analyze('nodules', tab)
        wait_until(started.is_set)
        yield controller, tab, finish
    finally:
        finish.set()
        controller.shutdown()


def test_phase_switch_during_analysis(running_job):
    controller, tab, finish = running_job
    tab.setPhaseIndex(1)
    finish.set()
    wait_until(lambda: not controller.activeTool)
    assert controller.resultFor(tab, 'nodules') == {}
    tab.setPhaseIndex(0)
    result = controller.resultFor(tab, 'nodules')
    assert result['phase'] == 0 and result['candidates'] == []


@pytest.mark.parametrize('invalidate', ['cancel', 'closed', 'replaced_source'])
def test_invalidated_target_does_not_publish(running_job, invalidate):
    controller, tab, finish = running_job
    voi = tab.voiController
    try:
        if invalidate == 'cancel':
            controller.cancel()
        elif invalidate == 'closed':
            voi._closed = True
        else:
            volume = tab.activeViewport._voi_volume
            voi.set_source(replace(volume, fingerprint='new CT'))
        finish.set()
        wait_until(lambda: not controller.activeTool)
        assert not getattr(tab, '_ct_analysis', None)
    finally:
        voi._closed = False
