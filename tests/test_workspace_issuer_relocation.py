"""A workspace can point to three same-UID files found in a new folder."""
import pytest
from pydicom import dcmread
from pydicom.dataset import Dataset

from isotome_core.errors import IsotomeValueError, error_code
from test_source_integrity import scanned_ct
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.local_import import LocalImportStore
from voxplane.core.workspace_document import load_referenced_series, source_manifest


def set_authority(path, oid):
    ds = dcmread(path)
    ds.IssuerOfPatientID = "SITE"
    if oid is None:
        del ds.IssuerOfPatientIDQualifiersSequence
    else:
        item = Dataset()
        item.UniversalEntityID = f"2.25.{oid}"
        item.UniversalEntityIDType = "ISO"
        ds.IssuerOfPatientIDQualifiersSequence = [item]
    ds.save_as(path, enforce_file_format=True)


@pytest.fixture
def relocated(tmp_path):
    paths = [frame.path for frame in scanned_ct(tmp_path).instances]
    for path in paths:
        set_authority(path, 1)
    scanner = DicomFolderScanner()
    series = next(scanner.scan_files(paths, folder=tmp_path, can_publish=lambda: False)).series[0]
    store = LocalImportStore(tmp_path / "cache")
    try:
        doc = tmp_path / "review.voxworkspace"
        record = source_manifest(series, store, doc)
        folder = tmp_path / "moved"
        folder.mkdir()
        moved = [path.rename(folder / f"{i}.dcm") for i, path in enumerate(paths)]
        yield record, doc, store, moved
    finally:
        store.cleanup()


@pytest.mark.parametrize("scopes", [(2, 1, 1), (1, 2, 1), (1, 1, 2), (None, 1, 2), (1, None, 2)])
def test_legacy_relink_rejects_conflicting_issuers_even_after_a_missing_one(relocated, scopes):
    record, doc, store, moved = relocated
    for signature in record["instances"]:
        del signature["content_digest"]
    for path, scope in zip(moved, scopes, strict=True):
        set_authority(path, scope)
    with pytest.raises(IsotomeValueError) as exc:
        load_referenced_series({"series": [record]}, doc, store, extra_paths=moved)
    assert error_code(exc.value) == "import.conflictingSeries"


@pytest.mark.parametrize("legacy", [True, False])
def test_qualified_sources_can_still_move(relocated, legacy):
    record, doc, store, moved = relocated
    if legacy:
        for signature in record["instances"]:
            del signature["content_digest"]
    restored, missing = load_referenced_series({"series": [record]}, doc, store, extra_paths=moved)
    assert not missing and len(restored.series) == 1
    assert {frame.path for frame in restored.series[0].instances} == set(moved)


def test_digests_reject_a_whole_replacement_even_with_consistent_issuers(relocated):
    record, doc, store, moved = relocated
    for path in moved:
        set_authority(path, 2)
    restored, missing = load_referenced_series({"series": [record]}, doc, store, extra_paths=moved)
    assert missing == [record["uid"]] and not restored.series
