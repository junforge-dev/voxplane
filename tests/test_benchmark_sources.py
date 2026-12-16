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
