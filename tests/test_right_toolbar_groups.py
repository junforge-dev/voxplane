"""Grouped tools remain reachable while keeping the reading panel compact."""
import pytest
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QTest
from test_series_sidebar import sidebar_scene
from test_tag_qml import find, click, descendants
from test_dicom_tags import qt_app, wait_until


def _open_ct_phases(sidebar_scene, tmp_path):
    from test_four_d import _cross_series_four_d
    from voxplane.model import DicomFolderScanSnapshot

    window, app, _, warnings = sidebar_scene
    records = _cross_series_four_d(tmp_path / "phases")
    app._series_catalog.update(DicomFolderScanSnapshot(tmp_path, 6, 6, 0, records))
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "4D", "4d")
    tab = ws.activeTab
    wait_until(lambda: app.ctAnalysisController.canAnalyzeNow(tab))
    return window, app, ws, tab, warnings


@pytest.mark.parametrize("width", [240, 300])
def test_phase_change_keeps_ct_action_and_reading_tools_in_place(sidebar_scene, tmp_path, width):
    window, app, ws, tab, warnings = _open_ct_phases(sidebar_scene, tmp_path)
    app.settingsController.setValue("layout", "rightPanelWidth", width)
    tab.toolController.activateTool("play")
    panel = find(window, "rightPanel")
    entry = find(window, "ctAiOpen")
    toolbar = find(window, "primaryToolBar")
    phase = find(window, "phaseButton-1")
    assert entry.isVisible() and entry.isEnabled()

    def layout():
        QTest.qWait(40)
        return [(item.mapToScene(QPointF()), item.width(), item.height())
                for item in (panel, entry, toolbar, phase)]

    baseline = layout()
    assert panel.width() == width and toolbar.isVisible()
    pending = []
    ws.renderRequested.disconnect(app.render_service.submit)
    ws.renderRequested.connect(pending.append)
    click(window, phase)
    assert len(pending) == 3
    click(window, entry)
    assert not panel.property("workspaceOpen")
    for request in tuple(pending):
        assert not app.ctAnalysisController.canAnalyzeNow(tab)
        assert layout() == baseline
        assert entry.isVisible() and not entry.isEnabled()
        app.render_service.submit(request)
        wait_until(lambda: request.request_id not in tab._active_mpr_requests)
    wait_until(lambda: tab.currentPhaseIndex == 1 and app.ctAnalysisController.canAnalyzeNow(tab))
    assert layout() == baseline
    assert entry.isVisible() and entry.isEnabled()
    assert not warnings, warnings


@pytest.mark.parametrize("width", [240, 300, 420])
def test_ct_analysis_keeps_expanded_reading_width(sidebar_scene, tmp_path, width):
    window, app, _, _, warnings = _open_ct_phases(sidebar_scene, tmp_path)
    window.resize(1440, window.height())
    app.settingsController.setValue("layout", "rightPanelWidth", width)
    panel = find(window, "rightPanel")
    center = find(window, "centerPanel")
    entry = find(window, "ctAiOpen")
    wait_until(lambda: panel.width() == width)
    QTest.qWait(40)
    before = (center.width(), panel.x(), panel.width())
    changes = []

    def record():
        changes.append((center.width(), panel.x(), panel.width()))

    signals = [center.widthChanged, panel.xChanged, panel.widthChanged]
    for signal in signals:
        signal.connect(record)
    try:
        click(window, entry)
        assert panel.property("workspacePage") == "ai"
        back = find(window, "ctAiBack")
        assert back.isEnabled()
        click(window, back)
        assert not panel.property("workspaceOpen") and entry.isVisible()
    finally:
        for signal in signals:
            signal.disconnect(record)
    assert not changes, (before, changes)
    assert not warnings, warnings


def _installed_ct_tasks(sidebar_scene, tmp_path, monkeypatch):
    from voxplane.infrastructure import managed_ai

    window, app, _, _, warnings = _open_ct_phases(sidebar_scene, tmp_path)
    monkeypatch.setattr(managed_ai, "status", lambda *args, **kwargs: "ready")
    app.settingsController.setValue("services", "aiEnabled", True)
    click(window, find(window, "ctAiOpen"))
    return window, warnings


def test_long_ct_task_names_fit_without_moving_the_results(sidebar_scene, tmp_path, monkeypatch):
    window, app, _, _ = sidebar_scene
    app.languageController.selectLanguage("pt-BR")
    app.settingsController.setValue("layout", "rightPanelWidth", 240)
    _, warnings = _installed_ct_tasks(sidebar_scene, tmp_path, monkeypatch)
    picker = find(window, "ctAiResultsTask")
    wait_until(lambda: find(window, "rightPanel").width() == 240)
    QTest.qWait(40)
    initial = (picker.mapToScene(QPointF()), picker.height())
    for name in ("renalCysts", "nodules"):
        task = find(window, "ctAiTask_" + name)
        click(window, task)
        wait_until(lambda: picker.property("displayText") == task.property("text"))
        QTest.qWait(40)
        for control in (task, picker):
            label = control.property("contentItem")
            assert not label.property("truncated")
            assert label.property("contentHeight") <= control.height()
        assert (picker.mapToScene(QPointF()), picker.height()) == initial
    click(window, picker)
    wait_until(lambda: picker.property("highlightedIndex") >= 0)
    options = [item for item in descendants(window.contentItem())
               if item.isVisible() and item.inherits("QQuickItemDelegate")
               and item.property("text") == picker.property("displayText")]
    assert options
    for item in options:
        left = item.mapToScene(QPointF()).x()
        assert 0 <= left <= window.width() - item.width()
        assert not item.property("contentItem").property("truncated")
    QTest.keyClick(window, Qt.Key_Escape)
    assert not warnings, warnings


def _open_ct_history(sidebar_scene, monkeypatch, old_count, new_count, *, compact=False):
    from test_nodule_detection_qml import _add_nodule_history, panel_click
    from voxplane.core.ct_analysis_state import group_key
    from voxplane.infrastructure import managed_ai

    window, app, records, warnings = sidebar_scene
    monkeypatch.setattr(managed_ai, "status", lambda *a, **kw: "available" if compact else "ready")
    app.languageController.selectLanguage("zh-CN")
    app.settingsController.setValue("layout", "rightPanelWidth", 240 if compact else 300)
    app.settingsController.setValue("services", "aiEnabled", True)
    window.resize(1420, 720 if compact else 850)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    tab = ws.activeTab
    _add_nodule_history(tab)
    volume = tab.activeViewport._voi_volume
    old, new = tab._ct_analysis[group_key(volume, None)]["runs"]["nodules"]
    old["candidates"] = old["candidates"][:old_count]
    new["candidates"] = new["candidates"][:new_count]
    old["version"] = new["version"] = "0.6.8"
    new["device"] = "cpu"
    panel_click(window, "ctAiOpen")
    return window, app, tab, warnings


@pytest.mark.parametrize("old_count,new_count", [(2, 2), (1, 2), (2, 1), (1, 1)])
def test_switching_ct_history_keeps_review_controls_in_place(sidebar_scene, monkeypatch, old_count, new_count):
    from test_nodule_detection_qml import panel_click

    window, app, tab, warnings = _open_ct_history(sidebar_scene, monkeypatch, old_count, new_count)
    picker = find(window, "ctAiRuns")
    summary = find(window, "ctAiResultSummary")
    controls = [find(window, name) for name in ("ctAnalysisRows", "ctAiReview", "ctAiLocate")]
    forward = next(item for item in descendants(window.contentItem()) if item.objectName() == "ctAiNext")
    back = next(item for item in descendants(window.contentItem()) if item.objectName() == "ctAiPrevious")

    def positions(run):
        wait_until(lambda: app.ctAnalysisController.resultFor(tab, "nodules")["runId"] == run)
        QTest.qWait(40)
        assert ("cpu" in summary.property("text")) == (run == "new")
        assert summary.property("contentHeight") <= summary.height()
        count = new_count if run == "new" else old_count
        assert controls[0].property("count") == count
        assert forward.isEnabled() == (count > 1) and not back.isEnabled()
        return [item.mapToScene(QPointF()) for item in controls]

    initial = positions("new")
    for key, run in ((Qt.Key_Down, "old"), (Qt.Key_Up, "new")):
        panel_click(window, "ctAiRuns")
        wait_until(lambda: picker.property("highlightedIndex") >= 0)
        QTest.keyClick(window, key)
        QTest.keyClick(window, Qt.Key_Return)
        wait_until(lambda: picker.property("highlightedIndex") < 0)
        assert positions(run) == initial
        assert forward.isVisible() == back.isVisible() == (max(old_count, new_count) > 1)
    assert not warnings, warnings


def test_scrolled_ct_history_keeps_picker_in_place_on_empty_run(sidebar_scene, monkeypatch):
    from test_nodule_detection_qml import panel_click

    window, app, tab, warnings = _open_ct_history(sidebar_scene, monkeypatch, 0, 2, compact=True)
    for task in ("renalCysts", "nodules"):
        panel_click(window, "ctAiTask_" + task)
    assert find(window, "ctAiDownloadSummary").property("text")
    scroll = find(window, "ctAiTaskScroll")
    picker = find(window, "ctAiRuns")
    review = find(window, "ctAiReview")
    QTest.qWait(60)
    scroll.setProperty("contentY", max(0, scroll.property("contentHeight") - scroll.height()))
    QTest.qWait(40)
    initial = picker.mapToScene(QPointF())
    for key, run in ((Qt.Key_Down, "old"), (Qt.Key_Up, "new"), (Qt.Key_Down, "old")):
        click(window, picker)
        wait_until(lambda: picker.property("highlightedIndex") >= 0)
        QTest.keyClick(window, key)
        QTest.keyClick(window, Qt.Key_Return)
        wait_until(lambda: app.ctAnalysisController.resultFor(tab, "nodules")["runId"] == run)
        QTest.qWait(50)
        assert picker.mapToScene(QPointF()) == initial
        assert review.isVisible() == (run == "new")
    scroll.setProperty("contentY", 0)
    QTest.qWait(40)
    assert scroll.property("contentHeight") <= scroll.height()
    assert not warnings, warnings


@pytest.mark.parametrize("removed", [None, 1, 0])
def test_stepping_between_renal_findings_keeps_navigation_in_place(sidebar_scene, removed):
    from test_ct_radiomics_qml import add_mask
    from test_nodule_detection_qml import panel_click
    from voxplane.core.ct_analysis_state import group_key

    window, app, records, warnings = sidebar_scene
    app.languageController.selectLanguage("pt-BR")
    at_bottom = removed == 0
    app.settingsController.setValue("layout", "rightPanelWidth", 240 if at_bottom else 400)
    window.resize(1420, 720 if at_bottom else 850)
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, "CT", "mpr")
    wait_until(lambda: ws.activeLoadState.status == "ready")
    tab = ws.activeTab
    volume = tab.activeViewport._voi_volume
    rows = []
    for index, (offset, ml) in enumerate(((1, 0.02), (52, 10.2)), 1):
        mask = add_mask(tab, (0, offset, offset), f"Finding {index}")
        center = (volume.geometry.voxel_to_patient @ [1, offset + 2, offset + 3, 1])[:3]
        rows.append(dict(id=mask["id"], number=index, side="left", center_lps_mm=center.tolist(),
                         volume_ml=ml, review="pending"))
    report = dict(model="total-fast-297", version="2.18.0", completed="2026-11-24", runId="run", lesions=rows)
    tab._ct_analysis = {group_key(volume, None): {"runs": {"renalCysts": [report]}}}
    if removed is not None:
        tab.voiController.remove(rows[removed]["id"])
    panel_click(window, "ctAiOpen")
    caption = find(window, "ctAiLesionGeometry")
    picker = find(window, "ctAnalysisRows")
    controls = [find(window, name) for name in ("ctAiNext", "ctAiPrevious", "ctAiReview", "ctAiLocate")]
    show_mask = find(window, "ctAiShowMask")
    notice = next(item for item in descendants(window.contentItem()) if item.objectName() == "ctAiLesionNotice")
    scroll = find(window, "ctAiTaskScroll")
    if at_bottom:
        QTest.qWait(55)
        scroll.setProperty("contentY", max(0, scroll.property("contentHeight") - scroll.height()))

    def positions(index):
        wait_until(lambda: picker.property("currentIndex") == index)
        QTest.qWait(40)
        assert ("0.020 mL", "10.2 mL")[index] in caption.property("text")
        assert caption.property("contentHeight") <= caption.height()
        assert controls[2].isEnabled() and controls[3].isEnabled()
        assert show_mask.isVisible() and show_mask.isEnabled() == (index != removed)
        assert find(window, "ctAiEditCandidate").isEnabled() == (index != removed)
        assert find(window, "ctAiLesionRadiomics").isEnabled() == (index != removed)
        assert notice.isVisible() == (index == removed)
        if index == removed:
            assert not show_mask.property("checked")
            assert notice.property("text") and notice.property("contentHeight") <= notice.height()
        return scroll.property("contentY"), [item.mapToScene(QPointF()) for item in controls]

    initial = positions(0)
    for name, index in (("ctAiNext", 1), ("ctAiPrevious", 0)):
        if at_bottom:
            # Leave the viewport scrolled. Forcing focus would reveal the button first.
            click(window, find(window, name))
        else:
            panel_click(window, name)
        assert positions(index) == initial
    assert not warnings, warnings


def test_toggling_installed_ct_task_preserves_review_area(sidebar_scene, tmp_path, monkeypatch):
    window, warnings = _installed_ct_tasks(sidebar_scene, tmp_path, monkeypatch)
    task = find(window, "ctAiTask_nodules")
    scroll = find(window, "ctAiTaskScroll")
    run = find(window, "ctAiAnalyze")
    QTest.qWait(50)
    height = scroll.height()
    assert not run.isEnabled()
    for selected in (True, False):
        click(window, task)
        assert task.property("checked") == run.isEnabled() == selected
        assert scroll.height() == height
    assert not warnings, warnings


def test_ct_task_hint_does_not_steal_tab_focus(sidebar_scene, tmp_path, qt_app, monkeypatch):
    window, warnings = _installed_ct_tasks(sidebar_scene, tmp_path, monkeypatch)
    window.requestActivate()
    first = find(window, "ctAiTask_nodules")
    second = find(window, "ctAiTask_renalCysts")
    tip = next(child for child in first.findChildren(QObject) if child.inherits("QQuickToolTip"))
    hints = qt_app.styleHints()
    previous = hints.tabFocusBehavior()
    try:
        hints.setTabFocusBehavior(Qt.TabFocusAllControls)
        first.forceActiveFocus(Qt.TabFocusReason)
        wait_until(lambda: tip.property("visible"))
        QTest.keyClick(window, Qt.Key_Tab)
        wait_until(lambda: not tip.property("visible"))
        assert window.activeFocusItem() is second
        QTest.keyClick(window, Qt.Key_Space)
        assert second.property("checked") and not first.property("checked")
        assert not warnings, warnings
    finally:
        hints.setTabFocusBehavior(previous)


def test_open_ct_task_page_keeps_its_source_row_during_phase_change(sidebar_scene, tmp_path, monkeypatch):
    from voxplane.infrastructure import managed_ai

    window, app, ws, tab, warnings = _open_ct_phases(sidebar_scene, tmp_path)
    monkeypatch.setattr(managed_ai, "status", lambda *args, **kwargs: "ready")
    app.settingsController.setValue("services", "aiEnabled", True)
    click(window, find(window, "ctAiOpen"))
    click(window, find(window, "ctAiTask_nodules"))
    ai = app.ctAnalysisController
    source = find(window, "ctAiSource")
    run = find(window, "ctAiAnalyze")
    controls = [source, find(window, "ctAiTask_nodules"), find(window, "ctAiTask_renalCysts"),
                find(window, "ctAiResultsTask"), run]

    def layout():
        QTest.qWait(50)
        return [(item.mapToScene(QPointF()), item.height()) for item in controls]

    before, original = layout(), ai.sourceTitle(tab)
    assert run.isEnabled() and original and source.property("text") == original
    pending = []
    ws.renderRequested.disconnect(app.render_service.submit)
    ws.renderRequested.connect(pending.append)
    tab.setPhaseIndex(1)
    assert len(pending) == 3
    for request in tuple(pending):
        assert layout() == before
        assert not run.isEnabled() and not ai.sourceTitle(tab)
        assert source.isVisible() and source.property("text") not in ("", original)
        app.render_service.submit(request)
        wait_until(lambda: request.request_id not in tab._active_mpr_requests)
    wait_until(lambda: tab.currentPhaseIndex == 1 and ai.canAnalyzeNow(tab))
    assert layout() == before and run.isEnabled()
    assert source.property("text") == ai.sourceTitle(tab) != original
    assert not warnings, warnings


@pytest.mark.parametrize("opted_in", [False, True])
def test_pending_phase_keeps_segmentation_actions_in_place(sidebar_scene, tmp_path, opted_in):
    window, app, ws, tab, warnings = _open_ct_phases(sidebar_scene, tmp_path)
    app.settingsController.setValue("services", "aiEnabled", opted_in)
    click(window, find(window, "primaryTool-segmentation"))
    auto = "automaticSegmentationButton" if opted_in else "automaticSegmentationOptIn"
    actions = [find(window, name) for name in ("ctAiOpen_radiomics", auto)]
    before = [item.mapToScene(QPointF()) for item in actions]
    assert all(item.isEnabled() for item in actions)
    pending = []
    ws.renderRequested.disconnect(app.render_service.submit)
    ws.renderRequested.connect(pending.append)
    tab.setPhaseIndex(1)
    QTest.qWait(60)
    assert len(pending) == 3
    assert all(item.isVisible() and not item.isEnabled() for item in actions)
    assert [item.mapToScene(QPointF()) for item in actions] == before
    for request in tuple(pending):
        app.render_service.submit(request)
    wait_until(lambda: tab.currentPhaseIndex == 1 and app.ctAnalysisController.canAnalyzeNow(tab))
    assert all(item.isVisible() and item.isEnabled() for item in actions)
    assert [item.mapToScene(QPointF()) for item in actions] == before
    assert not warnings, warnings


@pytest.mark.parametrize("collapsed", [False, True])
def test_ct_entry_stays_dimmed_until_phase_playback_stops(sidebar_scene, tmp_path, collapsed):
    window, app, _, tab, warnings = _open_ct_phases(sidebar_scene, tmp_path)
    app.settingsController.setValue("layout", "rightPanelCollapsed", collapsed)
    tab.setFps(2)
    play = find(window, "compactTool-play" if collapsed else "primaryTool-play")
    entry = find(window, "ctAiOpen")
    assert entry.isEnabled()
    before = play.mapToScene(QPointF())
    click(window, play)
    try:
        wait_until(lambda: tab.currentPhaseIndex == 1 and app.ctAnalysisController.supportsAnalysis(tab))
        assert tab.playing and entry.isVisible() and not entry.isEnabled()
        assert not app.ctAnalysisController.canAnalyzeNow(tab)
        assert play.mapToScene(QPointF()) == before
    finally:
        tab.pausePlayback()
    wait_until(entry.isEnabled)
    assert play.mapToScene(QPointF()) == before
    assert not warnings, warnings


def test_open_analysis_page_rejects_playing_phase_and_keeps_the_active_job_still(
        sidebar_scene, tmp_path, monkeypatch):
    from threading import Event
    from types import SimpleNamespace
    from voxplane.infrastructure import managed_ai
    from voxplane.ui.controller import ct_analysis_controller

    window, app, _, tab, warnings = _open_ct_phases(sidebar_scene, tmp_path)
    app.settingsController.setValue("services", "aiEnabled", True)
    ai = app.ctAnalysisController
    entered, release = Event(), Event()
    checked_models = []

    def analyze(tool, paths, volume, phase, mask, cancel):
        entered.set()
        assert release.wait(12)
        return {"candidates": []}

    def status(tool, **kwargs):
        checked_models.append(tool)
        return "ready"

    monkeypatch.setattr(managed_ai, "status", status)
    monkeypatch.setattr(managed_ai, "install", lambda *args, **kwargs: SimpleNamespace())
    monkeypatch.setattr(ct_analysis_controller, "_analyze", analyze)
    click(window, find(window, "ctAiOpen"))
    click(window, find(window, "ctAiTask_nodules"))
    run = find(window, "ctAiAnalyze")
    source = find(window, "ctAiSource")
    reading = find(window, "workspaceLoader")
    panel = find(window, "rightPanel")
    footer = window.findChild(QObject, "cancelGlobalAnalysis")
    tab.setFps(3)
    reading.forceActiveFocus()
    assert set(checked_models) == {"nodules", "totalseg"}
    checked_models.clear()
    QTest.keyClick(window, Qt.Key_Space)
    try:
        wait_until(lambda: tab.currentPhaseIndex == 1 and ai.supportsAnalysis(tab))
        assert tab.playing and not run.isEnabled() and not ai.canAnalyzeNow(tab)
        paused_prompt = source.property("text")
        assert source.isVisible() and paused_prompt and paused_prompt != ai.sourceTitle(tab)
        assert len(checked_models) == 0, checked_models
        ai.runTasks(tab, ["nodules"])
        assert not ai.activeTool and not entered.is_set()
        assert not app.localSegmentationController.prepare(tab)
        tab.pausePlayback()
        wait_until(run.isEnabled)
        assert source.property("text") == ai.sourceTitle(tab)
        heights = []

        def record():
            heights.append((panel.height(), reading.height()))

        panel.heightChanged.connect(record)
        reading.heightChanged.connect(record)
        click(window, run)
        # The worker can enter analysis before Qt consumes its running signal.
        # Let the installation-boundary refresh finish before counting phase changes.
        wait_until(lambda: entered.is_set() and not ai.preparingPackage)
        title = ai.activeSourceTitle
        assert title and run.property("hintText").endswith(title)
        checked_models.clear()
        reading.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Space)
        for phase in (2, 0, 1, 2):
            wait_until(lambda: tab.currentPhaseIndex == phase and ai.supportsAnalysis(tab))
            assert tab.playing and not footer.isVisible() and not run.isEnabled()
            assert source.isVisible() and source.property("text") == paused_prompt
            cancel = find(window, "cancelPanelAnalysis")
            assert cancel.isEnabled() and cancel.property("hintText").endswith(title)
        assert len(checked_models) == 0, checked_models
        tab.pausePlayback()
        assert not heights, heights
        panel.heightChanged.disconnect(record)
        reading.heightChanged.disconnect(record)
        click(window, cancel)
        assert ai._cancel.is_set()
    finally:
        tab.pausePlayback()
        ai.cancel()
        release.set()
        wait_until(lambda: not ai.activeTool)
    assert not warnings, warnings


def test_grouped_toolbar_more_and_width_stability(sidebar_scene, tmp_path):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'CT', '2d')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    panel = find(window, 'rightPanel')
    assert panel.width() == 300
    for theme, locale in [('dark','zh-CN'), ('light','en-US'), ('graphite','zh-CN')]:
        app.settingsController.setValue('appearance', 'theme', theme)
        app.languageController.selectLanguage(locale)
        for width in (240, 300, 420):
            app.settingsController.setValue('layout', 'rightPanelWidth', width)
            QTest.qWait(60)
            toolbar = find(window, 'primaryToolBar')
            assert toolbar.height() <= 130
            start_width = panel.width()
            for tool in ('window','pan','zoom','measure','service'):
                click(window, find(window, 'primaryTool-'+tool))
                assert ws.activeTab.toolController.activeTool == tool
                assert panel.width() == start_width
            more = find(window, 'primaryToolsMore')
            click(window, more)
            assert find(window, 'primaryTool-export').isVisible()
            assert window.grabWindow().save(str(tmp_path/f'{theme}-{width}-more.png'))
            click(window, more)
            assert not any(i.objectName() == 'primaryTool-export' and i.isVisible()
                           for i in descendants(window.contentItem()))
            click(window, more)
            click(window, find(window, 'primaryTool-export'))
            assert ws.activeTab.toolController.activeTool == 'export'
            assert more.parentItem().property("iconName") == "export"
            assert more.parentItem().property("shortLabel") != more.parentItem().property("label")
            assert toolbar.height() <= 130 and panel.width() == start_width
            for name in ('primaryTool-window','primaryTool-measure','primaryToolsMore'):
                item=find(window,name); pos=item.mapToScene(QPointF())
                assert pos.x() >= 0 and pos.x()+item.width() <= window.width()
            assert window.grabWindow().save(str(tmp_path/f'{theme}-{width}.png'))
    assert not warnings, warnings
