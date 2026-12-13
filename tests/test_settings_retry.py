"""Write failures retain the last saved value and retry only the intended edits."""
import json
from pathlib import Path

import pytest

from voxplane.settings import window_presets
from voxplane.ui.controller.settings_controller import SettingsController
from test_dicom_tags import qt_app
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find
from test_settings_redesign import find_any


@pytest.mark.parametrize("locale", ["zh-CN", "en-US", "pt-BR"])
def test_failure_visible_across_pages_then_retry_and_restart(sidebar_scene, locale, tmp_path):
    window, app, _, warnings = sidebar_scene
    app.languageController.selectLanguage(locale)
    settings = app.settingsController
    app.workspaceController.openSettings()
    settings.selectCategory("privacy")
    field = find(window, "privacyHideIdentity")
    path = settings._path
    settings._path = tmp_path  # An existing directory cannot be atomically replaced by a file.
    initial = field.property("checked")
    click(window, field)
    assert settings.savePending and settings.messageIsError
    assert field.property("checked") == initial
    assert find(window, "settingsUnsavedMessage").property("text")
    assert window.grabWindow().save(str(tmp_path / "unsaved.png"))
    click(window, find(window, "retrySettingsSave"))
    assert settings.savePending and settings.messageIsError
    settings.selectCategory("colormap")
    settings._path = path
    click(window, find(window, "colorMap-gray-hotIron"))
    assert settings.savePending
    before = SettingsController(path=path)
    assert before.section("colormap")["gray"] == "hotIron"
    assert before.section("privacy")["hideIdentity"] == initial
    click(window, find(window, "retrySettingsSave"))
    assert not settings.savePending and not settings.messageIsError
    assert not find_any(window, "settingsUnsaved").isVisible()
    restored = SettingsController(path=path)
    assert restored.section("privacy")["hideIdentity"] != initial
    assert restored.section("colormap")["gray"] == "hotIron"
    settings.selectCategory("privacy")
    assert find(window, "privacyHideIdentity").property("checked") != initial
    assert not warnings, warnings


def test_newest_value_and_other_edits_survive_retry_or_discard(qt_app, tmp_path):
    path = tmp_path / "display-settings.json"
    settings = SettingsController(path=path)
    emitted = []
    settings.colorMapDefaultsChanged.connect(emitted.append)
    settings._path = tmp_path
    assert not settings.setValue("colormap", "pet", "cardiac")
    assert not settings.setValue("colormap", "pet", "hotIron")
    assert not settings.setValue("measurement", "decimalPlaces", 3)
    assert not emitted
    settings._path = path
    assert settings.setValue("colormap", "gray", "hotMetal")
    assert settings.retrySave()
    assert emitted == [{"gray": "hotMetal"}, {"pet": "hotIron"}]
    assert not settings.savePending and SettingsController(path=path).values == settings.values
    assert settings.section("measurement")["decimalPlaces"] == 3
    settings._path = tmp_path
    assert not settings.setValue("measurement", "decimalPlaces", 1)
    settings.discardPending()
    assert not settings.savePending and settings.retrySave()
    assert settings.section("measurement")["decimalPlaces"] == 3
    assert not settings.setValue("colormap", "fusion", "cardiac")
    settings._path = path
    assert settings.resetSection("colormap") and not settings.savePending
    assert settings.retrySave() and settings.section("colormap")["fusion"] == "hotIron"


def test_preset_retry_respects_external_revisions_and_existing_templates(qt_app, tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    settings = SettingsController(path=path)
    def denied(*_):
        raise PermissionError("Read only")

    with monkeypatch.context() as patch:
        patch.setattr(window_presets, "write_document", denied)
        assert not settings.saveWindowTemplate("", "Draft", 321, 67)
        assert settings.savePending and not settings.section("window")["custom"]
    assert settings.retrySave()
    saved = SettingsController(path=path).section("window")["custom"]
    assert [p["label"] for p in saved] == ["Draft"]
    with monkeypatch.context() as patch:
        patch.setattr(window_presets, "write_document", denied)
        assert not settings.deleteWindowTemplate(saved[0]["presetId"])
    window_path = Path(settings.windowPresetsPath)
    external = json.loads(window_path.read_text())
    external["presets"][0]["width"] = 2345
    window_path.write_text(json.dumps(external))
    assert not settings.retrySave() and settings.savePending
    assert settings.reloadWindowPresets()
    assert not settings.savePending and settings.retrySave()
    assert json.loads(window_path.read_text()) == external
    assert SettingsController(path=path).section("window")["custom"] == saved


def test_retry_pruned_favorites_does_not_repeat_successful_preset_write(qt_app, tmp_path):
    path = tmp_path / "settings.json"
    settings = SettingsController(path=path)
    assert settings.saveWindowTemplate("", "Custom", 111, 22)
    identifier = settings.section("window")["custom"][0]["presetId"]
    assert settings.setWindowTemplateFavorite(identifier, True)
    settings._path = tmp_path
    assert not settings.deleteWindowTemplate(identifier)
    assert settings.savePending and settings.section("window")["custom"] == []
    revision = Path(settings.windowPresetsPath).stat().st_mtime_ns
    settings._path = path
    assert settings.retrySave() and not settings.savePending
    assert Path(settings.windowPresetsPath).stat().st_mtime_ns == revision
    assert identifier not in path.read_text()
