"""Relocation can reverse a filename tie but must never change saved slice identities."""

import pydicom
import pytest

from test_dicom_tags import qt_app, wait_until
from test_four_d import _cross_series_four_d
from test_mixed_study_recovery import corrupt_header
from test_multiframe_review import center, committed
from test_pacs_qml import scene
from test_source_integrity import scanned_ct
from test_workspace_integrity import finish
from test_workspace_persistence import draw_length, populated_app
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.local_import import LocalImportStore
from voxplane.core.workspace_document import load_referenced_series, read_document, source_manifest
from voxplane.core.workspace_state import dumps
from voxplane.i18n import message
from voxplane.model import ToolType


@pytest.fixture
def store():
    source_store = LocalImportStore()
    try:
        yield source_store
    finally:
        source_store.cleanup()


def _stack(folder, *, reused=False, kind="ct"):
    folder.mkdir()
    paths = [i.path for i in scanned_ct(folder).instances]
    first = pydicom.dcmread(paths[0])
    for index, path in enumerate(paths):
        ds = pydicom.dcmread(path)
        if index == 1:
            if kind != "spatial":
                ds.ImagePositionPatient = first.ImagePositionPatient
            if kind != "ordinal":
                ds.InstanceNumber = first.InstanceNumber
            if reused:
                ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = first.SOPInstanceUID
        if kind == "mr":
            ds.Modality = "MR"
            ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = pydicom.uid.MRImageStorage
        ds.PixelData = (900 + index * 200).to_bytes(2, "little") * (ds.Rows * ds.Columns)
        ds.save_as(path, enforce_file_format=True)
    if kind == "incomplete":
        paths[2].write_bytes(corrupt_header(paths[2].read_bytes()))
    snapshot = next(DicomFolderScanner().scan_files(paths, folder=folder, can_publish=lambda: False))
    return snapshot.series[0]


def _relocate(series, folder):
    folder.mkdir()
    return tuple(i.path.rename(folder / name) for i, name in zip(series.instances, ("Z.dcm", "A.dcm", "B.dcm")))


@pytest.mark.parametrize("kind", ["ct", "mr", "spatial", "ordinal", "incomplete", "legacy", "ambiguous"])
def test_renaming_keeps_only_unambiguous_saved_stack_order(store, tmp_path, kind):
    series = _stack(tmp_path / "input", kind=kind, reused=kind == "ambiguous")
    path = tmp_path / "session.voxworkspace"
    manifest = source_manifest(series, store, path)
    if kind in ("legacy", "ambiguous"):
        for signature in manifest["instances"]:
            signature.pop("content_digest")
    moved = _relocate(series, tmp_path / "relocated")
    result, missing = load_referenced_series({"series": [manifest]}, path, store, extra_paths=moved)
    if kind == "ambiguous":
        assert missing == [series.series_instance_uid] and not result.series
        return
    assert not missing
    restored, = result.series
    assert restored.series_instance_uid == series.series_instance_uid
    assert tuple(i.path for i in restored.instances) == moved
    assert restored.unreadable_instances == series.unreadable_instances


@pytest.mark.parametrize("bad", ["duplicate", "spatial", "ordinal", "phase"])
def test_saved_order_cannot_repeat_a_frame_or_override_scanned_geometry(store, tmp_path, bad):
    if bad == "phase":
        series = _cross_series_four_d(tmp_path / "input")[0]
    else:
        series = _stack(tmp_path / "input", kind=bad)
    path = tmp_path / "session.voxworkspace"
    manifest = source_manifest(series, store, path)
    frames = manifest["instances"]
    if bad == "duplicate":
        frames[1] = frames[0].copy()
    elif bad == "phase":
        manifest["phases"][0]["instances"].reverse()
    else:
        frames[0], frames[1] = frames[1], frames[0]
    with pytest.raises(ValueError) as raised:
        load_referenced_series({"series": [manifest]}, path, store)
    assert raised.value.args[0].key == "results.changedSource"


def test_saved_classic_ct_id_survives_a_capture_sorted_before_all_slices(store, tmp_path):
    from dataclasses import replace
    from voxplane.core.ct import legacy_classic_ct_uid
    from voxplane.core.series_import import merge_import_snapshot

    classic = scanned_ct(tmp_path)
    saved = legacy_classic_ct_uid(classic)
    assert saved and saved != classic.series_instance_uid
    first = pydicom.dcmread(classic.instances[0].path)
    first.SOPClassUID = first.file_meta.MediaStorageSOPClassUID = pydicom.uid.SecondaryCaptureImageStorage
    first.SOPInstanceUID = first.file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
    first.InstanceNumber = 0
    first.ImagePositionPatient = [0, 0, -1000]
    extra = tmp_path / "capture.dcm"
    first.save_as(extra, enforce_file_format=True)
    change = next(DicomFolderScanner().scan_files([extra], folder=tmp_path, can_publish=lambda: False))
    updated, = merge_import_snapshot(change, {saved: replace(classic, series_instance_uid=saved)}).series
    assert updated.instances[0].path == extra
    path = tmp_path / "archive.vxp"
    doc = {"series": [source_manifest(updated, store, path)]}
    loaded, missing = load_referenced_series(doc, path, store)
    assert not missing
    assert loaded.series == [updated]


def test_unsaved_capture_cannot_hide_a_saved_legacy_mr_echo_during_relocation(store, tmp_path):
    from test_mr import write_mr_series
    from voxplane.core.dicom_scanner import _build_series_record
    from voxplane.core.series_import import merge_import_snapshot

    folder = tmp_path / "echo"
    write_mr_series(folder, count=3, change=lambda ds, i: setattr(ds, "EchoTime", 50 if i < 2 else 10))
    paths = [folder / f"{n}.dcm" for n in range(3)]

    def scan(items):
        return next(DicomFolderScanner().scan_files(items, folder=folder, can_publish=lambda: False))

    old = _build_series_record(scan(paths[:2]).series[0].instances)
    catalog = {old.series_instance_uid: old}
    catalog.update((s.series_instance_uid, s) for s in merge_import_snapshot(scan(paths[2:]), catalog).series)
    assert len(catalog) == 2
    path = tmp_path / "echo.vxp"
    doc = {"series": [source_manifest(r, store, path) for r in catalog.values()]}
    capture = pydicom.dcmread(paths[0])
    capture.SOPClassUID = capture.file_meta.MediaStorageSOPClassUID = pydicom.uid.SecondaryCaptureImageStorage
    capture.SOPInstanceUID = capture.file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
    extra = folder / "unexpected.dcm"
    capture.save_as(extra, enforce_file_format=True)
    loaded, missing = load_referenced_series(doc, path, store, extra_paths=[extra])
    assert not missing
    assert {r.series_instance_uid: r for r in loaded.series} == catalog


def test_independent_series_reusing_an_sop_do_not_overwrite_each_other(store, tmp_path):
    first = _stack(tmp_path / "first")
    second = _stack(tmp_path / "second")
    for item in second.instances:
        ds = pydicom.dcmread(item.path)
        ds.SeriesInstanceUID = "2.25.444"
        ds.PixelData = (1000).to_bytes(2, "little") * (ds.Rows * ds.Columns)
        ds.save_as(item.path, enforce_file_format=True)
    second, = next(DicomFolderScanner().scan(tmp_path / "second", can_publish=lambda: False)).series
    path = tmp_path / "review.voxworkspace"
    records = [source_manifest(s, store, path) for s in (first, second)]
    result, missing = load_referenced_series({"series": records}, path, store)
    assert not missing
    assert {s.series_instance_uid: tuple(i.path for i in s.instances) for s in result.series} == {
        s.series_instance_uid: tuple(i.path for i in s.instances) for s in (first, second)}


def test_saved_phases_distinguish_reused_sops_by_series_and_content(store, tmp_path):
    folder = tmp_path / "cycle"
    records = _cross_series_four_d(folder)
    for record in records[1:]:
        for first, other in zip(records[0].instances, record.instances):
            ds = pydicom.dcmread(other.path)
            ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = first.sop_instance_uid
            ds.save_as(other.path, enforce_file_format=True)
    snapshot = next(DicomFolderScanner().scan(folder, can_publish=lambda: False))
    series = next(s for s in snapshot.series if s.series_instance_uid == records[1].series_instance_uid)
    assert len(series.phases) == 3
    path = tmp_path / "cycle.voxworkspace"
    manifest = source_manifest(series, store, path)
    assert len(manifest["instances"]) == 6
    result, missing = load_referenced_series({"series": [manifest]}, path, store)
    assert not missing
    restored, = result.series
    assert restored.instances == series.instances and restored.phases == series.phases
    for signature in manifest["instances"]:
        signature.pop("content_digest")
    result, missing = load_referenced_series({"series": [manifest]}, path, store)
    assert missing == [series.series_instance_uid] and not result.series


def test_duplicate_position_in_one_enhanced_file_cannot_reverse_physical_frames(store, tmp_path):
    from test_enhanced_ct import enhanced_ct_dataset, save_and_scan

    ds = enhanced_ct_dataset()
    ds.PerFrameFunctionalGroupsSequence[1].PlanePositionSequence[0].ImagePositionPatient = [10, 20, 4]
    _, snapshot = save_and_scan(tmp_path, ds)
    series = next(s for s in snapshot.series if s.instances[0].phase_value("TemporalPositionIndex") == 1)
    path = tmp_path / "enhanced.voxworkspace"
    manifest = source_manifest(series, store, path)
    frames = manifest["instances"]
    assert frames[1]["image_position_patient"] == frames[2]["image_position_patient"]
    frames[1], frames[2] = frames[2], frames[1]
    with pytest.raises(ValueError) as raised:
        load_referenced_series({"series": [manifest]}, path, store)
    assert raised.value.args[0].key == "results.changedSource"


def test_rejected_stack_order_keeps_open_workspace_and_reports_the_source_error(qt_app, tmp_path):
    app, _ = populated_app(tmp_path)
    try:
        doc = app.workspaceDocumentController
        current = app.workspaceController.activeViewport
        path = tmp_path / "session.voxworkspace"
        assert doc.save_to(path)
        finish(doc)
        record = read_document(path)
        record["series"][0]["instances"].reverse()
        invalid = tmp_path / "reordered.voxworkspace"
        invalid.write_bytes(dumps(record))
        assert doc.restore_from(invalid)
        wait_until(lambda: not doc.busy)
        assert doc.isError and doc.message == message("results.changedSource")
        assert app.workspaceController.activeViewport is current and current.imageSource
    finally:
        app.shutdown()


@pytest.mark.parametrize("reused", [False, True])
def test_relocated_tie_keeps_saved_image_and_reset_on_their_own_pixels(scene, tmp_path, reused):
    window, app, warnings = scene
    series = _stack(tmp_path / "input", reused=reused)
    panel, workspace = app.panelController, app.workspaceController
    assert panel._start_import([i.path for i in series.instances])
    wait_until(lambda: not panel.scanning)
    panel.openSeriesView(series.series_instance_uid, "2d")
    wait_until(lambda: workspace.activeViewport and committed(workspace.activeViewport, 0))
    view = workspace.activeViewport
    wait_until(lambda: 0 < center(window, view)[0] < 60)
    original = center(window, view)
    mid = draw_length(view)
    view.setSliceIndex(1)
    wait_until(lambda: committed(view, 1) and center(window, view)[0] > 120)
    saved = center(window, view)
    doc, path = app.workspaceDocumentController, tmp_path / "session.voxworkspace"
    assert doc.save_to(path)
    finish(doc)
    moved = _relocate(series, tmp_path / "relocated")
    assert doc.restore_from(path, extra_paths=moved)
    finish(doc)
    current = workspace.activeViewport
    wait_until(lambda: committed(current, 1))
    assert current.displayed_revision.path == str(moved[1])
    assert not current._measure_controller.visible_measurements
    wait_until(lambda: center(window, current) == saved)
    current.reset_tool_state(ToolType.SCROLL)
    wait_until(lambda: committed(current, 0))
    assert current.displayed_revision.path == str(moved[0])
    assert current._measure_controller.visible_measurements[0].measurement_id == mid
    wait_until(lambda: center(window, current) == original)
    assert not warnings, warnings
