"""Keep the manual reader fixture valid up to the advertised 65535 slices."""
from pathlib import Path

import pydicom


def test_reader_source_indices_above_uint16_arithmetic_limit(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_volume_assembly as bench
    # Generate just the boundary frames but use the real encoding and save path.
    slices = 65535
    indices = [0, 3855, 3856, 8192, slices - 1]
    monkeypatch.setattr(bench, "range", lambda n: indices, raising=False)
    frames = bench.generate_case(tmp_path, "ct", slices, 16)
    assert len(frames) == len(indices)
    for z, path in zip(indices, frames):
        ds = pydicom.dcmread(path)
        assert ds.InstanceNumber == slices - z
        assert ds.pixel_array[7, 12] == (12 * 3 + 7 * 7 + z * 17) % 8192


def test_mapped_arrays_are_reported_once_even_for_aliased_domains(monkeypatch):
    import mmap
    from types import SimpleNamespace
    import numpy as np

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_volume_assembly as bench

    buf = mmap.mmap(-1, 4096)
    plane = np.ndarray((32, 32), np.float32, buffer=buf)
    volume = SimpleNamespace(modality_pixels=plane, source_pixels=plane.view(), suv_pixels=np.zeros_like(plane))
    assert bench.mapped_pixel_bytes(volume) == 4096


def test_study_inputs_match_byte_for_byte_and_use_physical_order(tmp_path, monkeypatch):
    import zipfile

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study

    folder, archive, sizes = benchmark_study.make_case(tmp_path, 3)
    paths = sorted(folder.glob("*.dcm"), reverse=True)
    assert sizes == {"slices": 3, "dicom_bytes": sum(p.stat().st_size for p in paths),
                     "zip_bytes": archive.stat().st_size}
    assert 0 < sizes["zip_bytes"] < sizes["dicom_bytes"]
    with zipfile.ZipFile(archive) as source:
        assert len(source.namelist()) == len(paths) == 3
        for z, path in enumerate(paths):
            assert source.read(path.name) == path.read_bytes()
            ds = pydicom.dcmread(path)
            plane = ds.pixel_array.astype("int32") + int(ds.RescaleIntercept)
            assert float(ds.ImagePositionPatient[2]) == z * .75
            assert plane[0, 0] == z and plane[256, 256] == 112


def test_study_summary_separates_routes_and_preserves_slow_first_run(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    from benchmark_study import summarize

    def record(source, route, elapsed):
        steps = [{"view": kind, "ms": elapsed + i} for i, kind in enumerate(route.split("-"))]
        steps[0]["from_drop_ms"] = elapsed + 5
        return dict(slices=100, source=source, route=route, import_ms=5, list_ms=2,
                    sampled_rss_bytes=65536, steps=steps)

    rows = [record("folder", "2d-3d-mpr", n) for n in (9000, 8, 10)]
    rows.extend([record("folder", "2d-mpr-3d", 50), record("zip", "2d-3d-mpr", 60)])
    summary = summarize(rows)
    assert len(summary) == 3
    assert summary[0]["from_drop_ms"] == {"low": 13, "median": 15, "high": 9005, "n": 3}
    assert [s["3d_ms"]["median"] for s in summary] == [11, 52, 61]


def test_study_rotates_views_and_balances_input_order_for_each_route(tmp_path, monkeypatch):
    import sys

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study as study

    seen = []
    routes = ["2d-mpr-3d", "2d-3d-mpr", "mpr", "3d"]
    def fake_read(source, count, route, shots, profile):
        seen.append((route, source.name))
        return dict(source=source.name, import_ms=1, steps=[], sampled_rss_bytes=0)

    monkeypatch.setattr(study, "make_case", lambda root, count: (root/"folder", root/"test.zip", {}))
    monkeypatch.setattr(study, "worker", fake_read)
    monkeypatch.setattr(study, "summarize", lambda rows: [])
    monkeypatch.setattr(sys, "argv", ["bench", str(tmp_path/"report.json"), "--repeats", "6",
                                      "--slices", "100", "--routes", *routes])
    study.main()
    assert [route for route, _ in seen[::8]] == routes + routes[:2]
    for route in routes:
        names = [name for current, name in seen if current == route]
        assert len(names) == 12
        assert sorted(names[::2]) == ["folder"] * 3 + ["test.zip"] * 3
        assert all(a != b for a, b in zip(names[::2], names[1::2], strict=True))


def test_benchmark_single_dicoms_are_not_archives(tmp_path, monkeypatch):
    import numpy as np

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    from benchmark_individual import cases
    from benchmark_study_worker import source_kind

    files = list(cases(tmp_path, 3))
    assert [count for _, count in files] == [1, 1, 3]
    assert all(source_kind(path) == "dicom" for path, _ in files)
    assert source_kind(tmp_path / "ct.zip") == "zip"
    assert source_kind(tmp_path / "ct") == "folder"
    first, rle, enhanced = (pydicom.dcmread(path) for path, _ in files)
    assert not first.file_meta.TransferSyntaxUID.is_compressed
    assert rle.file_meta.TransferSyntaxUID == pydicom.uid.RLELossless
    assert enhanced.SOPClassUID == pydicom.uid.EnhancedCTImageStorage
    np.testing.assert_array_equal(first.pixel_array, rle.pixel_array)
    np.testing.assert_array_equal(first.pixel_array, enhanced.pixel_array[0])
    np.testing.assert_array_equal(enhanced.pixel_array[:, 0, 0], [1024, 1025, 1026])


def test_benchmark_long_mpr_preserves_full_physical_length(monkeypatch):
    import pytest

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    from benchmark_study_worker import check_mpr_grid

    for kind in ("coronal", "sagittal"):
        check_mpr_grid(kind, 2000, (1024, 512), 1999 * .75 / 1023, .75)
        with pytest.raises(AssertionError):
            check_mpr_grid(kind, 2000, (1024, 512), .75, .75)
        with pytest.raises(AssertionError):
            check_mpr_grid(kind, 2000, (2000, 512), .75, .75)
    check_mpr_grid("axial", 2000, (512, 512), .75, .75)
    check_mpr_grid("coronal", 1000, (1000, 512), .75, .75)


def test_benchmark_stops_on_unexpected_view_and_filters_synthetic_input(monkeypatch):
    import pytest
    from PySide6.QtCore import QEvent, QObject

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    from benchmark_study_worker import observe_route

    window = QObject()
    guard = observe_route(window)
    guard.expect("2d")
    guard.created("series", "2d")
    guard.verify("2d")
    for event_type in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel, QEvent.TouchBegin):
        assert guard.eventFilter(window, QEvent(event_type))
    assert not guard.eventFilter(window, QEvent(QEvent.User))
    assert guard.blocked == 4
    guard.expect("3d")
    guard.created("series", "3d")
    guard.created("series", "montage")
    with pytest.raises(RuntimeError, match="montage"):
        guard.verify("montage")
