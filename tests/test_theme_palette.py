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


def lightness(hex_color):
    c = QColor(hex_color)
    def linear(v):
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    return .2126 * linear(c.redF()) + .7152 * linear(c.greenF()) + .0722 * linear(c.blueF()) + .05


def test_reader_text_actions_and_focus_contrast_in_each_theme():
    surfaces = ('panelBackground', 'panelBackgroundStrong', 'cardBackground', 'controlBackground')
    for theme in ('light', 'graphite', 'dark'):
        palette = palette_for(theme)
        groups = [
            (('inputBorder', 'focusBorder'), surfaces, 3),
            (('textPrimary', 'textSecondary', 'textMuted', 'textSubtle', 'primaryColor', 'dangerColor'),
             surfaces + ('selectionBackground', 'selectionHover', 'controlHover'), 4.5),
            (('textOnPrimary',), ('primaryButtonBackground', 'primaryButtonHover', 'primaryButtonPressed'), 4.5),
            (('dangerColor',), ('dangerSurface', 'dangerButtonHover', 'dangerButtonPressed'), 4.5),
        ]
        for inks, backgrounds, threshold in groups:
            for a in inks:
                for b in backgrounds:
                    low, high = sorted(lightness(palette[role]) for role in (a, b))
                    assert high / low >= threshold, (theme, a, b, high / low)


def test_control_boundaries_and_progress_contrast_on_panel_and_card():

    for theme in ('light', 'graphite', 'dark'):
        palette = palette_for(theme)
        pairs = [('progressTrack', 'cardBackground'), ('progressTrack', 'panelBackground'),
                 ('progressTrack', 'progressFill')]
        if theme == 'light':
            pairs.extend([('neutralButtonOutline', 'panelBackground'), ('neutralButtonOutline', 'cardBackground')])
        for a, b in pairs:
            low, high = sorted(lightness(palette[role]) for role in (a, b))
            assert high / low >= 3, (theme, a, b)
