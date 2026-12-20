import os
import time

import pytest
from PySide6.QtTest import QTest
from test_pacs_qml import scene
from test_dicom_tags import qt_app
from test_display_settings_qml import select_category
from test_tag_qml import find,click

def test_ai_and_services_have_separate_content(scene):
    from test_tag_qml import descendants
    window, app, warnings = scene
    app.workspaceController.openSettings()
    select_category(window, 'ai')
    find(window, 'ctAiInstall_totalseg')
    assert not any(item.isVisible() and item.objectName() == 'setting-services-mtfFrequencyUnit'
                   for item in descendants(window.contentItem()))
    select_category(window, 'services')
    find(window, 'setting-services-mtfFrequencyUnit')
    assert not any(item.isVisible() and item.objectName() == 'ctAiInstall_totalseg'
                   for item in descendants(window.contentItem()))
    assert not warnings, warnings

@pytest.mark.parametrize('language',['zh-CN','en-US'])
@pytest.mark.parametrize('theme',['dark','graphite','light'])
def test_local_environment_settings_load_in_minimum_window(scene,language,theme):
    window,app,warnings=scene
    app.settingsController.setValue('appearance','language',language)
    app.settingsController.setValue('appearance','theme',theme)
    app.workspaceController.openSettings()
    window.resize(1280,720)
    QTest.qWait(60)
    select_category(window,'ai')
    QTest.qWait(60)
    assert not warnings,warnings
    if language=='en-US':assert app.localSegmentationController.message=='Environment not checked'

@pytest.mark.parametrize('width',[240,300,420])
def test_dialog_search_selection_and_responsive_size(scene,width):
    from PySide6.QtCore import QUrl,QMetaObject
    from PySide6.QtQml import QQmlComponent
    from pathlib import Path
    window,app,warnings=scene
    app.settingsController.setValue("services", "aiEnabled", True)
    c=app.localSegmentationController
    c._environment={'model_ready':True,'devices':['cpu'],'organs':['liver','spleen','kidney_left','kidney_right']}
    c._state='ready'
    c._checked_config=c._configuration()
    path=Path(__file__).resolve().parents[1]/'src/voxplane/qml/sections/right/panels/AutomaticSegmentationDialog.qml'
    from PySide6.QtQml import qmlEngine
    component=QQmlComponent(qmlEngine(window),QUrl.fromLocalFile(str(path)))
    assert component.isReady(), [e.toString() for e in component.errors()]
    dialog=component.createWithInitialProperties({'controller':c,'settingsController':app.settingsController})
    assert dialog
    dialog.setParent(window)
    dialog.setProperty("parent",window.contentItem())
    app.settingsController.setValue("layout","rightPanelWidth",width)
    window.resize(1280,720)
    QMetaObject.invokeMethod(dialog,'open')
    QTest.qWait(80)
    assert dialog.property('visible')
    assert dialog.property('width')<=window.width() and dialog.property('height')<=window.height()
    c.selectAll(False);assert not any(o['selected'] for o in c.organs)
    c.selectOrgan('liver',True);assert [o['id'] for o in c.organs if o['selected']]==['liver']
    QMetaObject.invokeMethod(dialog,'close');dialog.deleteLater()
    assert not warnings,warnings


def test_unsupported_target_error_is_not_replaced_by_automatic_probe(scene):
    from PySide6.QtCore import QUrl,QMetaObject
    from PySide6.QtQml import QQmlComponent,qmlEngine
    from pathlib import Path
    window,app,warnings=scene
    app.settingsController.setValue("services", "aiEnabled", True)
    c=app.localSegmentationController
    assert not c.prepare(None)
    error=c.message
    path=Path(__file__).resolve().parents[1]/'src/voxplane/qml/sections/right/panels/AutomaticSegmentationDialog.qml'
    component=QQmlComponent(qmlEngine(window),QUrl.fromLocalFile(str(path)))
    dialog=component.createWithInitialProperties({'controller':c})
    dialog.setParent(window);dialog.setProperty('parent',window.contentItem())
    QMetaObject.invokeMethod(dialog,'open');QTest.qWait(20)
    assert c.state=='error' and c.message==error
    QMetaObject.invokeMethod(dialog,'close');dialog.deleteLater()


def test_model_catalog_opt_in_and_independent_radiomics(scene, monkeypatch):
    from voxplane.infrastructure import managed_ai
    window, app, warnings = scene
    monkeypatch.setattr(managed_ai, "status", lambda *args, **kwargs: "available")
    monkeypatch.setattr(managed_ai, "install", lambda *args, **kwargs: pytest.fail("unexpected installation"))
    app.workspaceController.openSettings()
    select_category(window, "ai")
    toggle = find(window, "setting-services-aiEnabled")
    models = [find(window, "ctAiInstall_" + t["tool"]) for t in app.ctAnalysisController.taskCatalog]
    assert len(models) == 2 and not toggle.property("checked")
    assert all(not button.isEnabled() for button in models)
    assert find(window, "ctAiInstall_radiomics").isEnabled()
    click(window, toggle)
    assert app.settingsController.values["services"]["aiEnabled"]
    assert all(button.isEnabled() for button in models) and not app.ctAnalysisController.activeTool
    click(window, toggle)
    assert not app.settingsController.values["services"]["aiEnabled"]
    assert find(window, "ctAiInstall_radiomics").isEnabled()
    assert not warnings, warnings


def test_one_click_totalseg_from_settings(scene, tmp_path, monkeypatch):
    """Exercise the real download too when VOXPLANE_TEST_AI_DOWNLOAD=1."""
    from threading import Event
    from types import SimpleNamespace
    from test_dicom_tags import wait_until
    from test_tag_qml import descendants
    from voxplane.infrastructure import managed_ai

    window, app, warnings = scene
    analysis = app.ctAnalysisController
    segmentation = app.localSegmentationController
    analysis.root = tmp_path / "ai-tools"
    real = os.environ.get("VOXPLANE_TEST_AI_DOWNLOAD") == "1"
    done = Event()
    if real:
        # This case exercises a first install even on developer machines with existing models.
        monkeypatch.setattr("voxplane.infrastructure.existing_totalseg.installed_pythons", lambda: [])
        monkeypatch.setattr(managed_ai, "weight_locations", lambda python: [])
    else:
        def install(tool, cancel, report, *, root, segmentation_config):
            assert tool == "totalseg" and root == analysis.root
            report("Downloading models/model.pt")
            report(managed_ai.DownloadProgress(2**20, 4 * 2**20))
            assert done.wait(20)
            return SimpleNamespace(python=tmp_path / "python", models=tmp_path / "models")
        monkeypatch.setattr(managed_ai, "status", lambda *a, **kw: "ready" if done.is_set() else "available")
        monkeypatch.setattr(managed_ai, "install", install)
        probes = []
        monkeypatch.setattr(segmentation, "checkEnvironment", lambda: probes.append(True))
    window.resize(1280, 720)
    app.languageController.selectLanguage("zh-CN")
    app.workspaceController.openSettings()
    select_category(window, "ai")
    install_button = find(window, "ctAiInstall_totalseg")
    assert not install_button.isEnabled() and install_button.property("text") == "一键安装"
    assert find(window, "installPurpose_totalseg").property("text") == "CT 器官与病灶分割"
    assert find(window, "installCapabilities_totalseg").property("text") == "器官勾画 · 肾囊肿候选"
    assert find(window, "installCapabilities_nodules").property("text") == "肺结节候选"
    assert not any(i.isVisible() and i.objectName() == "autoSegChoosePython" for i in descendants(window.contentItem()))
    click(window, find(window, "setting-services-aiEnabled"))
    assert install_button.isEnabled() and not analysis.root.exists()
    advanced_names = {"autoSegAdvanced", "autoSegChoosePython", "autoSegChooseWeights", "autoSegDevice", "autoSegDetect"}
    assert not any(i.isVisible() and i.objectName() in advanced_names for i in descendants(window.contentItem()))
    assert window.grabWindow().save(str(tmp_path / "settings-before.png"))
    try:
        click(window, install_button)
        wait_until(lambda: analysis.activeTool == "totalseg" and install_button.property("text") == "取消任务")
        if not real:
            bar = find(window, "installProgress_totalseg")
            wait_until(lambda: not bar.property("indeterminate") and bar.property("value") == 25)
            assert "1.0 / 4.0 MiB（25%）" in find(window, "installStatus_totalseg").property("text")
            assert window.grabWindow().save(str(tmp_path / "settings-progress.png"))
    finally:
        done.set()
    def completed():
        return not analysis.activeTool and not segmentation.busy

    if real:
        # A fresh install includes uv and the locked CPU runtime. uv can remain
        # silent throughout dependency downloads, unlike the model downloader.
        _wait_for_model(completed, analysis, fresh=True)
    else:
        wait_until(completed, timeout=5000)
    assert install_button.property("text") == "已安装" and not install_button.isEnabled(), analysis.statusMessage
    assert not any(i.isVisible() and i.objectName() == "installProgress_totalseg" for i in descendants(window.contentItem()))
    services = app.settingsController.section("services")
    if real:
        paths = managed_ai.paths("totalseg", root=analysis.root)
        assert paths and segmentation.ready, segmentation.environmentMessage
        assert {"kidney_cyst_left", "kidney_cyst_right", "liver"} <= {o["id"] for o in segmentation.organs}
        assert services["segmentationPython"] == str(paths.python)
        assert services["segmentationWeights"] == str(paths.models)
    else:
        assert probes and services["segmentationPython"] == str(tmp_path / "python")
        assert services["segmentationWeights"] == str(tmp_path / "models")
    assert window.grabWindow().save(str(tmp_path / "settings-installed.png"))
    assert not warnings, warnings


def _pump_install():
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    time.sleep(.025)  # Allow Python workers to receive bytes and emit progress.


def _wait_for_model(predicate, analysis, *, clock=time.monotonic, pump=_pump_install, started=None, fresh=False):
    """Bound real downloads by both progress and total time, independently of offline tests."""
    last_progress = clock()
    start = last_progress if started is None else started
    previous = None
    while not predicate():
        state = (analysis.activeTool, analysis.downloadPercent, str(analysis.statusMessage))
        now = clock()
        if state != previous:
            previous, last_progress = state, now
        idle_limit = 1800 if fresh and state[1] < 0 else 120
        if now - last_progress >= idle_limit or now - start >= (2700 if fresh else 900):
            raise AssertionError(f"Model installation timed out after {now-start:.0f}s, "
                                 f"unchanged for {now-last_progress:.0f}s, tool={state[0]}, "
                                 f"progress={state[1]}%, last status={state[2]}")
        pump()


@pytest.mark.parametrize("missing_weights", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.environ.get("VOXPLANE_TEST_AI_DOWNLOAD") != "1", reason="Enable the real model download"))])
@pytest.mark.skipif(not all(os.environ.get(k) for k in ("VOXPLANE_TEST_EXISTING_TOTAL_PYTHON", "VOXPLANE_TEST_EXISTING_TOTAL_WEIGHTS")),
                    reason="Provide an existing external TotalSegmentator environment")
def test_one_click_reuses_existing_environment(scene, tmp_path, monkeypatch, missing_weights):
    from pathlib import Path
    from test_dicom_tags import wait_until
    from voxplane.infrastructure import managed_ai
    window, app, warnings = scene
    analysis = app.ctAnalysisController
    analysis.root = tmp_path / "ai-tools"
    python = os.environ["VOXPLANE_TEST_EXISTING_TOTAL_PYTHON"]
    weights = tmp_path / "missing-weights" if missing_weights else Path(os.environ["VOXPLANE_TEST_EXISTING_TOTAL_WEIGHTS"])
    monkeypatch.setattr("voxplane.infrastructure.existing_totalseg.installed_pythons", lambda: [python])
    monkeypatch.setattr("voxplane.infrastructure.existing_totalseg.weight_locations", lambda p: [weights])
    if not missing_weights:
        def forbid_download(*args, **kwargs):
            # The installer runs on a worker; pytest.fail would bypass its error handler.
            raise AssertionError(f"Unexpected download while reusing TotalSegmentator weights at {weights}")

        monkeypatch.setattr(managed_ai, "_download", forbid_download)
    window.resize(1280, 720)
    app.languageController.selectLanguage("zh-CN")
    app.workspaceController.openSettings()
    select_category(window, "ai")
    click(window, find(window, "setting-services-aiEnabled"))
    click(window, find(window, "ctAiInstall_totalseg"))
    if missing_weights:
        started = time.monotonic()
        _wait_for_model(lambda: ("MiB" in analysis.statusMessage and
                                 (analysis.downloadPercent < 0 or analysis.downloadPercent >= 10))
                        or not analysis.activeTool, analysis, started=started)
        assert "MiB" in analysis.statusMessage, analysis.statusMessage
        assert find(window, "installProgress_totalseg").isVisible()
        assert window.grabWindow().save(str(tmp_path / "model-download.png"))
    def completed():
        return not analysis.activeTool and not app.localSegmentationController.busy

    if missing_weights:
        _wait_for_model(completed, analysis, started=started)
    else:
        wait_until(completed, timeout=120000)
    paths = managed_ai.paths("totalseg", root=analysis.root)
    assert paths and paths.python == Path(python) and app.localSegmentationController.ready, analysis.statusMessage
    if missing_weights:
        assert paths.models.is_relative_to(analysis.root) and not weights.exists()
        assert (analysis.root / "downloads" / managed_ai.TOTAL_DIGEST).is_file()
        assert not (analysis.root / "package-cache").exists()
    else:
        assert paths.models == weights and not (analysis.root / "downloads").exists()
    assert find(window, "installStatus_totalseg").property("text") == "已使用本机已有的 TotalSegmentator。"
    assert window.grabWindow().save(str(tmp_path / "settings-reused.png"))
    assert not warnings, warnings


@pytest.mark.parametrize("language, elapsed_label, retry", [
    ("zh-CN", "已用", "一键安装"),
    ("en-US", "Elapsed", "Install"),
    ("pt-BR", "Tempo decorrido", "Instalar"),
])
def test_dependency_wait_displays_elapsed_time_and_clears_on_cancel(scene, monkeypatch, language, elapsed_label, retry):
    from threading import Event
    from test_dicom_tags import wait_until
    from voxplane.infrastructure import managed_ai
    from voxplane.ui.controller import ct_analysis_controller

    window, app, warnings = scene
    elapsed = 0
    stop, download = Event(), Event()

    def install(tool, cancel, report, **options):
        report("Installing locked dependencies")
        while not cancel.wait(.05) and not stop.is_set():
            if download.is_set():
                report("Downloading CT fast model 297")
                report(managed_ai.DownloadProgress(2**20, 4 * 2**20))
                download.clear()
        raise InterruptedError()

    monkeypatch.setattr(managed_ai, "install", install)
    monkeypatch.setattr(managed_ai, "status", lambda *a, **kw: "available")
    monkeypatch.setattr(ct_analysis_controller, "monotonic", lambda: elapsed)
    window.resize(1280, 720)
    app.languageController.selectLanguage(language)
    app.workspaceController.openSettings()
    select_category(window, "ai")
    click(window, find(window, "setting-services-aiEnabled"))
    button = find(window, "ctAiInstall_totalseg")
    analysis = app.ctAnalysisController
    try:
        click(window, button)
        label = find(window, "installStatus_totalseg")
        wait_until(lambda: analysis.activeTool and label.isVisible())
        assert elapsed_label not in label.property("text")
        elapsed = 754
        wait_until(lambda: elapsed_label + " 12:34" in label.property("text"))
        assert label.isVisible() and label.property("contentWidth") <= label.width() + 1
        assert find(window, "installProgress_totalseg").property("indeterminate")
        assert analysis.downloadPercent == -1 and button.isEnabled()
        elapsed = 4354
        assert analysis.preparationElapsed() == "1:12:34"
        download.set()
        wait_until(lambda: analysis.downloadPercent == 25 and "25%" in label.property("text"))
        assert elapsed_label not in label.property("text")
        click(window, button)
        wait_until(lambda: not analysis.activeTool)
        assert elapsed_label not in label.property("text")
        assert not analysis.preparationElapsed()
        assert button.property("text") == retry and button.isEnabled()
        assert not warnings, warnings
    finally:
        stop.set()


def test_fresh_install_allows_silent_dependencies_but_still_detects_stalls():
    from types import SimpleNamespace
    state = SimpleNamespace(activeTool="totalseg", downloadPercent=-1, statusMessage="installing")
    seconds = 0

    def advance():
        nonlocal seconds
        seconds += 60

    def wait():
        _wait_for_model(lambda: False, state, clock=lambda: seconds, pump=advance, fresh=True)

    with pytest.raises(AssertionError, match="installing"):
        wait()
    assert seconds == 1800
    state.downloadPercent = 65
    with pytest.raises(AssertionError, match="65%"):
        wait()
    assert seconds == 1920


@pytest.mark.parametrize("mode", ["progressing", "stalled", "endless"])
def test_real_install_wait_recognizes_progress_and_still_has_deadlines(mode):
    # Exercise minutes of download time without a network or sleeping.
    from types import SimpleNamespace
    state = SimpleNamespace(activeTool="totalseg", downloadPercent=0, statusMessage="starting")
    seconds = 0

    def advance():
        nonlocal seconds
        seconds += 45
        if mode != "stalled":
            state.statusMessage = f"{seconds / 100:.1f} MiB"
        if mode == "progressing" and seconds >= 360:
            state.activeTool = ""

    def wait():
        _wait_for_model(lambda: not state.activeTool, state, clock=lambda: seconds, pump=advance)

    if mode == "progressing":
        wait()
        assert seconds == 360
    else:
        with pytest.raises(AssertionError, match="totalseg"):
            wait()
        assert seconds == (135 if mode == "stalled" else 900)
