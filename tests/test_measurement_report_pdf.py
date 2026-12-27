"""Native PDF semantic checks and visible/distinct Chinese glyph smoke guard.

This catches blank/tofu glyphs; typography still needs native visual review.
"""
import os
from pathlib import Path
import sys
import unicodedata

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtPdf import QPdfDocument

from voxplane.core.measurement_report import pdf_bytes
from voxplane.i18n.messages import builtin
from test_dicom_tags import qt_app


def _assert_visible_distinct_glyphs(crops):
    """Reject blank rendering and a repeated missing-glyph box."""
    masks = []
    for crop in crops:
        assert not crop.isNull()
        normalized = crop.scaled(24, 24)
        mask = tuple(normalized.pixelColor(x, y).lightness() < 180
                     for y in range(24) for x in range(24))
        assert sum(mask) >= 15, "Chinese glyph has no visible ink"
        masks.append(mask)
    assert len(masks) == 4
    # Four different title characters must not all render as the same tofu box.
    assert all(sum(a != b for a, b in zip(masks[0], mask)) >= 15
               for mask in masks[1:]), "Chinese glyphs render as repeated boxes"


@pytest.mark.parametrize("blank", [True, False])
def test_glyph_guard_rejects_blank_or_repeated_boxes(blank):
    image = QImage(24, 24, QImage.Format_RGB32)
    image.fill(QColor('white'))
    if not blank:
        painter = QPainter(image)
        painter.drawRect(3, 3, 17, 17)
        painter.end()
    with pytest.raises(AssertionError, match="no visible ink|repeated boxes"):
        _assert_visible_distinct_glyphs([image] * 4)


@pytest.mark.skipif(os.environ.get('VOXPLANE_NATIVE_QA') != '1'
                    or sys.platform not in ('darwin', 'win32'),
                    reason='Chinese PDF glyph coverage requires the native macOS or Windows font database')
def test_native_chinese_pdf_preserves_glyphs_and_phase_data(qt_app):
    assert QGuiApplication.platformName() == ('cocoa' if sys.platform == 'darwin' else 'windows')
    rows = [
        dict(patient='患者 1', series='序列 1', modality='CT', view='3D 体积',
             id='M001', kind='分割', phase=1, mean=10, std=0, volume_cm3=.01,
             pixel_count=12, unit='HU'),
        dict(patient='患者 1', series='序列 1', modality='CT', view='3D 体积',
             id='M002', kind='体积', phase=2, mean=20, std=0, volume_cm3=.02,
             pixel_count=18, unit='HU'),
    ]
    output = Path('build/test-results/native-pdf')
    output.mkdir(parents=True, exist_ok=True)
    target = output / 'chinese-phases.pdf'
    target.write_bytes(pdf_bytes(rows, translations=builtin('zh-CN')['messages'],
                                 created='2026-10-14 00:00'))
    document = QPdfDocument()
    try:
        assert document.load(str(target)) == QPdfDocument.Error.None_
        texts = []
        for page in range(document.pageCount()):
            rendered = document.render(page, QSize(1190, 1684))
            assert not rendered.isNull()
            # QPdfDocument renders onto transparency; composite for a readable
            # diagnostic PNG, including when the later text assertion fails.
            image = QImage(rendered.size(), QImage.Format_RGB32)
            image.fill(QColor('white'))
            painter = QPainter(image)
            painter.drawImage(0, 0, rendered)
            painter.end()
            assert image.save(str(output / f'chinese-phases-{page + 1}.png'))
            page_text = document.getAllText(page).text()
            texts.append(page_text)
            if page == 0:
                start = page_text.index('测量结果')
                page_size = document.pagePointSize(page)
                crops = []
                for offset in range(4):
                    selection = document.getSelectionAtIndex(page, start + offset, 1)
                    assert selection.isValid()
                    assert selection.text() == '测量结果'[offset]
                    rect = selection.boundingRectangle()
                    from PySide6.QtCore import QRectF
                    raster_rect = QRectF(rect.x() * image.width() / page_size.width(),
                                         rect.y() * image.height() / page_size.height(),
                                         rect.width() * image.width() / page_size.width(),
                                         rect.height() * image.height() / page_size.height())
                    crops.append(image.copy(raster_rect.toAlignedRect()))
                _assert_visible_distinct_glyphs(crops)
        text = '\n'.join(texts)
        (output / 'chinese-phases.txt').write_text(text, encoding='utf-8')
        for label in ('测量结果', '患者 1', '序列 1', '体积 cm³', '均值', '强度单位'):
            assert label in text, f'Missing Chinese label {label!r}: {text!r}'
        first, second = text.split('M001', 1)[1].split('M002', 1)
        assert '时相 1' in first and '均值: 10.00' in first
        assert '体积 cm³: 0.01' in first and ': 12' in first
        assert '时相 2' in second and '均值: 20.00' in second
        assert '体积 cm³: 0.02' in second and ': 18' in second
        assert '强度单位: HU' in first and '强度单位: HU' in second
    finally:
        document.close()


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("anonymous", [False, True])
def test_pdf_keeps_complete_annotation_only_when_requested(qt_app, tmp_path, orientation, anonymous):
    note = "BEGIN" + "W"*185 + "FINALCHECK"
    name = "NAME" + "A"*108 + "ENDLABEL"
    assert len(note) == 200 and len(name) == 120
    rows = [dict(patient="IDENTITY", series="SERIESLABEL", modality="CT", view="2D",
                 id="M001", kind="Text", name=name, text=note, slice=7)]
    dest = tmp_path / "annotation.pdf"
    dest.write_bytes(pdf_bytes(rows, options=dict(anonymous=anonymous, orientation=orientation,
                                                  fontSize="large"),
                                translations=builtin("en-US")["messages"]))
    document = QPdfDocument()
    try:
        assert document.load(str(dest)) == QPdfDocument.Error.None_
        pages = ["".join(document.getAllText(i).text().split()) for i in range(document.pageCount())]
        assert len(pages) == 1 and "M001" in pages[0]
        if anonymous:
            assert "Patient1/Series1" in pages[0]
            assert not any(marker in pages[0] for marker in
                           ("BEGIN", "FINALCHECK", "NAME", "ENDLABEL", "IDENTITY", "SERIESLABEL"))
        else:
            assert "IDENTITY/SERIESLABEL" in pages[0]
            assert note in pages[0] and name in pages[0]
    finally:
        document.close()


def test_pdf_continues_multiline_results_with_their_identifiers(qt_app, tmp_path):
    notes = [f"R{i:02}" for i in range(50)]
    rows = [dict(patient="P001", series="S001", modality="CT", view="2D",
                 id="M001", kind="Text", text="\n".join(notes), slice=7),
            dict(patient="P001", series="S002", modality="CT", view="2D",
                 id="M002", kind="Circle", mean=732.25, unit="HU", slice=9)]
    dest = tmp_path / "continuation.pdf"
    dest.write_bytes(pdf_bytes(rows, options=dict(anonymous=False, orientation="landscape",
                                                  fontSize="large"),
                                translations=builtin("en-US")["messages"]))
    document = QPdfDocument()
    try:
        assert document.load(str(dest)) == QPdfDocument.Error.None_
        pages = ["".join(document.getAllText(i).text().split()) for i in range(document.pageCount())]
        assert len(pages) > 1
        seen = []
        for text in pages:
            marks = [mark for mark in notes if mark in text]
            if marks:
                assert "M001" in text and "P001/S001" in text
                seen.extend(marks)
            assert marks or "M002" in text
        assert seen == notes
        assert "M002" in pages[-1] and "732.25" in pages[-1]
    finally:
        document.close()


def test_anonymous_research_pdf_uses_only_known_provenance_labels(qt_app, tmp_path):
    row = dict(patient="P004", series="S002", modality="PRIVATEORG", view="3D", id="M001", kind="Nodule",
               research=True, type="nodules", algorithm="PRIVATEENGINE", version="PRIVATEVERSION",
               result_id="1234", revision="5678", features={})
    target = tmp_path / "research.pdf"
    target.write_bytes(pdf_bytes([row], options={"anonymous": True, "includeImages": False},
                                 translations=builtin("en-US")["messages"]))
    doc = QPdfDocument()
    try:
        assert doc.load(str(target)) == QPdfDocument.Error.None_
        text = "".join(doc.getAllText(0).text().split())
        assert "PRIVATE" not in text and "[modalitywithheld]" in text
        assert row["modality"] == "PRIVATEORG"
        assert "P004/S002" in text and "MONAI" in text
        assert row["algorithm"] == "PRIVATEENGINE" and row["version"] == "PRIVATEVERSION"
    finally:
        doc.close()


def test_anonymous_pdf_keeps_numbered_aliases_consistent_in_reference_captions(qt_app, tmp_path):
    from voxplane.i18n import message
    patient, series = "PERSONALNAME", "IDENTIFYINGSERIES"
    raw = dict(patient=patient, series=series, modality="CT", view="2D", id="M001", kind="ROI")
    numbered = dict(raw, id="M002", patient=message("text.0381", value1=7),
                    series=message("text.0382", value1=9))
    rows = [raw, numbered]
    image = QImage(240, 144, QImage.Format_RGB32)
    image.fill(QColor("gray"))
    captions = [(message("text.0389", value1=r["patient"], value2=r["series"],
                         value3=r["view"], value4=13), image) for r in rows]
    target = tmp_path/"references.pdf"
    target.write_bytes(pdf_bytes(rows, images=captions, options={"anonymous": True, "imageColumns": 2},
                                 translations=builtin("en-US")["messages"]))
    doc = QPdfDocument()
    try:
        assert doc.load(str(target)) == QPdfDocument.Error.None_
        assert doc.pageCount() == 2
        for i in range(2):
            compact = "".join(doc.getAllText(i).text().split())
            assert patient not in compact and series not in compact
            assert "Patient1/Series1" in compact and "Patient7/Series9" in compact
        assert "Slice13" in compact and raw["patient"] == patient
    finally:
        doc.close()


@pytest.mark.parametrize("language, origin, orientation", [
    ("en-US", "PlaneoriginLPSmm", "Planeorientation"),
    ("zh-CN", "平面原点LPSmm", "平面方向"),
    ("pt-BR", "OrigemdoplanoLPSmm", "Orientaçãodoplano"),
])
def test_detailed_pdf_translates_plane_geometry_with_units(qt_app, tmp_path, language, origin, orientation):
    if language == "zh-CN" and sys.platform == "win32" and qt_app.platformName() == "offscreen":
        pytest.skip("Native Windows font fallback is required for CJK text")
    row = dict(patient="Person", series="Study", view="2D", id="M001", modality="CT", kind="ROI",
               origin="123 / 456 / -78", orientation="1 / 0 / 0 / 0 / 1 / 0")
    target = tmp_path / "geometry.pdf"
    target.write_bytes(pdf_bytes([row], options={"tableDetail": "detailed"},
                                 translations=builtin(language)["messages"]))
    doc = QPdfDocument()
    try:
        assert doc.load(str(target)) == QPdfDocument.Error.None_
        # Native PDF extraction may map 面 and 方 to compatibility radicals.
        text = "".join(unicodedata.normalize("NFKC", doc.getAllText(0).text()).split())
        assert origin + ":123/456/-78" in text
        assert orientation + ":1/0/0/0/1/0" in text
    finally:
        doc.close()


def test_anonymous_units_preserve_scale_and_reject_free_text(qt_app, tmp_path):
    import csv
    from io import StringIO
    from voxplane.qt_export.workspace_results import research_csv

    known = ("HU", "mg/mL", "10^-2MGML", "10^-1 PCT", "ADC", "SUL", "SUVibw", "counts/s",
             "g/ml (SUVbw)", "%ID/g", "Gy", "Bq/mL", "mBq/mL", "MBq/mL")
    private = ("PRIVATETEXT", "HU PRIVATETEXT", "10^-2MGML\nPRIVATETEXT", "SUV(PRIVATETEXT)")
    rows = [dict(patient="P001", study="A", series="S001", modality="MR", view="stack",
                 id=f"M{i:03}", kind="ROI", type="rect", status="ready", result_id=str(i),
                 revision="1", features={}, feature_units={}, _mask_id="", slice=1, phase=None,
                 mean=17.5, unit=unit) for i, unit in enumerate(known + private, 1)]
    data = list(csv.DictReader(StringIO(research_csv(rows).decode("utf-8-sig"))))
    assert [r["unit"] for r in data] == [*known] + ["UNIT_WITHHELD"] * len(private)
    assert all(float(r["mean"]) == 17.5 for r in data)
    target = tmp_path / "units.pdf"
    target.write_bytes(pdf_bytes(rows, anonymous=True, translations=builtin("en-US")["messages"]))
    doc = QPdfDocument()
    try:
        assert doc.load(str(target)) == QPdfDocument.Error.None_
        text = "".join("".join(doc.getAllText(i).text().split()) for i in range(doc.pageCount()))
        assert "PRIVATETEXT" not in text and text.count("[unitwithheld]") == len(private)
        assert all(unit.replace(" ", "") in text for unit in known)
    finally:
        doc.close()
    assert [r["unit"] for r in rows] == [*known, *private]


def test_anonymous_research_pdf_checks_saved_feature_units(qt_app):
    key = "original_firstorder_Mean"
    row = dict(patient="P001", series="S001", modality="CT", view="3D", id="M001", kind="ROI",
               research=True, type="radiomics", result_id="1234", revision="5678",
               features={key: 12.5}, feature_units={key: "HU"})
    assert pdf_bytes([row], anonymous=True).startswith(b"%PDF")
    row["feature_units"][key] = "HU PRIVATETEXT"
    with pytest.raises(ValueError):
        pdf_bytes([row], anonymous=True)


def test_anonymous_report_preserves_complete_modality_codes_only():
    from pydicom.sr.codedict import codes
    from voxplane.qt_export.report_labels import redact_report_labels

    dicom = {getattr(codes.cid33, key).value for key in codes.cid33.dir()}
    for code in dicom | {"SC", "PET", "CBCT"}:
        row = {"modality": code}
        redact_report_labels(row)
        assert row["modality"] == code
        row["modality"] += " PRIVATE"
        redact_report_labels(row)
        assert row["modality"] == "MODALITY_WITHHELD"
