"""PACS keyboard workflows and the names/colors presented by the rendered UI."""
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QAccessibleActionInterface
from PySide6.QtTest import QTest
import pytest

from test_dicom_tags import qt_app, wait_until
from test_pacs import pacs_server, STUDY, SERIES, element
from test_pacs_qml import scene
from test_tag_qml import find, click, descendants


@pytest.fixture(autouse=True)
def all_controls_keyboard_navigation(qt_app):
    hints = qt_app.styleHints()
    previous = hints.tabFocusBehavior()
    hints.setTabFocusBehavior(Qt.TabFocusAllControls)
    try:
        yield
    finally:
        hints.setTabFocusBehavior(previous)


def query_studies(window, app, server, count=1):
    if count > 1 and len(server.study_rows) == 1:
        server.study_rows = [
            {**server.study_rows[0], "0020000D": element("UI", STUDY + f".{i}"),
             "00081030": element("LO", f"Synthetic study {i}")}
            for i in range(count)
        ]
    pacs = app.pacsController
    assert pacs.saveProfile({"name": "Synthetic PACS", "url": server.url})
    app.workspaceController.openPacs()
    click(window, find(window, "pacsQueryStudies"))
    wait_until(lambda: not pacs.busy and len(pacs.studies) == count)
    find(window, "pacsQueryStudies").forceActiveFocus(Qt.TabFocusReason)
    QTest.keyClick(window, Qt.Key_Tab)
    QTest.qWait(50)
    return pacs


def test_same_number_from_two_issuers_is_distinguishable_in_the_list_and_by_voice(scene, pacs_server):
    window, app, warnings = scene
    window.resize(1000, 600)
    template = pacs_server.study_rows[0]
    pacs_server.study_rows = [
        {**template, "0020000D": element("UI", f"{STUDY}.{i}"),
         "00100021": element("LO", f"R&D <lab> {i}"),
         "00100024": element("SQ", {
             "00400032": element("UT", f"2.25.98765{i}"), "00400033": element("CS", "ISO")})}
        for i in (1, 2)
    ]
    query_studies(window, app, pacs_server, count=2)
    for i in (1, 2):
        uid = f"{STUDY}.{i}"
        row = find(window, "pacsStudy-" + uid)
        name = QAccessible.queryAccessibleInterface(row).text(QAccessible.Name)
        assert "PACS-DEMO" in name and f"R&D <lab> {i}" in name and f"ISO 2.25.98765{i}" in name
        issuer = find(window, "pacsIssuer-" + uid)
        assert issuer.property("text") in name and not issuer.property("truncated")
        assert issuer.property("paintedWidth") <= issuer.width() + 1
    assert not warnings, warnings


def test_patient_conflict_stays_in_browser_until_a_corrected_search(scene, pacs_server):
    from voxplane.i18n import message

    window, app, warnings = scene
    pacs_server.study_rows[0]["00100020"] = element("LO", "OTHER-RECORD")
    pacs = query_studies(window, app, pacs_server)

    def select_and_import():
        wait_until(lambda: not pacs.busy and len(pacs.studies) == 1)
        click(window, find(window, "pacsStudy-" + STUDY))
        wait_until(lambda: not pacs.busy and len(pacs.series) == 1)
        click(window, find(window, "pacsSeries-" + SERIES))
        assert pacs.selectedCount == 1
        click(window, find(window, "pacsImportSelected"))
        wait_until(lambda: not pacs.busy, 15000)

    select_and_import()
    assert pacs.isError and app.workspaceController.activeTabType == "pacs"
    notice = find(window, "pacsBrowserMessage")
    assert notice.property("text") == str(message("pacs.patientConflict"))
    assert "OTHER-RECORD" not in notice.property("text") and "PACS-DEMO" not in notice.property("text")
    assert not app.panelController.seriesItems and not app._series_catalog.get_series(SERIES)
    assert not list(pacs._import_root.glob("*"))
    pacs_server.study_rows[0]["00100020"] = element("LO", "PACS-DEMO")
    click(window, find(window, "pacsQueryStudies"))
    select_and_import()
    wait_until(lambda: app.workspaceController.activeTabType == "2d")
    assert not pacs.isError and app.panelController.activeSeriesUid == SERIES
    assert app._series_catalog.get_series(SERIES).dicom_file_count == 3
    assert not warnings, warnings


@pytest.mark.parametrize("activation", [Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space])
def test_tab_study_activation_continues_to_series(scene, pacs_server, activation):
    window, app, warnings = scene
    pacs = query_studies(window, app, pacs_server)
    assert window.activeFocusItem().objectName() == "pacsStudy-" + STUDY
    QTest.keyClick(window, activation)
    wait_until(lambda: not pacs.busy and len(pacs.series) == 1)
    assert pacs.selectedStudyUid == STUDY
    assert find(window, "pacsStudy-" + STUDY).property("checked")
    QTest.keyClick(window, Qt.Key_Tab)
    assert window.activeFocusItem().objectName() == "pacsSelectAll"
    QTest.keyClick(window, Qt.Key_Tab)
    assert window.activeFocusItem().objectName() == "pacsSeries-" + SERIES
    QTest.keyClick(window, Qt.Key_Space)
    assert pacs.selectedCount == 1
    QTest.keyClick(window, Qt.Key_Tab)
    assert window.activeFocusItem().objectName() == "pacsImportSelected"
    assert not warnings, warnings


def test_keyboard_study_navigation_scrolls_and_keeps_one_tab_stop(scene, pacs_server, tmp_path):
    window, app, warnings = scene
    window.resize(1000, 600)
    pacs = query_studies(window, app, pacs_server, count=20)
    assert window.activeFocusItem().objectName() == "pacsStudy-" + STUDY + ".0"
    QTest.keyClick(window, Qt.Key_End)
    QTest.qWait(80)
    row = window.activeFocusItem()
    assert row.objectName() == "pacsStudy-" + STUDY + ".19"
    view = find(window, "pacsStudiesList")
    top = row.mapToItem(view, QPointF()).y()
    assert 0 <= top and top + row.height() <= view.height() + 1
    assert view.property("contentY") > 0
    assert row.property("visualFocus")
    assert window.grabWindow().save(str(tmp_path / "pacs-study-keyboard-end.png"))
    QTest.keyClick(window, Qt.Key_Up)
    QTest.keyClick(window, Qt.Key_Return)
    wait_until(lambda: not pacs.busy and len(pacs.series) == 1)
    assert pacs.selectedStudyUid == STUDY + ".18"
    QTest.keyClick(window, Qt.Key_Down)
    assert window.activeFocusItem().objectName() == "pacsStudy-" + STUDY + ".19"
    QTest.keyClick(window, Qt.Key_Tab)
    assert window.activeFocusItem().objectName() == "pacsSelectAll"
    QTest.keyClick(window, Qt.Key_Backtab)
    assert window.activeFocusItem().objectName() == "pacsStudy-" + STUDY + ".19"
    QTest.keyClick(window, Qt.Key_Home)
    assert window.activeFocusItem().objectName() == "pacsStudy-" + STUDY + ".0"
    assert not warnings, warnings


def test_study_accessible_press_and_pointer_share_selection_and_busy_guard(scene, pacs_server):
    window, app, warnings = scene
    pacs = query_studies(window, app, pacs_server, count=2)
    first = find(window, "pacsStudy-" + STUDY + ".0")
    second = find(window, "pacsStudy-" + STUDY + ".1")
    accessible = QAccessible.queryAccessibleInterface(first)
    assert accessible is not None
    name = accessible.text(QAccessible.Name)
    assert "DEMO PATIENT" in name and "PACS-DEMO" in name and "Synthetic study 0" in name
    assert QAccessibleActionInterface.pressAction() in accessible.actionInterface().actionNames()
    pacs_server.delay = True
    accessible.actionInterface().doAction(QAccessibleActionInterface.pressAction())
    wait_until(lambda: pacs.busy and pacs_server.entered.is_set())
    assert pacs.selectedStudyUid == STUDY + ".0"
    assert QAccessible.queryAccessibleInterface(second).state().disabled
    click(window, second)
    assert pacs.selectedStudyUid == STUDY + ".0"
    pacs_server.release.set()
    wait_until(lambda: not pacs.busy)
    pacs_server.delay = False
    click(window, second)
    wait_until(lambda: not pacs.busy and len(pacs.series) == 1)
    assert pacs.selectedStudyUid == STUDY + ".1"
    assert not warnings, warnings


def contrast(foreground, background):
    def luminance(color):
        values = [getattr(color, channel)() for channel in ("redF", "greenF", "blueF")]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
        return sum(v * weight for v, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    a, b = sorted((luminance(foreground), luminance(background)))
    return (b + 0.05) / (a + 0.05)


def verify_primary_render(window, button, palette, tmp_path):
    label = next(item for item in descendants(button)
                 if item.property("text") == button.property("text") and item.property("color") is not None)
    center = button.mapToScene(button.boundingRect().center()).toPoint()
    for state, token in (("normal", "primaryButtonBackground"), ("hover", "primaryButtonHover"),
                         ("pressed", "primaryButtonPressed"), ("disabled", "primaryButtonDisabled")):
        QTest.mouseMove(window, QPoint(1, 1))
        if state in ("hover", "pressed"):
            QTest.mouseMove(window, center)
        if state == "pressed":
            QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, center)
        if state == "disabled":
            button.setProperty("enabled", False)
        # The first animation tick can arrive late on a busy render thread.
        # Sample the final palette and rendered pixels together.
        surface = button.property("background")
        text_token = "textDisabled" if state == "disabled" else "textOnPrimary"
        wait_until(lambda: surface.property("color").name() == palette[token]
                   and label.property("color").name() == palette[text_token], timeout=1000)
        background = surface.property("color")
        foreground = label.property("color")
        assert background.name() == palette[token], (button.objectName(), state, background.name())
        assert foreground.name() == palette[text_token]
        if state != "disabled":
            assert contrast(foreground, background) >= 4.5
        image = window.grabWindow()
        sample = button.mapToScene(QPointF(6, button.height() / 2))
        pixel = image.pixelColor(round(sample.x() * image.devicePixelRatio()),
                                 round(sample.y() * image.devicePixelRatio()))
        assert pixel.name() == background.name(), (state, pixel.name(), background.name())
        assert image.save(str(tmp_path / f"{button.objectName()}-{state}.png"))
        if state == "pressed":
            QTest.mouseMove(window, QPoint(1, 1))
            QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, QPoint(1, 1))
        if state == "disabled":
            button.setProperty("enabled", True)


@pytest.mark.parametrize("theme", ["dark", "light", "graphite"])
def test_pacs_primary_actions_render_legible_shared_states(scene, pacs_server, tmp_path, theme):
    window, app, warnings = scene
    app.settingsController.setValue("appearance", "theme", theme)
    app.workspaceController.openPacs()
    verify_primary_render(window, find(window, "pacsConfigureEmpty"), app.appearanceController.colors, tmp_path)
    pacs = query_studies(window, app, pacs_server)
    QTest.keyClick(window, Qt.Key_Return)
    wait_until(lambda: not pacs.busy and len(pacs.series) == 1)
    click(window, find(window, "pacsSelectAll"))
    for name in ("pacsQueryStudies", "pacsImportSelected"):
        verify_primary_render(window, find(window, name), app.appearanceController.colors, tmp_path)
    assert not warnings, warnings


def test_profile_names_follow_visible_labels_and_language(scene, tmp_path):
    from PySide6.QtQml import QQmlEngine
    window, app, warnings = scene
    app.languageController.attach_engine(QQmlEngine.contextForObject(window).engine())
    app.workspaceController.openDataSources()
    click(window, find(window, "pacsAddProfile"))
    auth = find(window, "pacsProfileAuth")
    auth.setProperty("currentIndex", 1)
    expected = {
        "en-US": ["Connection name", "DICOMweb base URL", "Authentication", "Username", "Password", "Network timeout (seconds)"],
        "zh-CN": ["配置名称", "DICOMweb 根地址", "认证方式", "用户名", "密码", "网络超时（秒）"],
    }
    names = ["pacsProfileName", "pacsProfileUrl", "pacsProfileAuth", "pacsProfileUsername", "pacsProfileSecret", "pacsProfileTimeout"]
    for locale, labels in expected.items():
        app.languageController.selectLanguage(locale)
        auth.setProperty("currentIndex", 1)
        QTest.qWait(100)
        for object_name, label in zip(names, labels):
            accessible = QAccessible.queryAccessibleInterface(find(window, object_name))
            assert accessible.text(QAccessible.Name) == label
        assert window.grabWindow().save(str(tmp_path / f"pacs-profile-{locale}.png"))
        auth.setProperty("currentIndex", 2)
        secret = QAccessible.queryAccessibleInterface(find(window, "pacsProfileSecret"))
        assert secret.text(QAccessible.Name) == ("Access token" if locale == "en-US" else "访问令牌")
        auth.setProperty("currentIndex", 1)
    assert not warnings, warnings


def test_paging_arrows_explain_which_list_they_change(scene, pacs_server):
    window, app, warnings = scene
    app.languageController.selectLanguage('en-US')
    query_studies(window, app, pacs_server)
    for group, target in [('Study', 'studies'), ('Series', 'series')]:
        for direction in ('Previous', 'Next'):
            button = find(window, 'pacs' + group + direction)
            label = direction + ' page of ' + target
            assert button.property('hintText') == label
            assert QAccessible.queryAccessibleInterface(button).text(QAccessible.Name) == label
    assert not warnings, warnings


def test_query_filter_accessible_names_match_visible_captions(scene, pacs_server):
    window, app, warnings = scene
    app.languageController.selectLanguage("en-US")
    window.resize(1400, 1000)
    assert app.pacsController.saveProfile({"name": "Local", "url": pacs_server.url})
    app.workspaceController.openPacs()
    click(window, find(window, "pacsMoreFilters"))
    expected = {
        "pacsProfileChoice": "Connection",
        "pacsPatientName": "Patient name",
        "pacsPatientId": "Patient ID",
        "pacsAccession": "Accession number",
        "pacsDateFrom": "Start date (optional)",
        "pacsDateTo": "End date (optional)",
        "pacsModality": "Modality",
        "pacsPageSize": "Results per page",
        "pacsStudyUid": "Study UID",
        "pacsStudyDescription": "Study description",
    }
    for name, caption in expected.items():
        accessible = QAccessible.queryAccessibleInterface(find(window, name))
        assert accessible.text(QAccessible.Name) == caption, name
    assert not warnings, warnings
