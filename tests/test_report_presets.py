import errno
from pathlib import Path
import pytest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtCore import QUrl
from voxplane.core.report_options import DEFAULTS, validate_options
from voxplane.core.measurement_report import pdf_bytes
from voxplane.ui.controller.report_preview_controller import ReportPreviewController
from test_dicom_tags import qt_app


def test_options_reject_identity_and_invalid_types():
    assert validate_options({}) == DEFAULTS
    for values in ({'title': 'Patient X'}, {'imageColumns': True}, {'orientation': 'x'}, {'anonymous': 1}):
        with pytest.raises(ValueError):
            validate_options(values)


def test_pdf_frozen_preview_and_layout(qt_app, tmp_path):
    rows = [dict(patient='P1', series='S1', modality='CT', view='2D', id='M001', kind='ROI', mean=23.45, std=0, unit='HU')]
    options = dict(DEFAULTS, orientation='landscape', fontSize='large')
    data = pdf_bytes(rows, options=options, content={'title':'Frozen report', 'notes':'Example note'})
    preview = ReportPreviewController()
    assert preview.set_pdf(data)
    rows[0]['mean'] = 999
    dest = tmp_path/'report.pdf'
    assert preview.save_to(dest)
    assert dest.read_bytes() == data
    doc = QPdfDocument()
    assert doc.load(str(dest)) == QPdfDocument.Error.None_
    text = ''.join(doc.getAllText(p).text() for p in range(doc.pageCount()))
    assert '23.45' in text and '999' not in text and 'HU' in text
    assert 'VoxPlane' not in text and 'Frozen report' in text and 'Example note' in text
    assert doc.pagePointSize(0).width() > doc.pagePointSize(0).height()
    image_paths = [Path(QUrl(p).toLocalFile()) for p in preview.pages]
    assert image_paths and all(p.exists() for p in image_paths)
    preview.clear()
    assert not any(p.exists() for p in image_paths)
    assert not preview.save_to(tmp_path/'cancel.pdf')
    doc.close()


@pytest.mark.parametrize("code, key", [
    (errno.EISDIR, "report.saveDestination"),
    (errno.ENOENT, "report.saveDestination"),
    (errno.EACCES, "report.savePermission"),
    (errno.EROFS, "report.savePermission"),
    (errno.ENOSPC, "report.saveSpace"),
])
def test_save_failure_localizes_action_and_keeps_the_frozen_preview(qt_app, tmp_path, monkeypatch, code, key):
    from voxplane.i18n import message
    from voxplane.i18n.messages import localize
    preview = ReportPreviewController()
    saved = []
    preview.saved.connect(saved.append)
    target = tmp_path / "existing.pdf"
    target.write_bytes(b"previous contents")
    data = pdf_bytes([])
    assert preview.set_pdf(data)
    def fail(*args):
        raise OSError(code, "Untranslated OS detail", "temporary-write-path")
    with monkeypatch.context() as m:
        m.setattr("voxplane.ui.controller.report_preview_controller.atomic_write", fail)
        assert not preview.save_to(target)
        assert preview.error == localize(message(key))
        assert saved == [] and target.read_bytes() == b"previous contents"
    assert preview.ready and preview.save_to(target)
    assert saved == [str(target)] and not preview.error
    assert target.read_bytes() == data
    preview.clear()


def test_preview_releases_pdf_reader_before_notifying_or_cleanup(qt_app):
    preview = ReportPreviewController()
    readers_at_notification = []
    preview.changed.connect(lambda: readers_at_notification.append(
        len(preview.findChildren(QPdfDocument))))
    try:
        assert preview.set_pdf(pdf_bytes([]))
        assert not preview.findChildren(QPdfDocument)
        assert readers_at_notification and not any(readers_at_notification)
        assert not preview.set_pdf(b'not a PDF')
        assert not preview.findChildren(QPdfDocument)
        assert not any(readers_at_notification)
    finally:
        preview.clear()

@pytest.mark.parametrize('kind', ['measurement', 'qa'])
def test_long_report_content_wraps_without_truncation(qt_app, tmp_path, kind):
    from voxplane.i18n.messages import builtin
    content = {'title': 'Example report', 'operator': 'Alice', 'reviewer': 'Bob',
               'notes': 'STARTMARK ' + 'Long note with spaces 中文说明 ' * 120 + ' ENDMARK',
               'conclusion': 'FINALMARK'}
    options = dict(DEFAULTS, fontSize='large', orientation='landscape', includeImages=False)
    translations = builtin('en-US')['messages']
    if kind == 'measurement':
        data = pdf_bytes([], options=options, content=content, translations=translations)
    else:
        from test_water_qa_report import water_image
        from voxplane.core.water_qa import analyze_water_phantom
        from voxplane.core.water_qa_report import pdf_bytes as qa_pdf
        data = qa_pdf(analyze_water_phantom(water_image(), (1, 1)), slice_number=1,
                      spacing=(1, 1), screenshot=None, options=options, content=content, translations=translations)
    dest = tmp_path/'long.pdf'; dest.write_bytes(data)
    doc = QPdfDocument(); doc.load(str(dest))
    text = ''.join(doc.getAllText(p).text() for p in range(doc.pageCount()))
    assert doc.pageCount() > 1
    for marker in ('STARTMARK', 'ENDMARK', 'FINALMARK', 'Operator: Alice', 'Reviewer: Bob'):
        assert ''.join(marker.split()) in ''.join(text.split())
    doc.close()


def test_default_pdf_has_no_brand_in_text_or_metadata(qt_app, tmp_path):
    from voxplane.i18n.messages import builtin
    for language in ('en-US', 'zh-CN'):
        path = tmp_path/(language+'.pdf')
        path.write_bytes(pdf_bytes([], translations=builtin(language)['messages']))
        doc = QPdfDocument(); doc.load(str(path))
        assert 'VoxPlane' not in doc.getAllText(0).text()
        assert 'VoxPlane' not in doc.metaData(QPdfDocument.MetaDataField.Title)
        assert doc.metaData(QPdfDocument.MetaDataField.Creator) == ''
        doc.close()


@pytest.mark.parametrize('scope', [(), (('UniversalEntityID', ('ISO', '2.25.81')),), None],
                         ids=['unqualified', 'qualified', 'partial'])
def test_current_study_filter_and_changed_selection_rejected(qt_app, monkeypatch, scope):
    from dataclasses import replace
    from types import SimpleNamespace
    from voxplane.model import DicomSeriesRecord
    from voxplane.ui.controller import measurement_report_controller as module
    from voxplane.ui.workspace_results import study_owner
    workspace = SimpleNamespace(activeViewport=SimpleNamespace(viewport_config=SimpleNamespace(series_uid='S1')))
    series = DicomSeriesRecord(
        study_instance_uid='2.25.91', patient_id='P1', patient_name='', patient_id_scope=scope,
        series_instance_uid='S1', modality='CT', series_number=1, instances=(),
        series_description='', study_description='',
    )
    catalog = SimpleNamespace(get_series=lambda uid: series)
    controller = module.MeasurementReportController(workspace, catalog)
    sources = [series, replace(series, series_instance_uid='S2', study_instance_uid='2.25.92'),
               replace(series, series_instance_uid='S3',
                       patient_id_scope=(('UniversalEntityID', ('ISO', '2.25.82')),))]
    owners = [study_owner(item) for item in sources]
    assert (owners[0][0] == owners[1][0]) == bool(scope)
    assert owners[0][0] != owners[2][0]
    assert owners[0][1] == owners[2][1] == ('study', '2.25.91')
    rows = [dict(id=f'M{index:03d}', _study_owner=owner, _patient_key=owner[0],
                 patient='P1', series=item.series_instance_uid, kind='ROI', view='2D')
            for index, (owner, item) in enumerate(zip(owners, sources, strict=True), 1)]
    monkeypatch.setattr(module, 'capture_results', lambda *a, **kw: (rows, [], set()))
    try:
        assert [r['id'] for r in controller.availableResults(True, True)] == ['M001']
        rows[0]['view'] = 'Changed'
        assert not controller.export_to(None, format='pdf', selected_ids=['M001'], current_study=True)
        assert controller.isError and not controller.busy
        assert not controller.previewController.ready
    finally:
        controller.shutdown()


def test_cancel_prevents_late_preview_signal(qt_app):
    from voxplane.ui.controller.measurement_report_controller import MeasurementReportController
    controller = MeasurementReportController(None, None)
    try:
        data = pdf_bytes([])
        controller.cancelPreview()
        controller._accept_preview(data)
        assert not controller.previewController.ready
    finally:
        controller.shutdown()


def test_signature_limit_preserves_legacy_contract():
    assert validate_options({'softwareName': 'x'*80})['softwareName'] == 'x'*80
    assert validate_options({'organization': 'x'*120})['organization'] == 'x'*120
    for value in ('x'*81, 'name\x7f'):
        with pytest.raises(ValueError):
            validate_options({'softwareName': value})


@pytest.mark.parametrize('language_code', ['en-US', 'zh-CN'])
@pytest.mark.parametrize('kind,filename', [('water', 'Water-QA-slice-012.pdf'), ('air', 'Air-QA-slice-012.pdf'), ('measurement', 'Measurements.pdf')])
def test_preview_picker_uses_frozen_report_filename(qt_app, tmp_path, monkeypatch, kind, filename, language_code):
    from voxplane.ui.controller.measurement_report_controller import MeasurementReportController
    from voxplane.ui.controller.viewport.controller.water_qa_controller import WaterQaController
    from voxplane.ui.controller.settings_controller import SettingsController
    from voxplane.ui.controller.language_controller import LanguageController
    from voxplane.i18n.widgets import QFileDialog
    settings = SettingsController(path=False)
    settings.setValue('appearance', 'language', language_code)
    if kind == 'measurement' and language_code == 'zh-CN': filename = '测量结果.pdf'
    settings.setValue('export', 'directory', str(tmp_path))
    language = LanguageController(settings, root=False)
    data = pdf_bytes([])
    suggested = []
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: suggested.append(args[2]) or ('', ''))
    report = MeasurementReportController(None, None) if kind == 'measurement' else WaterQaController('CT')
    report._settings_controller = settings
    try:
        if kind == 'measurement':
            report._accept_preview(data)
        else:
            from voxplane.core import water_qa_report
            monkeypatch.setattr(water_qa_report, 'pdf_bytes', lambda **kwargs: data)
            report._show_report_preview({'report_kind': kind, 'slice_number': 12})
        assert report.previewController.ready
        settings.setValue('export', 'directory', str(tmp_path/'changed-after-preview'))
        assert not report.previewController.save()
        assert suggested == [str(tmp_path/filename)]
    finally:
        report.shutdown()
        language.shutdown()


@pytest.mark.parametrize('key,value', [
    ('orientation','landscape'),('fontSize','large'),('pageNumbers',False),
    ('organization','Example Hospital'),('department','Imaging'),('softwareName','QA Desk'),
    ('tableDetail','detailed'),('imageColumns',2),('anonymous',False),('includeImages',False)])
def test_each_report_setting_changes_rendered_output(qt_app,tmp_path,key,value):
    from PySide6.QtGui import QImage
    from PySide6.QtCore import QSize
    from voxplane.i18n.messages import builtin
    rows=[dict(patient='DEMO',series='Example',modality='CT',view='2D',id='M1',kind='ROI',
               mean=32.5,unit='HU',origin=(1,2,3))]
    image=QImage(200,100,QImage.Format_RGB32);image.fill(0xff77aa33)
    def rendered(options,name):
        path=tmp_path/name
        path.write_bytes(pdf_bytes(rows,options=options,images=[('A',image),('B',image)],created='2026-11-12',translations=builtin('en-US')['messages']))
        doc=QPdfDocument();assert doc.load(str(path))==QPdfDocument.Error.None_
        pages=[]
        for i in range(doc.pageCount()):
            pixels=doc.render(i,QSize(600,800)).convertToFormat(QImage.Format_RGB32)
            pages.append(bytes(pixels.constBits()))
        doc.close();return pages
    assert rendered(DEFAULTS,'base.pdf')!=rendered(dict(DEFAULTS,**{key:value}),'changed.pdf')


@pytest.mark.parametrize("kind", ["measurement", "qa"])
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_long_pdf_heading_and_reference_titles_fit_the_printable_page(qt_app, tmp_path, kind, orientation):
    from PySide6.QtGui import QImage, QColor
    from voxplane.i18n.messages import builtin

    options = dict(DEFAULTS, anonymous=False, fontSize="large", orientation=orientation, imageColumns=2,
                   softwareName="W"*72 + "LABELEND")
    title = "W" * 112 + "TITLEEND"
    assert len(title) == 120
    image = QImage(220, 144, QImage.Format_RGB32)
    image.fill(QColor("#963041"))
    common = dict(content={"title": title}, options=options, translations=builtin("en-US")["messages"])
    captions = ["W" * 116 + value for value in ("LEFTEND", "RIGHTEND")]
    if kind == "measurement":
        data = pdf_bytes([], images=[(caption, image) for caption in captions], **common)
    else:
        from test_water_qa_report import water_image
        from voxplane.core.water_qa import analyze_water_phantom
        from voxplane.core.water_qa_report import pdf_bytes as qa_pdf
        data = qa_pdf(analyze_water_phantom(water_image(), (1, 1)), slice_number=1, spacing=(1, 1),
                      screenshot=image, **common)
    dest = tmp_path/"labels.pdf"
    dest.write_bytes(data)
    doc = QPdfDocument()
    try:
        assert doc.load(str(dest)) == QPdfDocument.Error.None_
        pages = ["".join(doc.getAllText(i).text().split()) for i in range(doc.pageCount())]
        def check_visible(page, marker, left=0, right=1):
            # PDF text extraction also returns text clipped by the page or column.
            raw = doc.getAllText(page).text()
            indices = [i for i, c in enumerate(raw) if not c.isspace()]
            index = indices[pages[page].index(marker) + len(marker) - 1]
            selected = doc.getSelectionAtIndex(page, index, 1)
            rect = selected.boundingRectangle()
            page_width = doc.pagePointSize(page).width()
            assert selected.text() == marker[-1]
            assert page_width * left < rect.left() < rect.right() <= page_width * right

        check_visible(0, "LABELEND")
        assert title in pages[0]
        check_visible(0, "TITLEEND")
        if kind == "measurement":
            assert len(pages) == 2
            check_visible(1, "LEFTEND", right=.5)
            check_visible(1, "RIGHTEND", left=.5)
    finally:
        doc.close()
