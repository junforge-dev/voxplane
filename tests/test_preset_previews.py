import base64
from PySide6.QtGui import QImage
from PySide6.QtTest import QSignalSpy
from test_dicom_tags import qt_app, wait_until
from voxplane.ui.controller.settings_controller import SettingsController
from voxplane.ui.controller.preset_preview_controller import PresetPreviewController


def decoded(url):
    return QImage.fromData(base64.b64decode(url.split(',',1)[1]))


def rendered_pages(preview):
    original = preview.pageIndex
    pages = []
    for index in range(preview.pageCount):
        preview.setPage(index)
        assert preview.pageIndex == index and preview.imageSource and not preview.error
        pages.append(preview.imageSource)
    preview.setPage(original)
    return pages


def test_display_preview_changes_window_and_zoom_without_touching_defaults(qt_app):
    settings=SettingsController(path=False)
    preview=PresetPreviewController(settings,'initialDisplay')
    preview.refresh(); first=preview.imageSource
    settings.setValue('initialDisplay','zoom','pixel')
    wait_until(lambda: preview.imageSource!=first)
    pixel=preview.imageSource
    settings.setValue('initialDisplay','windowMode','preset')
    settings.setValue('initialDisplay','ctPreset','ct-lung')
    wait_until(lambda: preview.imageSource!=pixel)
    assert not preview.error
    before=settings.values
    preview.setModality('MR'); wait_until(lambda: preview.caption.startswith('MR'))
    assert settings.values==before
    settings.deleteLater()


def test_screenshot_preview_layers_scope_and_size(qt_app):
    settings=SettingsController(path=False)
    preview=PresetPreviewController(settings,'screenshot');preview.refresh()
    first=preview.imageSource
    settings.setExportOptions('screenshot',{'measurements':False})
    wait_until(lambda: preview.imageSource!=first)
    clean=preview.imageSource
    settings.setExportOptions('screenshot',{'scope':'tab','anonymous':False,'format':'jpeg','size':'longEdge','longEdge':2048})
    wait_until(lambda: preview.imageSource!=clean)
    assert preview.imageSource.startswith('data:image/jpeg;')
    assert '2048 × 1229' in preview.caption
    assert not decoded(preview.imageSource).isNull()
    settings.deleteLater()


def test_report_preview_uses_pdf_pages_and_updates_layout(qt_app):
    settings=SettingsController(path=False)
    preview=PresetPreviewController(settings,'report');preview.refresh()
    assert preview.pageCount and not preview.error
    first=decoded(preview.imageSource); assert first.height()>first.width()
    original=preview.imageSource
    settings.setExportOptions('report',{'orientation':'landscape','organization':'Example Hospital','tableDetail':'detailed','fontSize':'large','imageColumns':2})
    wait_until(lambda: preview.imageSource!=original)
    image=decoded(preview.imageSource);assert image.width()>image.height()
    assert not preview.error
    settings.deleteLater()


def test_report_details_and_image_options_have_visible_effect(qt_app):
    settings=SettingsController(path=False)
    preview=PresetPreviewController(settings,'report');preview.refresh()
    original = rendered_pages(preview)
    spy = QSignalSpy(preview.changed)
    settings.setExportOptions('report',{'tableDetail':'detailed'})
    wait_until(lambda: spy.count() > 0)
    assert rendered_pages(preview) != original
    assert not preview.error
    illustrated_count=preview.pageCount
    settings.setExportOptions('report',{'includeImages':False})
    wait_until(lambda: preview.pageCount<illustrated_count)
    settings.deleteLater()


def test_export_reset_refreshes_both_examples(qt_app):
    settings=SettingsController(path=False)
    screenshot=PresetPreviewController(settings,'screenshot');screenshot.refresh()
    report=PresetPreviewController(settings,'report');report.refresh()
    originals = screenshot.imageSource, rendered_pages(report)
    spy = QSignalSpy(report.changed)
    settings.setExportOptions('screenshot',{'scope':'tab'})
    settings.setExportOptions('report',{'orientation':'landscape'})
    wait_until(lambda: screenshot.imageSource != originals[0] and spy.count() > 0)
    assert rendered_pages(report) != originals[1]
    spy = QSignalSpy(report.changed)
    settings.resetSection('export')
    wait_until(lambda: screenshot.imageSource == originals[0] and spy.count() > 0)
    assert rendered_pages(report) == originals[1]
    settings.deleteLater()


def test_preview_sources_have_enough_pixels_for_large_display(qt_app):
    settings=SettingsController(path=False)
    image=PresetPreviewController(settings,'screenshot');image.refresh()
    assert decoded(image.imageSource).size().width() >= 1200
    report=PresetPreviewController(settings,'report');report.refresh()
    assert decoded(report.imageSource).size().width() >= 1700
    settings.deleteLater()


def test_example_fields_follow_viewport_order_privacy_and_modality(qt_app):
    from copy import deepcopy
    from voxplane.settings.preferences import DEFAULTS
    from voxplane.ui.controller.preset_preview_controller import example_corner_rows
    corners=deepcopy(DEFAULTS['corners'])
    rows=example_corner_rows('CT',(350,40),corners)
    assert rows['topLeft'][-1]=='Slice: 26 / 100'
    assert rows['topRight']==['Patient: DEMO','ID: DEMO-001','Study date: 2026/01/01']
    assert 'WW: 350   WL: 40' in rows['bottomLeft']
    narrow = example_corner_rows('CT', (1, -700.88433), corners)
    assert 'WW: 1   WL: -700.88433' in narrow['bottomLeft']
    assert example_corner_rows('CT',(350,40),corners,hide_identity=True)['topRight']==[]
    mr=example_corner_rows('MR',(800,400),corners)
    assert any('TR:' in row for row in mr['bottomLeft'])
    assert not any('HU' in row or 'kV:' in row for group in mr.values() for row in group)
    corners['topRight']=['window','slice']
    assert example_corner_rows('CT',(80,40),corners)['topRight']==['WW: 80   WL: 40','Slice: 26 / 100']


def test_demo_geometry_and_corner_visibility_match_export(qt_app):
    from voxplane.ui.controller.preset_preview_controller import example_geometry,example_image
    for zoom in ['fit','pixel']:
        g=example_geometry(zoom)
        assert g['roiDiameter']/g['scaleLength']==.5
        assert abs(g['lineLength']/g['scaleLength']-38.4/50)<1e-8
    anonymous=example_image(layers={'anonymous':True})
    no_parameters=example_image(layers={'parameters':False})
    assert anonymous==no_parameters
    assert example_image()!=anonymous


def test_display_preview_refreshes_corner_and_privacy_changes(qt_app):
    settings=SettingsController(path=False)
    preview=PresetPreviewController(settings,'initialDisplay');preview.refresh()
    first=preview.imageSource
    settings.setValue('privacy','hideIdentity',True)
    wait_until(lambda: preview.imageSource!=first)
    private=preview.imageSource
    settings.setValue('corners','enabled',False)
    wait_until(lambda: preview.imageSource!=private)
    settings.deleteLater()


def test_report_page_error_drops_stale_example_and_recovers(qt_app, monkeypatch):
    from voxplane.ui.controller import preset_preview_controller as demo
    settings = SettingsController(path=False)
    preview = PresetPreviewController(settings, "report")
    preview.refresh()
    assert preview.imageSource and preview.pageCount > 1
    first = preview.imageSource
    preview.setPage(-1)
    preview.setPage(preview.pageCount)
    assert preview.imageSource == first
    with monkeypatch.context() as m:
        def bad_page(*_):
            raise ValueError("Preview unavailable")
        m.setattr(demo, "_report_page", bad_page)
        preview.setPage(1)
    assert preview.error and not preview.caption
    assert preview.pageCount == 0 and preview.pageIndex == 0 and not preview.imageSource
    preview.refresh()
    assert preview.imageSource == first and not preview.error
    settings.deleteLater()
