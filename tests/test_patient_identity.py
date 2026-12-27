"""Same local patient ID and study UID do not override contradictory authorities."""
import numpy as np
import pydicom
import pytest

from isotome_core.sr import SrMeasurement, SrQuantity, build_measurement_sr_bytes
from test_dicom_results import freehand, segmentation, source as source, write_results
from test_dicom_tags import qt_app as qt_app
from test_document_review import make_gsps
from test_pet_fusion import paired_series as paired_series
from voxplane.application.series_catalog import SeriesCatalog
from voxplane.core.compare import compatible_patient_space
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.document_review import DocumentReviewError, read_document
from voxplane.core.segmentation_import import read_segmentation
from voxplane.core.series_export import ExportError, ExportRequest, export_series, export_sources
from voxplane.core.series_sidebar import patient_key
from voxplane.core.volume_manager import VolumeManager
from voxplane.ui.controller.export_controller import copy_dicom_series
from voxplane.ui.controller.panel_controller import PanelController
from voxplane.ui.workspace_results import study_owner


def stamp(ds, site):
    ds.PatientID = "LOCAL"
    ds.IssuerOfPatientID = "COMMON"
    ds.TypeOfPatientID = "TEXT"
    item = pydicom.Dataset()
    item.UniversalEntityID = site
    item.UniversalEntityIDType = "ISO"
    ds.IssuerOfPatientIDQualifiersSequence = [item]


def rescan(*records, other=False, missing=None, name_change=None):
    paths = []
    for number, record in enumerate(records):
        for index, instance in enumerate(record.instances):
            ds = pydicom.dcmread(instance.path)
            stamp(ds, "2.25.82" if number and other else "2.25.81")
            if number and name_change in ("all", index):
                ds.PatientName = "Different^Name"
            if missing and index == missing[1]:
                delattr(ds, missing[0])
            ds.save_as(instance.path, enforce_file_format=True)
            paths.append(instance.path)
    return list(DicomFolderScanner().scan_files(paths[::-1], folder=paths[0].parent,
                                                can_publish=lambda: False))[-1]


@pytest.mark.parametrize("kind", ["GSPS", "numeric", "planar", "volumetric", "SEG"])
def test_result_preserves_issuer_and_rejects_foreign_authority(tmp_path, source, kind):
    series, = rescan(source[0]).series
    volume = VolumeManager().get_or_build(series)
    path = tmp_path / "review.dcm"
    if kind == "GSPS":
        make_gsps(path, series.instances[1])
    elif kind == "numeric":
        path.write_bytes(build_measurement_sr_bytes([
            SrMeasurement("A", "line", graphic_points=((2.5, 3.5), (6.5, 7.5)),
                          quantities=(SrQuantity("Length", 6.125, "mm"),)),
        ], pydicom.dcmread(series.instances[1].path)))
    elif kind == "planar":
        folder, _ = write_results(tmp_path, [freehand(series, volume)])
        path = folder / "SR-001.dcm"
    else:
        folder, _ = write_results(tmp_path, segments=[segmentation(series, volume)])
        path = folder / ("SEG-001.dcm" if kind == "SEG" else "SR-001.dcm")
    ds = pydicom.dcmread(path)
    assert ds.IssuerOfPatientID == "COMMON"
    assert ds.IssuerOfPatientIDQualifiersSequence[0].UniversalEntityID == "2.25.81"
    if kind == "volumetric":
        return  # 3D SR is not a planar overlay.
    if kind == "SEG":
        assert read_segmentation(path, volume, series.instances)[0]
    else:
        assert read_document(path, series)
    name = ds.PatientName
    for mismatch in ("name", "issuer"):
        ds.PatientName = "Different^Name" if mismatch == "name" else name
        if mismatch == "issuer":
            stamp(ds, "2.25.82")
        ds.save_as(path, enforce_file_format=True)
        if kind == "SEG":
            with pytest.raises(ValueError):
                read_segmentation(path, volume, series.instances)
        else:
            with pytest.raises(DocumentReviewError):
                read_document(path, series)


@pytest.mark.parametrize("change", [
    {}, {"other": True}, {"other": True, "missing": ("IssuerOfPatientIDQualifiersSequence", 0)},
    {"missing": ("IssuerOfPatientID", 1)}, {"missing": ("PatientID", 2)},
    {"missing": ("TypeOfPatientID", 1)}, {"name_change": "all"}, {"name_change": 2},
])
def test_patient_groups_comparison_and_fusion_share_one_decision(qt_app, paired_series, change):
    snapshot = rescan(*paired_series[1:], **change)
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    left, right = sorted(snapshot.series, key=lambda row: row.modality)
    a, b = left.series_instance_uid, right.series_instance_uid
    certain = not change
    assert (patient_key(left) == patient_key(right)) == certain
    assert (study_owner(left) == study_owner(right)) == certain
    assert compatible_patient_space(catalog.get_series_display_meta(a), catalog.get_series_display_meta(b)) == certain
    panel = PanelController(series_catalog=catalog)
    try:
        panel._scan_series_record = {a: left, b: right}
        requests = []
        panel.fusionCreateRequested.connect(lambda *args: requests.append(args))
        panel.selectSeries(a)
        panel.selectSeriesWithModifiers(b, True)
        panel.requestFusionView(b)
        if not certain:
            assert panel.fusionDialogOpen and panel.fusionIdentityWarning and panel.fusionCanConfirm
            panel.confirmFusion(False)
            assert not requests
            panel.confirmFusion(True)
        assert requests == [(a, b)]
    finally:
        panel.shutdown()


@pytest.mark.parametrize("kind", ["GSPS", "SR"])
@pytest.mark.parametrize("field", ["StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID"])
def test_document_review_rejects_placeholder_references(tmp_path, source, field, kind):
    from dataclasses import replace

    series, volume = source
    if kind == "GSPS":
        path = tmp_path / "overlay.dcm"
        make_gsps(path, series.instances[1])
    else:
        folder, _ = write_results(tmp_path, [freehand(series, volume)])
        path = folder / "SR-001.dcm"
    assert read_document(path, series)
    doc = pydicom.dcmread(path)
    setattr(doc, field, "0.0")
    if field == "StudyInstanceUID":
        # A shared placeholder can even match the document's evidence tree.
        for study in doc.get("CurrentRequestedProcedureEvidenceSequence", ()):
            study.StudyInstanceUID = "0.0"
        series = replace(series, study_instance_uid="0.0", instances=tuple(
            replace(i, study_instance_uid="0.0") for i in series.instances))
    doc.save_as(path, enforce_file_format=True)
    with pytest.raises(DocumentReviewError):
        read_document(path, series)


@pytest.mark.parametrize("patient", ["UNKNOWN", "0001"])
def test_zero_frame_does_not_enable_same_space_navigation(qt_app, paired_series, patient):
    from dataclasses import replace

    snapshot = _rescan_pair(paired_series[1:], patient, same_study=True)
    ct, pt = sorted(snapshot.series, key=lambda r: r.modality)
    a, b = ct.series_instance_uid, pt.series_instance_uid
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    panel = PanelController(series_catalog=catalog)
    try:
        for frame, linked in (("2.25.89", True), ("0.0", False)):
            panel._scan_series_record = {s.series_instance_uid: replace(s, frame_of_reference_uid=frame)
                                         for s in (ct, pt)}
            panel.selectSeries(a)
            panel.requestFusionView(a)
            assert panel.fusionCandidates[0]["spatialStatus"] == ("共享空间坐标" if linked else "需核对配准")
            panel.cancelFusion()
            left, right = (replace(catalog.get_series_display_meta(uid), frame_of_reference_uid=frame) for uid in (a, b))
            assert compatible_patient_space(left, right) == linked
    finally:
        panel.shutdown()


def _rescan_pair(records, patient, same_study=False, study=None, issuer="LOCAL"):
    paths = []
    for index, record in enumerate(records):
        for instance in record.instances:
            ds = pydicom.dcmread(instance.path)
            ds.PatientID = patient
            ds.IssuerOfPatientID = issuer
            ds.PatientName = "Example^Reader"
            ds.AccessionNumber = "SAME"
            ds.StudyInstanceUID = study if study is not None else f"2.25.{1 if same_study else index + 1}"
            ds.save_as(instance.path, enforce_file_format=True)
            paths.append(instance.path)
    return list(DicomFolderScanner().scan_files(paths, folder=paths[0].parent,
                                                can_publish=lambda: False))[-1]


@pytest.mark.parametrize("patient, issuer, same_study, linked", [
    ("UNKNOWN", "LOCAL", False, False), ("n/A", "LOCAL", False, False), ("000", "LOCAL", False, False),
    ("Anonymous", "LOCAL", False, False), ("0001", "LOCAL", False, True), ("ANON-51830", "LOCAL", False, True),
    ("UNKNOWN", "LOCAL", True, True), ("0001", "", True, True),
    ("0001", "", False, False), ("0001", "UNKNOWN", False, False),
])
def test_study_linkage_in_sidebar_report_and_fusion(qt_app, paired_series, patient, issuer, same_study, linked):
    snapshot = _rescan_pair(paired_series[1:], patient, same_study, issuer=issuer)
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    ct, pt = sorted(snapshot.series, key=lambda row: row.modality)
    a, b = ct.series_instance_uid, pt.series_instance_uid
    assert (patient_key(ct) == patient_key(pt)) == linked
    assert (study_owner(ct)[0] == study_owner(pt)[0]) == linked
    assert (study_owner(ct) == study_owner(pt)) == same_study
    panel = PanelController(series_catalog=catalog)
    try:
        panel._scan_series_record = {a: ct, b: pt}
        requests = []
        panel.fusionCreateRequested.connect(lambda *args: requests.append(args))
        panel.selectSeries(a)
        panel.requestFusionView(a)
        assert bool(panel.fusionPartnerUid) == linked
        panel.cancelFusion()
        panel.selectSeriesWithModifiers(b, True)
        panel.requestFusionView(b)
        if not same_study:
            assert panel.fusionDialogOpen and panel.fusionIdentityWarning and not requests
            if not linked:
                assert ("签发机构" if patient == "0001" else "占位") in panel.fusionIdentityWarning
                assert "同患者" not in panel.fusionIdentityWarning
                assert panel.fusionCandidates[0]["relationship"] == "需核对患者身份"
            panel.confirmFusion(True)
        assert requests == [(a, b)]
    finally:
        panel.shutdown()


@pytest.mark.parametrize("study", ["0", "0.0"])
@pytest.mark.parametrize("patient", ["UNKNOWN", "0001"])
def test_placeholder_study_cannot_identify_a_patient_group(paired_series, study, patient):
    snapshot = _rescan_pair(paired_series[1:], patient, study=study)
    left, right = snapshot.series
    catalog = SeriesCatalog()
    catalog.update(snapshot)
    assert not compatible_patient_space(catalog.get_series_display_meta(left.series_instance_uid),
                                        catalog.get_series_display_meta(right.series_instance_uid))
    assert patient_key(left) != patient_key(right)
    assert study_owner(left) != study_owner(right)
    assert not PanelController._same_patient(left, right)


@pytest.mark.parametrize("route", ["tab", "paths", "sources"])
@pytest.mark.parametrize("patient, issuer", [("UNKNOWN", "LOCAL"), ("0001", ""), ("0001", "UNKNOWN")])
def test_anonymous_export_keeps_unverified_studies_separate(tmp_path, paired_series, route, patient, issuer):
    left, right = _rescan_pair(paired_series[1:], patient, issuer=issuer).series
    target = tmp_path / "exports"
    target.mkdir()
    if route == "tab":
        folder, _ = copy_dicom_series([left, right], target, anonymous=True)
    else:
        instances = left.instances + right.instances
        request = (ExportRequest(tuple(item.path for item in instances), target) if route == "paths" else
                   ExportRequest.from_sources(export_sources(instances), target, "dicom", True))
        folder = export_series(request).directory
    rows = [pydicom.dcmread(path, stop_before_pixels=True) for path in folder.rglob("*.dcm")]
    assert len(rows) == len(left.instances) + len(right.instances)
    assert len({row.PatientID for row in rows}) == len({row.StudyInstanceUID for row in rows}) == 2
    assert len({(row.PatientID, row.StudyInstanceUID) for row in rows}) == 2
    assert all(row.PatientIdentityRemoved == "YES" for row in rows)


@pytest.mark.parametrize("route", ["tab", "sources", "paths"])
@pytest.mark.parametrize("field", ["PatientID", "IssuerOfPatientID", "IssuerOfPatientIDQualifiersSequence"])
def test_anonymous_series_reopens_without_splitting(tmp_path, source, field, route):
    record, = rescan(source[0], missing=(field, 0)).series
    paths = tuple(i.path for i in record.instances)
    original = [p.read_bytes() for p in paths]
    target = tmp_path / "exports"
    target.mkdir()
    if route == "tab":
        folder, _ = copy_dicom_series([record], target, anonymous=True)
    else:
        request = (ExportRequest(paths, target) if route == "paths" else
                   ExportRequest.from_sources(export_sources(record.instances), target, "dicom", True))
        folder = export_series(request).directory
    result, = list(DicomFolderScanner().scan(folder))[-1].series
    assert result.patient_id.startswith("ANON-")
    assert [p.read_bytes() for p in paths] == original
    for before, after in zip(paths, result.instances, strict=True):
        ds = pydicom.dcmread(after.path)
        assert ds.PatientID == result.patient_id
        assert not any(tag in ds for tag in ("IssuerOfPatientID", "IssuerOfPatientIDQualifiersSequence", "TypeOfPatientID"))
        np.testing.assert_array_equal(pydicom.dcmread(before).pixel_array, ds.pixel_array)


@pytest.mark.parametrize("route", ["tab", "paths"])
def test_mixed_study_leaves_no_partial_anonymous_files(tmp_path, paired_series, route):
    rows = rescan(*paired_series[1:], other=True, missing=("IssuerOfPatientIDQualifiersSequence", 0)).series
    target = tmp_path / "exports"
    target.mkdir()
    with pytest.raises(ExportError) as error:
        if route == "tab":
            copy_dicom_series(rows, target, anonymous=True)
        else:
            export_series(ExportRequest(tuple(i.path for row in rows for i in row.instances), target))
    assert "2.25.8" not in str(error.value) and "LOCAL" not in str(error.value)
    assert not list(target.iterdir())
