"""Analysis and exchange follow the captured tab's native phase through layout and lifecycle changes."""
from pathlib import Path
import os
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QObject, QPointF
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_dicom_results import source
from test_four_d_tools import temporal
from test_pacs_qml import scene
from test_segmentation_exchange import exchange, import_masks, open_mpr
from test_segmentation_import import external_seg, full_mask
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find
from voxplane.core.nrrd_exchange import read_nrrd
from voxplane.infrastructure import managed_ai
from voxplane.ui.controller import ct_analysis_controller as analysis_module


def test_reference_quadrant_can_import_export_and_prepare_without_refocusing(exchange, external_seg, tmp_path):
    app, tab, io = exchange
    original = tab.activeViewport._voi_volume
    layout = tab.mprLayout
    layout.setLayout('quad')
    layout.activate()
    reference = layout.volumeViewport
    assert tab.activeViewport is reference
    analysis = app.ctAnalysisController
    assert analysis.supportsAnalysis(tab) and analysis.canAnalyzeNow(tab)
    assert app.localSegmentationController.prepare(tab)

    path, expected, _ = external_seg
    import_masks(io, path)
    assert tab.activeViewport is reference
    np.testing.assert_array_equal(full_mask(tab.voiController.records[0], expected.shape[:3]), expected[..., 0])

    layout.toggleMaximized()
    assert io.export_nrrd_to(tmp_path), io.message
    wait_until(lambda: not io.busy)
    assert not io.isError, io.message
    pixels, affine, _ = read_nrrd(Path(io.resultPath) / 'source.nrrd')
    np.testing.assert_array_equal(pixels, original.modality_pixels)
    np.testing.assert_array_equal(affine, original.geometry.voxel_to_patient)
    assert tab.activeViewport is reference and tab.focusedViewportId == reference.viewportId


def test_reference_cannot_export_projected_or_unresolved_phase(temporal, tmp_path):
    from voxplane.ui.controller.dicom_results_controller import DicomResultsController

    tab, requests, (worker, workspace) = temporal
    exchange = DicomResultsController(workspace, workspace._series_catalog)
    tab.mprLayout.setLayout('quad')
    tab.mprLayout.activate()
    try:
        tab.toolController.setMprProjectionEnabled(True)
        assert not exchange.export_nrrd_to(tmp_path)
        tab.toolController.setMprProjectionEnabled(False)
        workspace.renderRequested.disconnect(worker.handleRenderRequest)
        tab.setPhaseIndex(1)
        assert not tab.voiController._phase_ready
        assert not exchange.export_nrrd_to(tmp_path)
        assert not list(tmp_path.glob('VoxPlane-*'))
    finally:
        exchange.shutdown()


def test_pending_slice_blocks_segmentation_submitted_from_prepared_dialog(exchange, monkeypatch):
    from test_local_segmentation_controller import probe_result

    app, tab, _ = exchange
    app.settingsController.setValue('services', 'aiEnabled', True)
    app.settingsController.setValue('services', 'segmentationOrgans', ['liver'])
    organ = app.localSegmentationController
    organ._checked_config = organ._configuration()
    organ._environment = probe_result()
    assert organ.prepare(tab)
    tab.activeViewport.render_pending = True
    monkeypatch.setattr(organ, '_start', lambda *args: pytest.fail('started while the source is pending'))
    organ.start()
    assert organ.state == 'error'


def test_reference_import_and_ai_entry_are_visible_and_keep_focus(scene, source, external_seg, tmp_path, monkeypatch):
    window, app, warnings = scene
    tab = open_mpr(app, source[0], tmp_path)
    native = os.environ.get('VOXPLANE_NATIVE_QA') == '1'
    reference = tab.mprLayout.volumeViewport
    if not native:
        # The offscreen Qt platform has no native VTK surface.
        monkeypatch.setattr(type(reference), 'ensureNativeView', lambda self: None)
    tab.mprLayout.setLayout('quad')
    if native:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        wait_until(lambda: reference._host and reference._host.frame_ready, timeout=10000)
        QTest.mouseClick(reference._host.vtk_widget, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
    else:
        tab.mprLayout.activate()
    assert tab.activeViewport is reference
    assert find(window, 'ctAiOpen').isVisible()
    monkeypatch.setattr('voxplane.ui.controller.dicom_results_controller.QFileDialog.getOpenFileName',
                        lambda *args: (str(external_seg[0]), ''))
    click(window, find(window, 'primaryTool-import'))
    click(window, find(window, 'importSegmentation'))
    wait_until(lambda: len(tab.voiController.records) == 2)
    assert tab.activeViewport is reference and find(window, 'manageImportedSegments').isVisible()
    click(window, find(window, 'manageImportedSegments'))
    assert tab.activeViewport is not reference and tab.activeToolController.activePanel == 'segmentation'
    assert find(window, "automaticSegmentationOptIn").isVisible()
    click(window, find(window, "automaticSegmentationOptIn"))
    assert app.settingsController.values["services"]["aiEnabled"]
    assert find(window, "automaticSegmentationButton").isVisible()
    assert not app.localSegmentationController.busy and not app.ctAnalysisController.activeTool
    assert not warnings, warnings


@pytest.mark.parametrize('action', ['close', 'replace'])
def test_owner_disposal_cancels_running_job_and_remaining_batch(exchange, tmp_path, monkeypatch, action):
    app, owner, _ = exchange
    workspace = app.workspaceController
    controller = app.ctAnalysisController
    app.settingsController.setValue('services', 'aiEnabled', True)
    entered, release, seen = Event(), Event(), []

    def analyze(tool, paths, volume, phase, record, cancel):
        seen.append((tool, cancel))
        entered.set()
        assert release.wait(5)
        return dict(candidates=[])

    monkeypatch.setattr(managed_ai, 'install', lambda *args, **kwargs: SimpleNamespace())
    monkeypatch.setattr(analysis_module, '_analyze', analyze)
    try:
        controller.runTasks(owner, ['nodules', 'renalCysts'])
        wait_until(entered.is_set)
        uid = owner.activeViewport._voi_volume.series_uid
        workspace.createTab(uid, 'Another reading tab', '2d')
        assert workspace.activeTab is not owner and not seen[0][1].is_set()
        if action == 'close':
            workspace.closeTab(owner.tab_config.tab_id)
        else:
            assert app.workspaceDocumentController._start_new_workspace()
        assert seen[0][1].is_set()
        release.set()
        wait_until(lambda: not controller.activeTool)
        assert [tool for tool, _ in seen] == ['nodules']
        assert not getattr(owner, '_ct_analysis', None)
    finally:
        release.set()


@pytest.mark.parametrize("action", ["settings", "analyze"])
def test_install_progress_belongs_to_its_origin_and_refreshes_when_ready(sidebar_scene, monkeypatch, action):
    from test_ct_radiomics_qml import add_mask

    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage("en-US")
    workspace, analysis = app.workspaceController, app.ctAnalysisController
    workspace.createTab(records[0].series_instance_uid, "Local analysis", "mpr")
    tab = workspace.activeTab
    wait_until(lambda: analysis.canAnalyzeNow(tab))
    installing, installed, running, release = (Event() for _ in range(4))
    checks = []

    def status(tool, **kwargs):
        checks.append(tool)
        return "ready" if installed.is_set() else "available"

    def install(tool, cancel, report, **kwargs):
        installing.set()
        assert installed.wait(12)
        return SimpleNamespace()

    def analyze(*args):
        running.set()
        assert release.wait(12)
        return {}

    monkeypatch.setattr(managed_ai, "status", status)
    monkeypatch.setattr(managed_ai, "install", install)
    monkeypatch.setattr(analysis_module, "_analyze", analyze)
    click(window, find(window, "primaryTool-segmentation"))
    add_mask(tab, (0, 42, 39), "Target")
    click(window, find(window, "ctAiOpen_radiomics"))
    click(window, find(window, "ctAiConfirmMask"))
    panel = find(window, "ctRadiomicsPanel")
    run = find(window, "ctAiAnalyze")
    assert panel.property("installation") == "available" and run.isEnabled()
    try:
        if action == "settings":
            analysis.install("radiomics")
        else:
            click(window, run)
        wait_until(installing.is_set)
        assert analysis.preparingPackage == "radiomics"
        if action == "settings":
            assert not analysis.ownsMessage(tab, "radiomics")
            assert not run.isEnabled() and run.property("text") != "Cancel task"
            click(window, run)
            assert not analysis._cancel.is_set()
            installed.set()
            wait_until(lambda: not analysis.activeTool)
            assert not running.is_set() and run.isEnabled()
        else:
            assert run.isEnabled() and run.property("text") == "Cancel task"
            checks.clear()
            for percent in (20, 60, 80):
                analysis._progress_message((analysis._cancel, "installing", "Downloading", percent))
            assert not checks, checks
            installed.set()
            wait_until(lambda: running.is_set() and not analysis.preparingPackage)
            assert analysis.activeTool == "radiomics" and run.isEnabled()
        assert panel.property("installation") == "ready"
    finally:
        analysis.cancel()
        installed.set()
        release.set()
        wait_until(lambda: not analysis.activeTool)
    assert not warnings, warnings


def test_ct_source_text_and_tooltip_follow_identity_settings(sidebar_scene, monkeypatch):
    from voxplane.ui.reading_identity import source_code

    window, app, records, warnings = sidebar_scene
    monkeypatch.setattr(managed_ai, "status", lambda *args, **kwargs: "ready")
    app.settingsController.setValue("services", "aiEnabled", True)
    workspace, analysis = app.workspaceController, app.ctAnalysisController
    record = records[0]
    workspace.createTab(record.series_instance_uid, "Local analysis", "mpr")
    tab = workspace.activeTab
    wait_until(lambda: analysis.canAnalyzeNow(tab))
    click(window, find(window, "ctAiOpen"))
    title = find(window, "ctAiSource")
    assert record.series_description and record.series_description in title.property("text")
    code = source_code(record.series_instance_uid)
    for global_hide, local_hide in ((True, False), (False, True), (False, False)):
        app.settingsController.setValue("privacy", "hideIdentity", global_hide)
        tab.activeViewport.setViewportSetting("hide-sensitive-info", local_hide)
        text = title.property("text")
        assert (code in text) == (global_hide or local_hide)
        assert (record.series_description in text) != (global_hide or local_hide)
        assert title.findChild(QObject, "ctAiSourceTip").property("text") == text
        assert analysis.sourceTitle(tab) == text
    assert not warnings, warnings


@pytest.mark.parametrize("task", ["nodules", "radiomics"])
def test_analysis_cancel_stays_in_place_and_follows_the_visible_owner(sidebar_scene, monkeypatch, task):
    from test_ct_radiomics_qml import add_mask

    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    app.languageController.selectLanguage("en-US")
    app.settingsController.setValue("services", "aiEnabled", True)
    workspace, analysis = app.workspaceController, app.ctAnalysisController
    workspace.createTab(records[0].series_instance_uid, "Local analysis", "mpr")
    tab = workspace.activeTab
    wait_until(lambda: analysis.canAnalyzeNow(tab))
    entered, release = Event(), Event()

    def analyze(tool, paths, volume, phase, mask, cancel):
        entered.set()
        assert release.wait(10)
        return {}

    monkeypatch.setattr(managed_ai, "status", lambda *args, **kwargs: "ready")
    monkeypatch.setattr(managed_ai, "install", lambda *args, **kwargs: SimpleNamespace())
    monkeypatch.setattr(analysis_module, "_analyze", analyze)
    if task == "radiomics":
        click(window, find(window, "primaryTool-segmentation"))
        add_mask(tab, (0, 42, 39), "Target")
        click(window, find(window, "ctAiOpen_radiomics"))
        click(window, find(window, "ctAiConfirmMask"))
    else:
        click(window, find(window, "ctAiOpen"))
        click(window, find(window, "ctAiTask_nodules"))
    panel, reading, run = [find(window, name) for name in ("rightPanel", "workspaceLoader", "ctAiAnalyze")]
    global_cancel = window.findChild(QObject, "cancelGlobalAnalysis")

    def geometry():
        return [(item.mapToScene(QPointF()), item.width(), item.height()) for item in (panel, reading, run)]

    QTest.qWait(50)
    initial = geometry()
    heights = []

    def record_height():
        heights.append(panel.height())

    panel.heightChanged.connect(record_height)
    try:
        click(window, run)
        wait_until(entered.is_set)
        QTest.qWait(80)
        assert geometry() == initial
        assert all(height == initial[0][2] for height in heights), heights
        assert run.isEnabled() and run.property("text") == "Cancel task"
        assert not global_cancel.isVisible()
        title = find(window, "panelAnalysisJob")
        assert run.property("hintText") == title.property("text")
        app.settingsController.setValue('privacy', 'hideIdentity', True)
        assert records[0].series_description not in title.property("text")
        assert "Target" not in run.property("hintText")
        assert run.property("hintText") == title.property("text")
        app.settingsController.setValue('privacy', 'hideIdentity', False)
        if task == "radiomics":
            add_mask(tab, (0, 48, 51), "Another target")
            cancel = find(window, "cancelPanelAnalysis")
            assert not global_cancel.isVisible() and cancel.property("hintText").endswith("Target")
            assert not run.isEnabled()
        else:
            click(window, find(window, "ctAiBack"))
            wait_until(global_cancel.isVisible)
            click(window, find(window, "ctAiOpen"))
            wait_until(lambda: not global_cancel.isVisible())
            assert find(window, "ctAiAnalyze").isEnabled()
            click(window, find(window, "ctAiBack"))
            cancel = find(window, "cancelGlobalAnalysis")
        click(window, cancel)
        assert analysis._cancel.is_set()
    finally:
        panel.heightChanged.disconnect(record_height)
        analysis.cancel()
        release.set()
        wait_until(lambda: not analysis.activeTool and not global_cancel.isVisible())
    assert not warnings, warnings


@pytest.mark.parametrize("task", ["nodules", "radiomics"])
def test_global_cancel_names_job_and_source_across_tabs(sidebar_scene, monkeypatch, task):
    window, app, records, warnings = sidebar_scene
    workspace, analysis = app.workspaceController, app.ctAnalysisController
    app.languageController.selectLanguage('en-US')
    app.settingsController.setValue('services', 'aiEnabled', True)
    record = records[0]
    workspace.createTab(record.series_instance_uid, 'Lesion study', 'mpr')
    tab = workspace.activeTab
    wait_until(lambda: analysis.canAnalyzeNow(tab))
    entered, release = Event(), Event()

    def analyze(tool, paths, volume, phase, mask, cancel):
        entered.set()
        assert release.wait(6)
        return dict(candidates=[])

    monkeypatch.setattr(managed_ai, 'install', lambda *args, **kwargs: SimpleNamespace())
    monkeypatch.setattr(analysis_module, '_analyze', analyze)
    try:
        mask_name = 'Synthetic free-text identifier'
        if task == 'radiomics':
            from test_ct_radiomics_qml import add_mask
            add_mask(tab, (0, 42, 39), mask_name)
            analysis.analyze(task, tab)
        else:
            analysis.runTasks(tab, ['nodules', 'renalCysts'])
        wait_until(entered.is_set)
        workspace.createTab(records[1].series_instance_uid, 'Other series', '2d')
        label = find(window, 'globalAnalysisJob')
        assert label.isVisible() and (mask_name if task == 'radiomics' else 'Lung nodule candidates') in label.property('text')
        assert record.series_description in label.property('text')
        from voxplane.ui.reading_identity import source_code
        code = source_code(record.series_instance_uid)
        for global_hide, local_hide in ((True, False), (False, False), (False, True)):
            app.settingsController.setValue('privacy', 'hideIdentity', global_hide)
            tab.activeViewport.setViewportSetting('hide-sensitive-info', local_hide)
            text = label.property('text')
            assert (code in text) == (global_hide or local_hide)
            assert (record.series_description in text) != (global_hide or local_hide)
            assert (mask_name in text) == (task == 'radiomics' and not (global_hide or local_hide))
            assert find(window, 'cancelGlobalAnalysis').property('hintText') == text
        click(window, find(window, 'cancelGlobalAnalysis'))
        assert analysis._cancel.is_set()
        workspace.closeTab(tab.tab_config.tab_id)
        assert code in label.property('text') and record.series_description not in label.property('text')
        assert mask_name not in label.property('text')
        assert find(window, 'cancelGlobalAnalysis').isVisible()
        release.set()
        wait_until(lambda: not analysis.activeTool and not label.isVisible())
        assert not warnings, warnings
    finally:
        release.set()


def test_disposing_previous_target_preserves_independent_install(exchange, monkeypatch):
    app, tab, _ = exchange
    analysis = app.ctAnalysisController
    started, release = Event(), Event()
    app.settingsController.setValue('services', 'aiEnabled', True)

    def install(tool, cancel, progress, **kwargs):
        if tool == 'radiomics':
            started.set()
            assert release.wait(5)
        return SimpleNamespace()

    monkeypatch.setattr(managed_ai, 'install', install)
    monkeypatch.setattr(analysis_module, '_analyze', lambda *args: dict(candidates=[]))
    try:
        analysis.analyze('nodules', tab)
        previous_job = analysis._cancel
        wait_until(lambda: not analysis.activeTool)
        assert analysis.resultFor(tab, 'nodules')
        analysis.install('radiomics')
        wait_until(started.is_set)
        app.workspaceController.closeTab(tab.tab_config.tab_id)
        analysis._receive((previous_job, None, None, 'late completion'))
        assert not analysis._cancel.is_set() and analysis.installationTool == 'radiomics'
        assert analysis.activeTool == 'radiomics'
    finally:
        release.set()


@pytest.mark.parametrize('mode', ['segmentation', 'environment'])
def test_closing_selected_organ_tab_only_cancels_owned_inference(exchange, monkeypatch, mode):
    import json
    import sys
    from test_local_segmentation_controller import probe_result

    app, tab, _ = exchange
    settings = app.settingsController
    settings.setValue('services', 'aiEnabled', True)
    settings.setValue('services', 'segmentationPython', sys.executable)
    settings.setValue('services', 'segmentationOrgans', ['liver'])
    organ = app.localSegmentationController
    organ._checked_config = organ._configuration()
    organ._environment = probe_result()
    assert organ.prepare(tab)
    entered, release = Event(), Event()
    events = []

    def bridge(command, log, cancel, receive, **kwargs):
        events.append(cancel)
        entered.set()
        assert release.wait(5)
        if cancel.is_set():
            raise InterruptedError()
        (Path(command[-1]) / 'result.json').write_text(json.dumps(probe_result()))

    monkeypatch.setattr('voxplane.ui.controller.local_segmentation_controller.run_process', bridge)
    try:
        if mode == 'segmentation':
            organ.start()
        else:
            organ.checkEnvironment()
        wait_until(entered.is_set)
        app.workspaceController.closeTab(tab.tab_config.tab_id)
        assert not organ.hasTarget and events[0].is_set() == (mode == 'segmentation')
        release.set()
        wait_until(lambda: not organ.busy)
        assert organ.state == ('cancelled' if mode == 'segmentation' else 'ready')
    finally:
        release.set()
