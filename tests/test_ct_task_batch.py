"""Serial CT tasks stay attached to the submitted image, including on retry."""
from threading import Event
from types import SimpleNamespace

import pytest

from test_dicom_tags import qt_app, wait_until
from test_four_d_tools import temporal
from voxplane.infrastructure import managed_ai
from voxplane.ui.controller import ct_analysis_controller as module


def test_tasks_share_source_keep_history_and_retry(temporal, tmp_path, monkeypatch):
    tab, _, (_, ws) = temporal
    catalog = ws._series_catalog
    prefs = tab.toolController.settingsController
    segmentation = SimpleNamespace(settings=prefs, busy=False)
    ctrl = module.CtAnalysisController(catalog, segmentation, root=tmp_path)
    calls = []
    fail_renal_once = True
    monkeypatch.setattr(managed_ai, "install", lambda *a, **kw: SimpleNamespace())
    def work(task, paths, volume, phase, record, cancel):
        nonlocal fail_renal_once
        calls.append((task, volume, phase))
        if task == "renalCysts":
            if fail_renal_once:
                fail_renal_once = False
                raise RuntimeError("model unavailable")
            return dict(model="total-fast-297", version="test", lesions=[]), [], {}
        return dict(model="lung_nodule_ct_detection", candidates=[], checkpoint_sha256="model")
    monkeypatch.setattr(module, "_analyze", work)
    try:
        ctrl.runTasks(tab, ["nodules", "renalCysts"])
        assert not calls and not ctrl.activeTool
        prefs.setValue("services", "aiEnabled", True)
        ctrl.runTasks(tab, ["nodules", "renalCysts", "nodules"])
        wait_until(lambda: not ctrl.activeTool)
        assert [c[0] for c in calls] == ["nodules", "renalCysts"]
        assert calls[0][1] is calls[1][1] and calls[0][2] == calls[1][2]
        assert ctrl.taskStates(tab)["renalCysts"]["state"] == "failed"
        run = ctrl.runsFor(tab, "nodules")[0]["id"]
        ctrl.runTasks(tab, ["renalCysts"])
        wait_until(lambda: not ctrl.activeTool)
        assert ctrl.taskStates(tab)["renalCysts"]["state"] == "completed"
        assert ctrl.resultFor(tab, "renalCysts")["lesions"] == []
        ctrl.runTasks(tab, ["nodules"])
        wait_until(lambda: not ctrl.activeTool)
        assert len(ctrl.runsFor(tab, "nodules")) == 2
        ctrl.selectRun(tab, "nodules", run)
        assert ctrl.resultFor(tab, "nodules")["runId"] == run
    finally:
        ctrl.shutdown()


def test_optout_cancels_remaining_tasks(temporal, monkeypatch):
    tab, _, (_, ws) = temporal
    prefs = tab.toolController.settingsController
    prefs.setValue("services", "aiEnabled", True)
    ctrl = module.CtAnalysisController(ws._series_catalog, SimpleNamespace(settings=prefs, busy=False))
    entered, release = Event(), Event()
    calls = []
    def install(tool, cancel, progress, **kwargs):
        calls.append(tool)
        entered.set()
        release.wait(5)
        return SimpleNamespace()
    monkeypatch.setattr(managed_ai, "install", install)
    try:
        ctrl.runTasks(tab, ["nodules", "renalCysts"])
        wait_until(entered.is_set)
        prefs.setValue("services", "aiEnabled", False)
        release.set()
        wait_until(lambda: not ctrl.activeTool)
        assert calls == ["nodules"]
        assert {s["state"] for s in ctrl.taskStates(tab).values()} == {"cancelled"}
        assert not ctrl.resultFor(tab, "nodules")
    finally:
        release.set()
        ctrl.shutdown()


def test_legacy_run_review_and_history_validation():
    from copy import deepcopy
    import numpy as np
    from voxplane.core.ct_analysis_state import selected_run, validate_state
    legacy = dict(protocol=1, model="lung_nodule_ct_detection", coordinate_system="LPS", units="mm",
                  candidates=[], affine=np.eye(4).tolist(), shape=[10, 20, 30],
                  series="test", phase=None, fingerprint="source", completed="legacy time")
    group = dict(nodules=legacy)
    validate_state({"test/None/source": group})
    current = dict(legacy, runId="new", version="1", batchId="batch", completed="current time")
    renal = dict(series="test", phase=None, fingerprint="source", completed="current time",
                 runId="renal", version="1", model="total", batchId="batch", lesions=[])
    group.update(runs={"nodules": [current], "renalCysts": [renal]}, selectedRuns={"nodules": "legacy"})
    validate_state({"test/None/source": group})
    assert selected_run(group, "nodules") is legacy
    assert selected_run(group, "renalCysts") is renal
    for key, value in (("fingerprint", "other"), ("lesions", [{"id": "unknown"}]), ("runId", "")):
        broken = deepcopy(group)
        broken["runs"]["renalCysts"][0][key] = value
        with pytest.raises(ValueError):
            validate_state({"test/None/source": broken})

    broken = deepcopy(group)
    broken["runs"]["renalCysts"][0]["lesionIndex"] = 4
    with pytest.raises(ValueError, match="review position"):
        validate_state({"test/None/source": broken})
    broken = deepcopy(group)
    broken["reviewTarget"] = dict(task="renalCysts", runId="deleted", lesionIndex=2, maskId="oldmask")
    with pytest.raises(ValueError, match="review target"):
        validate_state({"test/None/source": broken})


def test_radiomics_completion_belongs_to_selected_mask(temporal, monkeypatch):
    from test_four_d_tools import draw
    tab, _, (_, ws) = temporal
    prefs = tab.toolController.settingsController
    ctrl = module.CtAnalysisController(ws._series_catalog, SimpleNamespace(settings=prefs, busy=False))
    monkeypatch.setattr(managed_ai, "install", lambda *a, **kw: SimpleNamespace())
    monkeypatch.setattr(module, "_analyze", lambda tool, paths, volume, phase, record, cancel: {"maskId": record["id"]})
    try:
        first = draw(tab, "segmentation")
        ctrl.analyze("radiomics", tab)
        wait_until(lambda: not ctrl.activeTool)
        assert ctrl.ownsMessage(tab, "radiomics")
        tab.voiController.newSegment()
        assert tab.voiController.selectedId != first and not ctrl.ownsMessage(tab, "radiomics")
        tab.voiController.select(first)
        assert ctrl.ownsMessage(tab, "radiomics")
    finally:
        ctrl.shutdown()


def test_threshold_box_requires_volumetric_foreground_before_install(temporal, monkeypatch):
    from dataclasses import replace
    from test_four_d_tools import draw
    from voxplane.core import ct_radiomics
    import numpy as np

    tab, _, (_, ws) = temporal
    voi = tab.voiController
    controller = module.CtAnalysisController(ws._series_catalog, None)
    calls = []
    monkeypatch.setattr(controller, "_start", lambda *args: calls.append(args))
    try:
        key = draw(tab, "segmentation")
        evaluation = voi.evaluations[key]
        checks = []
        validate = ct_radiomics.validate_foreground
        def track(crop, mask):
            checks.append(True)
            return validate(crop, mask)
        monkeypatch.setattr(ct_radiomics, "validate_foreground", track)
        for layers in (0, 1, 2):
            mask = np.zeros((2, 2, 2), dtype=bool)
            mask[:layers] = True
            voi.evaluations[key] = replace(evaluation, mask=mask, offset=np.zeros(3, dtype=int))
            assert controller.hasVolumetricMask(tab) == (layers == 2)
            controller.analyze("radiomics", tab)
            assert len(calls) == (1 if layers == 2 else 0)
            assert len(checks) == layers + 1
    finally:
        controller.shutdown()


def test_unverified_totalseg_path_cannot_override_unsupported(temporal, monkeypatch):
    tab, _, (_, ws) = temporal
    prefs = tab.toolController.settingsController
    prefs.setValue("services", "aiEnabled", True)
    ctrl = module.CtAnalysisController(ws._series_catalog, SimpleNamespace(settings=prefs, pythonPath="unverified"))
    monkeypatch.setattr(managed_ai, "status", lambda *a, **kw: "unsupported")
    try:
        assert ctrl.installationState("totalseg") == "unsupported"
    finally:
        ctrl.shutdown()


def test_overlapping_renal_runs_show_only_selected_run_and_restore(temporal, monkeypatch):
    import numpy as np
    from voxplane.core.segmentation_masks import mask_record
    from voxplane.ui.workspace_snapshot import tab_snapshot, apply_tab_snapshot

    tab, _, (_, ws) = temporal
    voi = tab.voiController
    prefs = tab.toolController.settingsController
    prefs.setValue("services", "aiEnabled", True)
    ctrl = module.CtAnalysisController(ws._series_catalog, SimpleNamespace(settings=prefs, busy=False))
    monkeypatch.setattr(managed_ai, "install", lambda *a, **kw: SimpleNamespace())

    def identical(task, paths, volume, phase, record, cancel):
        mask, evaluation = mask_record(volume, np.ones((2, 2, 2), bool), (0, 0, 0),
                                       name="cyst", phase=phase)
        row = dict(id=mask['id'], number=1, side="right", review="pending",
                   center_lps_mm=list(mask['region'].center))
        return dict(lesions=[row]), [mask], {mask['id']: evaluation}

    monkeypatch.setattr(module, "_analyze", identical)
    try:
        def visible():
            return [r['id'] for r in voi.masks(tab.activeViewport)]

        def run():
            ctrl.runTasks(tab, ["renalCysts"])
            wait_until(lambda: not ctrl.activeTool)
            report = ctrl.resultFor(tab, "renalCysts")
            return report['runId'], report['lesions'][0]['id']

        old_run, old = run()
        new_run, new = run()
        assert visible() == [new]
        ctrl.setLesionVisible(tab, "renalCysts", 0, False)
        assert not visible()
        ctrl.selectRun(tab, "renalCysts", old_run)
        assert visible() == [old]
        voi.setEnabled(False)
        ctrl.locateLesion(tab, "renalCysts", 0)
        assert visible() == [old]
        saved = tab_snapshot(tab)
        ctrl.selectRun(tab, "renalCysts", new_run)
        assert not visible()
        voi.setEnabled(False)
        ctrl.setLesionVisible(tab, "renalCysts", 0, True)
        assert visible() == [new]
        previous_revision = ctrl.revision
        voi.select(old)
        assert ctrl.revision > previous_revision
        assert visible() == [old] and ctrl.resultFor(tab, "renalCysts")['runId'] == old_run
        ctrl.selectRun(tab, "renalCysts", new_run)
        assert voi.selectedId != old
        observed = []
        voi.itemsChanged.connect(lambda: observed.append([r["id"] for r in voi.items if r["visible"]]))
        previous_revision = ctrl.revision
        apply_tab_snapshot(tab, saved)
        wait_until(lambda: visible() == [old])
        assert all(ids == [old] for ids in observed if ids)
        assert ctrl.revision > previous_revision
        ctrl.selectRun(tab, "renalCysts", new_run)
        assert not visible()
        assert not any(r["visible"] for r in voi.items)
        voi.toggleVisible(old)
        assert visible() == [old]
    finally:
        ctrl.shutdown()
