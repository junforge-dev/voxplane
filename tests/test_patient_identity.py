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
