"""Exercise actual Qt controls and capture theme states for visual review."""
from copy import deepcopy
from dataclasses import replace
import os
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtQml import QQmlProperty

from voxplane.ui.theme_palette import palette_for
from voxplane.ui.controller.settings_controller import SettingsController
from voxplane.ui.dialogs.local_import_dialog import LocalImportDialog
from qt_contrast import contrast, edge_contrast
from qt_pointer import move_pointer
from test_dicom_tags import qt_app, wait_until
from test_series_sidebar import sidebar_scene
from test_tag_qml import click, descendants, find, settled_point
from test_workspace_persistence import draw_length


def capture(window, name, tmp_path):
    destination = Path(os.environ.get('THEME_REVIEW_OUTPUT', tmp_path))
    destination.mkdir(parents=True, exist_ok=True)
    image = window.grabWindow() if hasattr(window, 'grabWindow') else window.grab().toImage()
    assert not image.isNull()
    assert image.save(str(destination / (name + '.png')))


def test_follow_system_theme_updates_open_windows_and_preserves_selection(sidebar_scene, qt_app, tmp_path, monkeypatch):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    # Native small desktops collapse the series list. Select the fixture's
    # series without requiring a delegate that the compact sidebar omits.
    app.panelController.selectSeries(records[0].series_instance_uid)
    app.panelController.openSeriesView(records[0].series_instance_uid, '2d')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    view = ws.activeViewport
    wait_until(lambda: view._state.width > 100 and view._state.height > 100)
    draw_length(view)
    click(window, find(window, 'sidebarSettings'))
    click(window, find(window, 'settingsCategory-appearance'))
    system = find(window, 'themeChoice-system')
    state, measurements = deepcopy(view._state), deepcopy(view._measure_controller._measurements)
    hints = qt_app.styleHints()
    hints.unsetColorScheme()
    QTest.qWait(30)
    native = hints.colorScheme()
    fixed_choice = 'light' if native == Qt.ColorScheme.Dark else 'graphite'
    click(window, find(window, 'themeChoice-' + fixed_choice))
    click(window, system)
    expected = 'light' if native == Qt.ColorScheme.Light else 'dark'
    assert system.property('checked')
    wait_until(lambda: app.appearanceController.colors == palette_for(expected))
    inactive = find(window, 'themeChoice-light')
    wait_until(lambda: inactive.property('background').property('color') == inactive.property('normalColor'))
    capture(window, 'follow-system-selected', tmp_path)
    restored = SettingsController(path=app.settingsController._path)
    assert restored.values['appearance']['theme'] == 'system'
    dialog = LocalImportDialog(str(tmp_path))
    dialog.show()
    try:
        for scheme, theme in ((Qt.ColorScheme.Dark, 'dark'), (Qt.ColorScheme.Light, 'light')):
            if qt_app.platformName() not in ('cocoa', 'windows'):
                # Supply a platform notification on backends without a native override.
                monkeypatch.setattr(hints, 'colorScheme', lambda: scheme)
                hints.colorSchemeChanged.emit(scheme)
            else:
                # Exercise the native Qt notification without changing desktop preferences.
                hints.setColorScheme(scheme)
            palette = palette_for(theme)
            wait_until(lambda: qt_app.palette().color(QPalette.Window).name() == palette['panelBackground'])
            assert window.color().name() == palette['appBackground']
            assert palette['panelBackground'] in dialog.styleSheet()
            assert system.property('checked') and app.appearanceController.theme == 'system'
            assert view._state == state and view._measure_controller._measurements == measurements
    finally:
        dialog.close()
        dialog.deleteLater()
        hints.unsetColorScheme()
    click(window, find(window, 'themeChoice-graphite'))
    hints.colorSchemeChanged.emit(Qt.ColorScheme.Light)
    QTest.qWait(30)
    assert app.appearanceController.colors == palette_for('graphite')
    assert not warnings, warnings


def test_theme_switch_controls_dialogs_and_image_state(sidebar_scene, qt_app, tmp_path, monkeypatch):
    window, app, records, warnings = sidebar_scene
    desktop = app.windowManager._window_geometry['main'].client_area()
    window.resize(min(1280, desktop.width()), min(800, desktop.height()))
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'Theme review CT', '2d')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    view = ws.activeViewport
    image_tab = ws.activeTab
    find(window, "dicomPixelLayer")
    assert not window.grabWindow().isNull()
    wait_until(lambda: view._state.width > 100 and view._state.height > 100)
    draw_length(view)
    app.panelController.selectSeries(records[0].series_instance_uid)
    settled_point(find(window, "imageViewport-" + view.viewportId))
    initial_state = deepcopy(view._state)
    initial_size = window.size()
    initial_language = app.settingsController.values['appearance']['language']
    initial_measurements = deepcopy(view._measure_controller._measurements)
    click(window, find(window, 'sidebarSettings'))
    click(window, find(window, 'settingsCategory-appearance'))
    QTest.qWait(150)
    choices = [find(window, 'themeChoice-' + key) for key in ('dark', 'graphite', 'light', 'system')]
    assert len({round(item.mapToScene(QPointF()).y()) for item in choices}) == 1
    app.workspaceDocumentController._autosave.stop()
    app.workspaceDocumentController._dirty = False
    for theme in ('light', 'dark', 'graphite'):
        # Native dialogs can leave Cocoa's key window elsewhere after closing.
        # Re-enter the window before checking a hover state in the next theme.
        window.requestActivate()
        move_pointer(window, QPointF(2, 2).toPoint())
        QTest.qWait(30)
        button = find(window, 'themeChoice-' + theme)
        center = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
        move_pointer(window, center)
        wait_until(lambda: button.property('hovered'))
        capture(window, theme + '-hover', tmp_path)
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, center)
        assert button.property('down')
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, center)
        QTest.qWait(120)
        assert button.property('checked')
        assert app.appearanceController.theme == theme
        assert app.settingsController.values['appearance']['theme'] == theme
        palette = palette_for(theme)
        assert qt_app.palette().color(QPalette.Window).name() == palette['panelBackground']
        assert view._state == initial_state
        assert view._measure_controller._measurements == initial_measurements
        assert not app.workspaceDocumentController.dirty
        capture(window, theme + '-settings', tmp_path)
        dialog = LocalImportDialog(str(tmp_path))
        try:
            dialog.show(); wait_until(lambda: not dialog._loading)
            assert palette['panelBackground'] in dialog.styleSheet()
            assert dialog.open_button.isEnabled()
            capture(dialog, theme + '-import', tmp_path)
            QTest.mouseClick(dialog.cancel_button, Qt.LeftButton)
            assert not dialog.isVisible()
        finally:
            dialog.close(); dialog.deleteLater()
        # QML dialog uses the same source as QWidget dialogs.
        click(window, find(window, 'sidebarExport'))
        popup = window.findChild(QObject, 'exportDialog')
        assert popup.property('visible')
        assert popup.property('background').property('color').name() == palette['panelBackgroundStrong']
        capture(window, theme + '-export', tmp_path)
        click(window, find(window, 'exportDialogClose'))
        assert not app.seriesExportController.dialogOpen
    restored = SettingsController(path=app.settingsController._path)
    assert restored.values['appearance']['theme'] == 'graphite'
    from test_window_sizing import fit_desktop
    with monkeypatch.context() as small_desktop:
        fit_desktop(window, app, small_desktop, (1000, 640))
        capture(window, 'graphite-compact-settings', tmp_path)
        assert find(window, 'themeChoice-light').isVisible()
        app.languageController.selectLanguage('en-US')
        QTest.qWait(80)
        capture(window, 'graphite-compact-english', tmp_path)
    # The compact-desktop exercise changes the window's available-size state,
    # not only the monkeypatched provider. Restore that state and the language
    # before comparing the original viewport geometry after theme changes.
    app.languageController.selectLanguage(initial_language)
    app.windowManager._window_geometry['main'].fit()
    window.resize(initial_size)
    click(window, find(window, 'workspaceTab-' + image_tab.tab_config.tab_id))
    canvas = find(window, 'imageViewport-' + view.viewportId)
    settled_point(canvas)
    assert ws.activeViewport is view
    # Theme changes above preserve the entire state. This separate exercise
    # deliberately resizes the desktop/window: canvas dimensions must match
    # the actual layout, while all image, transform and measurement data stay.
    assert (view._state.width, view._state.height) == (canvas.width(), canvas.height())
    assert replace(view._state, width=initial_state.width, height=initial_state.height) == initial_state
    assert view._measure_controller._measurements == initial_measurements
    click(window, find(window, 'primaryTool-measure'))
    border = find(window, 'viewportSelectionBorder')
    assert QQmlProperty(border, 'border.color').read().name() == palette_for('graphite')['viewportActiveBorder']
    assert QQmlProperty(border, 'border.width').read() == 2
    # After the unchanged-image assertions, make room for the real sidebar
    # label whose theme colour is being checked on a compact desktop.
    app.settingsController.setValue('layout', 'rightPanelCollapsed', True)
    count = find(window, 'seriesCount-' + records[0].series_instance_uid)
    assert count.property('color').name() == palette_for('graphite')['textSecondary']
    capture(window, 'graphite-viewer', tmp_path)
    assert not warnings, warnings


def test_manual_figure_repaints_on_live_theme_switch(sidebar_scene, tmp_path):
    window, app, records, warnings = sidebar_scene
    window.resize(1280, 800)
    ws = app.workspaceController
    ws.openManual('voi')
    figure = find(window, 'voiManualFigure')
    reading = find(window, 'manualReadingArea')
    QTest.qWait(150)
    # Position the diagram in the reading area to inspect its actual pixels.
    position = figure.mapToItem(reading, QPointF(0, 0))
    reading.setProperty('contentY', max(0, reading.property('contentY') + position.y() - 60))
    for theme in ('light', 'dark', 'graphite'):
        app.settingsController.setValue('appearance', 'theme', theme)
        QTest.qWait(120)
        image = window.grabWindow()
        point = figure.mapToScene(QPointF(4, 4))
        scale = image.width() / window.width()
        assert image.pixelColor(round(point.x()*scale), round(point.y()*scale)).name() == palette_for(theme)['diagramBackground']
        capture(window, theme + '-manual', tmp_path)
    assert not warnings, warnings


def test_selection_is_visible_in_text_fields_and_native_dialogs(sidebar_scene, qt_app, tmp_path):
    window, app, _, warnings = sidebar_scene
    field = find(window, 'sidebarPatientSearch')
    field.setProperty('text', 'CT 123')
    field.select(3, 6)
    dialog = LocalImportDialog(str(tmp_path))
    dialog.show()
    try:
        for theme in ('graphite', 'light', 'dark'):
            app.settingsController.setValue('appearance', 'theme', theme)
            QTest.qWait(120)
            assert field.property('selectedText') == '123'
            palette = dialog.path_edit.palette()
            for background, highlight, text in (
                (field.property('background').property('color'), field.property('selectionColor'),
                 field.property('selectedTextColor')),
                (palette.color(QPalette.Base), palette.color(QPalette.Highlight),
                 palette.color(QPalette.HighlightedText)),
            ):
                assert contrast(background, highlight) >= 3, (theme, background, highlight)
                assert contrast(text, highlight) >= 4.5, (theme, text, highlight)
    finally:
        dialog.close()
        dialog.deleteLater()
    assert not warnings, warnings


def test_mip_axes_and_values_are_readable_in_enabled_and_disabled_states(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'CT', 'mpr')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    click(window, find(window, 'primaryTool-mip'))
    toggle = find(window, 'mipEnabledSwitch')
    for enabled in (True, False):
        if toggle.property('checked') != enabled:
            click(window, toggle)
        assert ws.activeTab.toolController.mprProjectionEnabled == enabled
        for theme in ('light', 'graphite', 'dark'):
            app.settingsController.setValue('appearance', 'theme', theme)
            QTest.qWait(120)
            panel = QColor(palette_for(theme)['panelBackgroundSoft'])
            for axis in ('axial', 'coronal', 'sagittal'):
                field = find(window, 'mipThicknessInput-' + axis)
                row = field.parentItem().parentItem()
                title = next(child for child in row.childItems() if child.property('text'))
                assert field.isEnabled() == enabled
                for item, surface in ((field, field.parentItem().property('color')), (title, panel)):
                    ink = item.property('color')
                    opacity = ink.alphaF()
                    ancestor = item
                    while ancestor:
                        opacity *= ancestor.opacity()
                        ancestor = ancestor.parentItem()
                    effective = QColor.fromRgbF(*(a * opacity + b * (1 - opacity)
                                                  for a, b in zip(ink.getRgbF()[:3], surface.getRgbF()[:3])))
                    assert contrast(effective, surface) >= (4.5 if enabled else 3), (theme, axis, enabled)
    assert not warnings, warnings


def test_live_theme_change_preserves_mip_draft_and_selection(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'CT', 'mpr')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    click(window, find(window, 'primaryTool-mip'))
    tools = ws.activeTab.toolController
    if not tools.mprProjectionEnabled:
        click(window, find(window, 'mipEnabledSwitch'))
    original = tools.mprThicknesses['axial']
    field = find(window, 'mipThicknessInput-axial')
    field.forceActiveFocus(Qt.TabFocusReason)
    field.selectAll()
    QTest.keyClick(window, Qt.Key_6)
    QTest.keyClick(window, Qt.Key_7)
    field.select(1, 2)
    assert field.property('text') == '67'
    for theme in ('light', 'graphite', 'dark'):
        app.settingsController.setValue('appearance', 'theme', theme)
        QTest.qWait(120)
        current = find(window, 'mipThicknessInput-axial')
        assert current.hasActiveFocus()
        assert current.property('selectedText') == '7'
        assert current.property('text') == '67'
        assert tools.mprThicknesses['axial'] == original
    QTest.keyClick(window, Qt.Key_Return)
    assert tools.mprThicknesses['axial'] == 67
    assert not warnings, warnings


def test_light_theme_empty_cell_hint_is_visible_on_the_image_canvas(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    app.settingsController.setValue('appearance', 'theme', 'light')
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'CT', '2d')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    ws.activeTab.twoDLayout.setLayout('1x2')
    canvas = find(window, 'viewportFrame-empty').parentItem()
    hint = next(item for item in canvas.childItems() if item.isVisible() and item.property('text'))
    assert contrast(hint.property('color'), hint.parentItem().property('color')) >= 4.5
    assert not warnings, warnings


def test_keyboard_focus_is_visible_inside_a_light_primary_button(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    app.settingsController.setValue('appearance', 'theme', 'light')
    app.panelController.selectSeries(records[0].series_instance_uid)
    primary = find(window, 'homeOpenSelected')
    primary.forceActiveFocus(Qt.TabFocusReason)
    QTest.qWait(150)
    assert primary.property('visualFocus')
    assert edge_contrast(window, primary) >= 3
    assert not warnings, warnings


def test_keyboard_highlight_distinguishes_next_option_from_current_choice(sidebar_scene):
    window, app, _, warnings = sidebar_scene
    app.settingsController.setValue('appearance', 'theme', 'light')
    click(window, find(window, 'sidebarSettings'))
    click(window, find(window, 'settingsCategory-appearance'))
    combo = find(window, 'interfaceSize')
    click(window, combo)
    QTest.keyClick(window, Qt.Key_Down)
    QTest.qWait(120)
    assert combo.property('highlightedIndex') != combo.property('currentIndex')
    option = next(item for item in descendants(window.contentItem()) if item.isVisible()
                  and item.property('highlighted') and item.property('index') == combo.property('highlightedIndex'))
    assert edge_contrast(window, option) >= 3
    QTest.keyClick(window, Qt.Key_Escape)
    assert not warnings, warnings


def test_slice_slider_has_visible_track_fill_and_keyboard_focus(sidebar_scene):
    window, app, records, warnings = sidebar_scene
    ws = app.workspaceController
    ws.createTab(records[0].series_instance_uid, 'CT', '2d')
    wait_until(lambda: ws.activeLoadState.status == 'ready')
    slider = find(window, 'sliceControl')
    slider.forceActiveFocus(Qt.TabFocusReason)
    for theme in ('light', 'dark', 'graphite'):
        app.settingsController.setValue('appearance', 'theme', theme)
        QTest.qWait(120)
        assert slider.hasActiveFocus()
        track = slider.property('background')
        fill = track.childItems()[0]
        assert contrast(track.property('color'), palette_for(theme)['panelBackground']) >= 3
        assert contrast(track.property('color'), fill.property('color')) >= 3
    assert not warnings, warnings


def test_switching_theme_does_not_flash_inverted_button_text(sidebar_scene):
    window, app, _, warnings = sidebar_scene
    button = find(window, 'sidebarCtBatch')
    caption = next(c for c in descendants(button) if c.isVisible() and c.property('text'))
    QTest.qWait(150)
    for theme in ('light', 'graphite', 'light', 'dark'):
        app.settingsController.setValue('appearance', 'theme', theme)
        for ms in (4, 24, 32, 55):
            QTest.qWait(ms)
            background = button.property('background').property('color')
            assert contrast(caption.property('color'), background) >= 4.5, (theme, ms)
    assert not warnings, warnings


def test_theme_choice_has_one_non_color_selection_mark(sidebar_scene):
    window, app, _, warnings = sidebar_scene
    click(window, find(window, 'sidebarSettings'))
    click(window, find(window, 'settingsCategory-appearance'))
    keys = ('dark', 'graphite', 'light', 'system')
    choices = {key: find(window, 'themeChoice-' + key) for key in keys}
    for theme in keys:
        app.settingsController.setValue('appearance', 'theme', theme)
        QTest.qWait(120)
        marked = [key for key, choice in choices.items() if any(
            i.isVisible() and i.property('iconName') == 'check' for i in descendants(choice))]
        assert marked == [theme]
    assert not warnings, warnings


def _picker_directory(tmp_path):
    # The picker watches its directory. Keep theme saves in the parent so
    # they cannot trigger a rescan during a visual comparison.
    images = tmp_path / "images"
    images.mkdir()
    (images / "slice.dcm").touch()
    return str(images)


def test_native_import_selection_has_a_visible_edge_when_path_has_focus(sidebar_scene, tmp_path):
    _, app, _, warnings = sidebar_scene
    dialog = LocalImportDialog(_picker_directory(tmp_path))
    dialog.show()
    try:
        table = dialog.view
        wait_until(lambda: not dialog._loading and table.model().rowCount() > 0)
        table.selectRow(0)
        dialog.path_edit.setFocus()
        for theme in ('dark', 'graphite', 'light'):
            app.settingsController.setValue('appearance', 'theme', theme)
            QTest.qWait(80)
            assert table.selectionModel().isRowSelected(0)
            rect = table.visualRect(table.model().index(0, 0))
            frame = table.viewport().grab().toImage()
            scale = frame.devicePixelRatio()
            x, y = round(rect.left() * scale), round(rect.center().y() * scale)
            surface = palette_for(theme)['controlBackground']
            assert max(contrast(frame.pixelColor(x + dx, y), surface)
                       for dx in range(round(3 * scale))) >= 3, theme
    finally:
        dialog.close()
        dialog.deleteLater()
    assert not warnings, warnings


def test_settings_captions_use_contrast_from_the_preview_not_the_page(sidebar_scene):
    window, app, _, warnings = sidebar_scene
    app.settingsController.setValue('appearance', 'theme', 'light')
    click(window, find(window, 'sidebarSettings'))
    canvas = QColor(palette_for('light')['canvasBackground'])
    for category in ('crosshair', 'measurement'):
        app.settingsController.selectCategory(category)
        find(window, 'crosshairPreview-axial' if category == 'crosshair' else 'measurementStylePreview')
        preview = find(window, 'settingsPreviewColumn')
        labels = [item for item in descendants(preview)
                  if item.isVisible() and item.property('text') and item.parentItem().property('color') == canvas]
        assert labels
        for label in labels:
            assert contrast(label.property('color'), canvas) >= 4.5, label.property('text')
    assert not warnings, warnings


def test_native_dialog_actions_show_keyboard_focus_without_moving(sidebar_scene, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    from voxplane.ui.dialogs.workspace_exit_dialog import WorkspaceExitDialog

    _, app, _, warnings = sidebar_scene
    picker = LocalImportDialog(_picker_directory(tmp_path), favorites=app.panelController.favoriteDirectories)
    exit_dialog = WorkspaceExitDialog(app.appearanceController)
    for dialog, cancel, actions in [
        (picker, picker.cancel_button, (picker.open_button, picker.manage_favorites)),
        (exit_dialog, exit_dialog.button(QMessageBox.Cancel), (exit_dialog.button(QMessageBox.Save),)),
    ]:
        dialog.show()
        try:
            wait_until(lambda: all(x.isVisible() and x.isEnabled() for x in actions))
            for theme in ('dark', 'graphite', 'light'):
                app.settingsController.setValue('appearance', 'theme', theme)
                for button in actions:
                    cancel.setFocus(Qt.TabFocusReason)
                    QTest.qWait(60)
                    before = button.grab().toImage()
                    rect = button.geometry()
                    button.setFocus(Qt.TabFocusReason)
                    QTest.qWait(60)
                    assert dialog.focusWidget() is button
                    assert rect == button.geometry()
                    after = button.grab().toImage()
                    y = after.height() // 2
                    delta = max(contrast(before.pixelColor(x, y), after.pixelColor(x, y))
                                for x in range(round(4 * after.devicePixelRatio())))
                    assert delta >= 3, (theme, button.objectName(), delta)
        finally:
            dialog.close()
            dialog.deleteLater()
    assert not warnings, warnings


def test_manual_context_menu_matches_each_theme(sidebar_scene):
    window, app, _, warnings = sidebar_scene
    app.workspaceController.openManual('voi')
    title = find(window, 'manualChapterTitle')
    for theme in ('graphite', 'light', 'dark'):
        app.settingsController.setValue('appearance', 'theme', theme)
        QTest.qWait(150)
        title.select(0, 2)
        point = title.mapToScene(QPointF(40, title.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, point)
        QTest.qWait(120)
        QTest.keyClick(window, Qt.Key_Down)
        QTest.qWait(90)
        try:
            actions = [find(window, name) for name in ('selectionCopy', 'selectionAll')]
            frame = window.grabWindow()
            for option in actions:
                label = option.property('contentItem')
                assert option.isEnabled()
                pos = option.mapToScene(QPointF(option.width() - 12, option.height() / 2))
                surface = frame.pixelColor((pos * frame.devicePixelRatio()).toPoint())
                assert contrast(label.property('color'), surface) >= 4.5, (theme, option.property('text'))
        finally:
            QTest.keyClick(window, Qt.Key_Escape)
            QTest.qWait(100)
        assert title.property('selectedText') == title.property('text')[:2]
    assert not warnings, warnings
