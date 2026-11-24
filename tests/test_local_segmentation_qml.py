import os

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


def test_settings_keep_unavailable_device_visible_and_advanced_reachable(scene):
    window,app,warnings=scene
    app.settingsController.setValue("services", "aiEnabled", True)
    c=app.localSegmentationController
    app.settingsController.setValue('appearance','language','en-US')
    c._checked_config=c._configuration()
    c._environment={'model_ready':True,'devices':['cpu'],'organs':['liver'],'version':'2.19.0'}
    c._environment_state='ready'
    app.settingsController.setValue('services','segmentationDevice','gpu')
    app.workspaceController.openSettings();window.resize(1280,720)
    select_category(window,'ai');QTest.qWait(60)
    click(window,find(window,'autoSegAdvanced'))
    combo=find(window,'autoSegDevice')
    assert combo.property('currentText')=='CUDA · Unavailable'
    assert 'not tested' in c.compatibilityMessage
    flick = find(window, 'displaySettingsScroll').property('contentItem')
    flick.setProperty('contentY', flick.property('contentHeight') - flick.height())
    QTest.qWait(30)
    button=find(window,'autoSegChoosePython')
    assert button.property('text')=='Choose Python interpreter'
    from PySide6.QtCore import QPointF
    point=button.mapToScene(QPointF())
    assert point.x()>=0 and point.x()+button.width()<=window.width()
    assert not warnings,warnings


def test_environment_refresh_keeps_explicit_device_selected(scene):
    window,app,warnings=scene
    app.settingsController.setValue("services", "aiEnabled", True)
    c=app.localSegmentationController
    app.settingsController.setValue('services','segmentationDevice','mps')
    app.workspaceController.openSettings()
    select_category(window,'ai');QTest.qWait(60)
    click(window,find(window,'autoSegAdvanced'))
    combo=find(window,'autoSegDevice')
    assert combo.property('currentText').startswith('MPS')
    # A real background probe rebuilds the model and its display labels.
    c._checked_config=c._configuration()
    c._environment={'model_ready':True,'devices':['mps','cpu'],'organs':['liver'],'version':'2.18.0'}
    c._environment_state='ready';c.changed.emit();QTest.qWait(60)
    assert combo.property('currentText')=='MPS'
    assert app.settingsController.values['services']['segmentationDevice']=='mps'
    c.changed.emit();QTest.qWait(60)
    assert combo.property('currentText')=='MPS'
    app.settingsController.setValue('services','segmentationDevice','cpu')
    QTest.qWait(30)
    assert combo.property('currentText')=='CPU'
    app.settingsController.setValue('services','segmentationDevice','gpu')
    QTest.qWait(30)
    assert combo.property('currentText').startswith('CUDA · ')
    assert app.settingsController.values['services']['segmentationDevice']=='gpu'
    assert not warnings,warnings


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
            report("Installing locked dependencies")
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
    assert find(window, "installPurpose_totalseg").property("text") == "自动勾画 CT 器官和肾囊肿"
    assert not any(i.isVisible() and i.objectName() == "autoSegChoosePython" for i in descendants(window.contentItem()))
    click(window, find(window, "setting-services-aiEnabled"))
    assert install_button.isEnabled() and not analysis.root.exists()
    assert window.grabWindow().save(str(tmp_path / "settings-before.png"))
    try:
        click(window, install_button)
        wait_until(lambda: analysis.activeTool == "totalseg" and install_button.property("text") == "取消任务")
    finally:
        done.set()
    wait_until(lambda: not analysis.activeTool and not segmentation.busy, timeout=900000 if real else 5000)
    assert install_button.property("text") == "已安装" and not install_button.isEnabled(), analysis.statusMessage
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
        monkeypatch.setattr(managed_ai, "_download", lambda *a, **kw: pytest.fail("Unexpected download"))
    window.resize(1280, 720)
    app.languageController.selectLanguage("zh-CN")
    app.workspaceController.openSettings()
    select_category(window, "ai")
    click(window, find(window, "setting-services-aiEnabled"))
    click(window, find(window, "ctAiInstall_totalseg"))
    wait_until(lambda: not analysis.activeTool and not app.localSegmentationController.busy, timeout=120000)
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
