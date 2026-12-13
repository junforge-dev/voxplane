"""Task lookup, focus and view state in the real settings shell."""
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtTest import QTest

from test_dicom_tags import qt_app, wait_until
from test_input_settings_qml import reading_scene
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, find


def search_for(window, query, name):
    search = find(window, "settingsSearch")
    search.forceActiveFocus()
    search.setProperty("text", query)
    QTest.keyClick(window, Qt.Key_Return)
    item = find(window, name)
    wait_until(item.hasActiveFocus)
    scroll = find(window, "displaySettingsScroll")
    y = item.mapToItem(scroll, QPointF()).y()
    assert -1 <= y <= scroll.height() - item.height() + 1, (query, y, scroll.height())
    return item


@pytest.mark.parametrize("locale,theme,precision,anonymous", [
    ("zh-CN", "dark", "小数位", "匿名"),
    ("en-US", "graphite", "decimal places", "anonymous"),
    ("pt-BR", "light", "casas decimais", "anonimizar"),
])
@pytest.mark.parametrize("width,height", [(1000, 650), (1440, 900)])
def test_setting_task_navigation_restores_terms_and_position(sidebar_scene, locale, theme, precision, anonymous, width, height, tmp_path):
    window, app, _, warnings = sidebar_scene
    window.resize(width, height)
    settings = app.settingsController
    settings.setValue("appearance", "theme", theme)
    app.languageController.selectLanguage(locale)
    window, app, tab = reading_scene(sidebar_scene)
    workspace = app.workspaceController
    workspace.openSettings()
    feedback = find(window, "settingsFeedback")
    wait_until(lambda: feedback.width() > 0)
    assert feedback.property("displayedButtonCaption") == feedback.property("text")
    settings.setValue("layout", "settingsCollapsedGroups", ["measurement-cards", "export-screenshot"])
    search_for(window, precision, "setting-measurement-decimalPlaces")
    assert "measurement-cards" not in settings.values["layout"]["settingsCollapsedGroups"]
    search_for(window, anonymous, "viewportExportAnonymous")
    assert "export-screenshot" not in settings.values["layout"]["settingsCollapsedGroups"]
    click(window, find(window, "settingsCategory-report"))
    wait_until(lambda: find(window, "reportOption_anonymous").hasActiveFocus())
    search_for(window, "姓名", "privacyHideIdentity")
    pet = search_for(window, "PET", "colorMapModality-pet")
    assert pet.property("checked") and find(window, "colorMap-pet-cardiac").isVisible()
    search_for(window, "窗宽", "windowTemplateWidth")
    search_for(window, "WL", "windowTemplateCenter")
    search_for(window, "WW", "windowTemplateWidth")
    scroll = find(window, "displaySettingsScroll").property("contentItem")
    position = scroll.property("contentY")
    assert position > 0
    assert window.grabWindow().save(str(tmp_path / ("search-" + locale + ".png")))
    workspace.activateTabId(tab.tab_config.tab_id)
    find(window, "dicomPixelLayer")
    workspace.openSettings()
    assert find(window, "settingsSearch").property("text") == "WW"
    restored = find(window, "displaySettingsScroll").property("contentItem")
    wait_until(lambda: abs(restored.property("contentY") - position) <= 2)
    assert not warnings, warnings
