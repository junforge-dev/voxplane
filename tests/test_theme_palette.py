"""Guard the shared palette boundary, packaging and standalone QML fallback."""
import json
from pathlib import Path
import runpy
import re

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # Register Qt Quick before creating/destroying engines.
from shiboken6 import delete

from voxplane.ui.theme_palette import palette_for
from qt_contrast import contrast
from test_dicom_tags import qt_app

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / 'src/voxplane/qml/theme'


def test_theme_source_is_valid_complete_and_generated_assets_are_current():
    data = json.loads((THEME / 'palettes.json').read_text())
    for theme in data['themes']:
        palette = palette_for(theme)
        assert all(QColor(value).isValid() for value in palette.values())
        assert all(palette[key] == value for key, value in data['imaging'].items())
        assert palette.keys() == palette_for('dark').keys()
    assert palette_for('unknown') == palette_for('dark')
    changed = palette_for('light'); changed['textPrimary'] = 'red'
    assert palette_for('light')['textPrimary'] != 'red'
    generator = runpy.run_path(str(ROOT / 'scripts/generate_theme_data.py'))
    assert (THEME / 'PaletteData.js').read_text() == generator['generated_text'](THEME / 'palettes.json')
    assets = {Path(source).resolve() for source, _ in runpy.run_path(str(ROOT / 'packaging/hooks/hook-voxplane.py'))['datas']}
    qrc = (ROOT / 'VoxPlane.qrc').read_text()
    for name in ('palettes.json', 'PaletteData.js'):
        assert THEME / name in assets
        assert (THEME / name).relative_to(ROOT).as_posix() in qrc


def test_pages_do_not_bypass_theme_with_literal_colors():
    for path in (ROOT / 'src/voxplane/qml').rglob('*.qml'):
        assert not re.search(r'["\']#[0-9a-fA-F]{3,8}["\']', path.read_text()), path


def test_standalone_qml_uses_same_palette_without_controller(qt_app):
    engine = QQmlApplicationEngine()
    engine.loadData(b'import QtQuick\nimport "."\nQtObject {\n'
                      b'property color background: Theme.panelBackground\n'
                      b'property color imageText: Theme.overlayText\n'
                      b'property color preview: Theme.previewColors("light").panelBackground\n'
                      b'}', QUrl.fromLocalFile(str(THEME / 'PaletteProbe.qml')))
    obj = engine.rootObjects()[0] if engine.rootObjects() else None
    try:
        assert obj is not None
        assert obj.property('background').name() == palette_for('dark')['panelBackground']
        assert obj.property('imageText').name() == palette_for('dark')['overlayText']
        assert obj.property('preview').name() == palette_for('light')['panelBackground']
    finally:
        delete(engine)


def test_neutral_theme_surfaces_are_gray_and_image_roles_stay_identical():
    neutral = palette_for('graphite')
    for role in ('appBackground', 'panelBackground', 'cardBackground', 'controlBackground',
                 'controlHover', 'selectionBackground', 'selectionHover', 'textPrimary', 'iconDefault'):
        color = QColor(neutral[role])
        assert color.red() == color.green() == color.blue(), role
    imaging = json.loads((THEME / 'palettes.json').read_text())['imaging']
    assert {key: neutral[key] for key in imaging} == imaging


def _check_pairs(colors, theme, groups):
    for inks, backgrounds, threshold in groups:
        for ink in inks:
            for background in backgrounds:
                ratio = contrast(colors[ink], colors[background])
                assert ratio >= threshold, (theme, ink, background, ratio)


PANELS = ('panelBackground', 'panelBackgroundStrong', 'cardBackground', 'controlBackground')
SELECTIONS = ('selectionBackground', 'selectionHover', 'selectionPressed')
THEMES = ('light', 'graphite', 'dark')


def test_reader_text_actions_and_focus_contrast_in_each_theme():
    extra = ('elevatedBackground', 'panelBackgroundSoft', 'cardBackgroundHover')
    surfaces = PANELS + SELECTIONS + ('controlHover',)
    for theme in THEMES:
        groups = [
            (('textPrimary', 'textSecondary', 'textMuted', 'textSubtle', 'primaryColor', 'dangerColor'),
             surfaces + extra + ('controlPressed',), 4.5),
            (('textOnPrimary',), ('primaryButtonBackground', 'primaryButtonHover', 'primaryButtonPressed'), 4.5),
            (('dangerColor',), ('dangerSurface', 'dangerButtonHover', 'dangerButtonPressed'), 4.5),
            (('resetActionColor',), ('resetActionSurface', 'resetActionHover', 'resetActionPressed'), 4.5),
            (('chartX', 'chartY'), PANELS + ('elevatedBackground',), 4.5),
            (('iconDefault', 'iconActive', 'iconHover', 'focusBorder'), surfaces, 3),
            (('inputBorder',), PANELS + ('elevatedBackground',), 3),
            (('textSelectionBackground',), PANELS + ('elevatedBackground',), 3),
            (('textSelectionForeground',), ('textSelectionBackground',), 4.5),
        ]
        for status in ('info', 'success', 'danger', 'warning'):
            groups.append(((status + 'Color',), PANELS + (status + 'Surface',), 4.5))
        _check_pairs(palette_for(theme), theme, groups)


def test_control_boundaries_and_progress_contrast_on_panel_and_card():
    for theme in THEMES:
        groups = [
            (('progressTrack',), ('cardBackground', 'panelBackground', 'progressFill'), 3),
            (('sliderTrack',), PANELS + ('progressFill',), 3),
            (('controlHoverBorder',), ('controlBackground', 'controlHover'), 3),
            (('selectionBorder',), PANELS + SELECTIONS, 3),
            (('tabSelectedBorder',), ('workspaceBackground', 'selectionBackground'), 3),
            # Disabled numbers and labels still convey the current setting.
            (('textDisabled', 'iconDisabled'), PANELS + ('controlDisabled',), 3),
            (('textDisabled',), ('primaryButtonDisabled',), 3),
        ]
        if theme == 'light':
            groups.append((('neutralButtonOutline',), ('panelBackground', 'cardBackground'), 3))
        _check_pairs(palette_for(theme), theme, groups)


def test_fixed_canvases_and_theme_panels_use_separate_ink():
    for theme in THEMES:
        _check_pairs(palette_for(theme), theme, [
            (('axisAxialLabel', 'axisCoronalLabel', 'axisSagittalLabel'), ('panelBackgroundSoft',), 4.5),
            (('overlayMuted', 'warningOnCanvas', 'dangerOnCanvas'), ('canvasBackground',), 4.5),
            (('diagramPrimary', 'diagramAccent', 'diagramMuted'), ('diagramBackground',), 3),
            (('diagramText',), ('diagramBackground', 'diagramFill', 'diagramVolume', 'diagramBand'), 4.5),
        ])
