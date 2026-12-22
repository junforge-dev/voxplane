"""Keep the manual reader fixture valid up to the advertised 65535 slices."""
from pathlib import Path

import pydicom


def test_study_worker_uses_only_the_explicit_windows_test_graphics_directory(tmp_path, monkeypatch):
    import ctypes
    import os
    from manual import benchmark_study_worker as worker

    opened = []
    monkeypatch.setattr(os, "add_dll_directory", lambda folder: opened.append(folder) or folder,
                        raising=False)
    monkeypatch.setattr(ctypes, "WinDLL", lambda dll: opened.append(dll) or dll, raising=False)
    monkeypatch.delenv("VOXPLANE_TEST_OPENGL_DIR", raising=False)
    monkeypatch.setattr(worker.sys, "platform", "win32")
    assert worker.preload_test_graphics() is None
    monkeypatch.setenv("VOXPLANE_TEST_OPENGL_DIR", str(tmp_path))
    expected = [str(tmp_path), str(tmp_path / "opengl32.dll")]
    assert list(worker.preload_test_graphics()) == expected
    monkeypatch.setattr(worker.sys, "platform", "darwin")
    assert worker.preload_test_graphics() is None
    assert opened == expected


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
    from hashlib import sha256
    import zipfile

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study

    folder, archive, sizes = benchmark_study.make_case(tmp_path, 3)
    paths = sorted(folder.glob("*.dcm"), reverse=True)
    assert sizes == {"slices": 3, "unit": "a.u.", "dicom_bytes": sum(p.stat().st_size for p in paths),
                     "zip_bytes": archive.stat().st_size,
                     "concatenated_sha256": sha256(b"".join(p.read_bytes() for p in reversed(paths))).hexdigest()}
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


def test_study_rotates_views_and_balances_input_order_for_each_route(tmp_path, monkeypatch, capsys):
    import sys

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study as study

    seen = []
    routes = ["2d-mpr-3d", "2d-3d-mpr", "mpr", "3d"]

    def fake_read(source, count, route, shots, profile, *, baseline=None):
        assert baseline is None
        seen.append((route, source.name))
        steps = [dict(view=view, ms=100, unit="a.u.") for view in route.split("-")]
        steps[0]["from_drop_ms"] = 350
        return dict(slices=count, route=route, source="zip" if source.suffix else "folder",
                    import_ms=250, list_ms=200, steps=steps, sampled_rss_bytes=0)

    def fake_case(root, count, *, calibrated):
        assert not calibrated
        sizes = dict(slices=count, unit="a.u.", dicom_bytes=52_500_000, zip_bytes=30_000_000)
        return root/"folder", root/"test.zip", sizes

    monkeypatch.setattr(study, "make_case", fake_case)
    monkeypatch.setattr(study, "worker", fake_read)
    monkeypatch.setattr(sys, "argv", ["bench", str(tmp_path/"report.json"), "--repeats", "6",
                                      "--slices", "100", "--routes", *routes])
    study.main()
    output = capsys.readouterr().out
    assert output.count("folder 52.5 MB, n=6") == output.count("zip 30.0 MB, n=6") == len(routes)
    assert [route for route, _ in seen[::8]] == routes + routes[:2]
    for route in routes:
        names = [name for current, name in seen if current == route]
        assert len(names) == 12
        assert sorted(names[::2]) == ["folder"] * 3 + ["test.zip"] * 3
        assert all(a != b for a, b in zip(names[::2], names[1::2], strict=True))


def test_live_study_separates_usable_images_from_completed_imports(tmp_path, monkeypatch):
    import json
    import sys
    import pytest

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study as study

    seen = []

    def fake_case(root, count, *, calibrated):
        assert calibrated
        case = dict(slices=count, unit="HU", dicom_bytes=10**6, zip_bytes=10**5)
        return root / "folder", root / "study.zip", case

    def fake_read(source, count, route, shots, profile, *, baseline=None):
        assert baseline is None
        source = "zip" if source.suffix else "folder"
        seen.append((route, source, profile))
        item = dict(slices=count, source=source, route=route, sampled_rss_bytes=100)
        if route == "live":
            assert shots is None
            partial = len(seen) <= 4
            return dict(item, first_ms=100 if partial else 450, scan_ms=400, final_ms=470,
                        first_slices=24 if partial else count, partial=partial,
                        row_ms=80, list_ms=60, prepare_ms=50, unit="HU", gap_ms=10,
                        final_slice=6, same_source=True, overlays=0, rgb=[112] * 6)
        assert route == "2d"
        return dict(item, steps=[dict(view="2d", unit="HU", ms=100, from_drop_ms=500)],
                    import_ms=400, list_ms=60)

    output = tmp_path / "study.json"
    monkeypatch.setattr(study, "make_case", fake_case)
    monkeypatch.setattr(study, "worker", fake_read)
    monkeypatch.setattr(sys, "argv", ["bench", str(output), "--routes", "2d", "--slices", "100",
                                      "--repeats", "1", "--live-repeats", "2"])
    with pytest.raises(SystemExit):
        study.main()
    assert not seen and not output.exists()
    sys.argv.append("--hu")
    study.main()
    data = json.loads(output.read_text())
    assert [s["from_drop_ms"]["median"] for s in data["summary"]] == [500, 500]
    assert len(data["runs"]) == 2 and len(data["live"]["runs"]) == 4
    assert [src for route, src, _ in seen if route == "live"] == ["folder", "zip", "zip", "folder"]
    assert len({profile for _, _, profile in seen}) == 6
    assert len(data["live"]["summary"]) == 2
    for row in data["live"]["summary"]:
        assert row["first_ms"] == dict(n=2, median=275, low=100, high=450)
        assert row["scan_ms"]["median"] == 400 and row["partial"] == 1
    original = data["live"]["runs"][0]
    for change in [dict(first_ms=500), dict(rgb=[0] * 6), dict(unit="a.u."), dict(overlays=1),
                   dict(same_source=False), dict(final_slice=101), dict(first_slices=0)]:
        with pytest.raises(AssertionError):
            study.summarize_live([dict(original, **change)])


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
        check_mpr_grid(kind, 2000, (2000, 512), .75, .75)
        check_mpr_grid(kind, 3600, (3600, 512), .75, .75)
        check_mpr_grid(kind, 2000, (1024, 512), 1999 * .75 / 1023, .75, limit=1024)
        with pytest.raises(AssertionError):
            check_mpr_grid(kind, 2000, (1024, 512), .75, .75)
        with pytest.raises(AssertionError):
            check_mpr_grid(kind, 2000, (1024, 512), 1999 * .75 / 1023, .75)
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


def test_preparation_timer_forwards_arguments_and_restores_store(monkeypatch):
    import pytest

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study_worker as worker

    class Inputs:
        def prepare(self, paths, *, cancelled):
            if cancelled():
                raise RuntimeError("cancelled")
            return paths

    store = Inputs()
    paths = ("1.dcm", "2.dcm")
    clock = iter((1.5, 1.75, 4.0))
    monkeypatch.setattr(worker, "perf_counter", lambda: next(clock))
    with worker.observe_preparation(store) as timings:
        assert store.prepare(paths, cancelled=lambda: False) is paths
    assert timings == [(1.5, 1.75)]
    assert "prepare" not in vars(store)
    with pytest.raises(RuntimeError, match="cancelled"), worker.observe_preparation(store) as timings:
        store.prepare(paths, cancelled=lambda: True)
    assert not timings and "prepare" not in vars(store)


def test_console_report_distinguishes_first_view_and_reuse(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study as study

    case = dict(slices=3600, dicom_bytes=1890599124, zip_bytes=1079100116)
    rows = [
        dict(slices=3600, source="zip", route="2d-mpr-3d", list_ms=200, import_ms=1500,
             prepare_ms=500, catalogue_ms=990, sampled_rss_bytes=4350000000,
             steps=[dict(view="2d", ms=200, from_drop_ms=1700),
                    dict(view="mpr", ms=3100, reused_volume=False),
                    dict(view="3d", ms=1300, reused_volume=True,
                         texture=[512, 512, 2048], preview=True)])
    ]
    summary = study.summarize(rows)
    assert summary[0]["prepare_ms"]["median"] == 500
    assert summary[0]["catalogue_ms"]["median"] == 990
    text = study.format_summary([case], summary)
    assert "1079.1 MB" in text and "1890.6 MB" not in text
    assert "2D 1.700 s" in text and "2D 0.200 s" not in text
    assert "2D -> MPR 3.100 s" in text and "MPR -> 3D 1.300 s" in text
    assert "preview 512x512x2048" in text and "4.35 GB" in text
    assert "n=1" in text

    import pytest

    # Mixing GPU texture resolutions must not produce a single "3D" measurement.
    other = dict(rows[0], steps=[*rows[0]["steps"][:-1],
                                dict(rows[0]["steps"][-1], texture=[512, 512, 3600], preview=False)])
    with pytest.raises(ValueError, match="resolution changed"):
        study.summarize([*rows, other])


def test_console_preserves_single_file_and_codec_sizes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study as study

    def sample(source, count):
        return dict(slices=count, source=source, route="2d", list_ms=50, import_ms=80,
                    prepare_ms=0.095, sampled_rss_bytes=900_000_000, steps=[dict(view="2d", ms=120, from_drop_ms=200)])

    singles = [dict(name="one", frames=1, bytes=525160), dict(name="rle", frames=1, bytes=293104)]
    single_rows = study.summarize([sample("one", 1), sample("rle", 1)])
    text = study.format_summary(singles, single_rows)
    assert "one.dcm 0.53 MB" in text and "rle.dcm 0.29 MB" in text
    assert text.count("1 frame,") == 2 and text.count("2D 0.200 s") == 2
    assert text.count("input prep <0.001 s") == 2

    series = [dict(name="jls", slices=100, bytes=25_200_000),
              dict(name="htj2k", slices=100, bytes=26_900_000)]
    text = study.format_summary(series, study.summarize([sample("htj2k", 100), sample("jls", 100)]))
    assert "100 slices, htj2k 26.9 MB" in text and "100 slices, jls 25.2 MB" in text


def test_study_distinguishes_declared_hu_from_legacy_units(tmp_path, monkeypatch):
    from hashlib import sha256
    import zipfile
    from voxplane.core.dicom_scanner import DicomFolderScanner
    from voxplane.core.volume_manager import VolumeManager

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    from benchmark_study import make_case

    for calibrated, unit in ((True, "HU"), (False, "a.u.")):
        folder, archive, info = make_case(tmp_path / ("hu" if calibrated else "legacy"), 3, calibrated=calibrated)
        files = sorted(folder.glob("*.dcm"))
        assert info["concatenated_sha256"] == sha256(b"".join(f.read_bytes() for f in files)).hexdigest()
        with zipfile.ZipFile(archive) as zipped:
            assert all(zipped.read(f.name) == f.read_bytes() for f in files)
        snapshot = list(DicomFolderScanner().scan_files(files, folder=folder))[-1]
        loaded = VolumeManager().get_or_build(snapshot.series[0])
        assert loaded.pixel_value_meta.unit == info["unit"] == unit
        assert loaded.modality_pixels[:, 256, 256].tolist() == [112, 112, 112]


def test_longest_stack_balances_build_and_input_order_in_independent_profiles(tmp_path, monkeypatch):
    from collections import Counter
    import json
    import sys

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study as study

    seen = []
    reference = tmp_path / "ref"
    output = tmp_path / "result.json"
    monkeypatch.setattr(study, "reference_revisions", lambda root: {"viewer": "a"*40, "isotome": "b"*40})

    def make_case(root, count, *, calibrated):
        assert calibrated
        return root/"ct", root/"ct.zip", dict(slices=count, unit="HU", dicom_bytes=count*999, zip_bytes=count*222)

    def read(source, count, route, shots, profile, *, baseline=None):
        assert baseline in (None, reference.resolve())
        seen.append((source, count, route, profile, baseline is not None))
        steps = [dict(view=v, ms=10, unit="HU") for v in route.split("-")]
        steps[0]["from_drop_ms"] = 135 if baseline else 129
        return dict(slices=count, route=route, source="zip" if source.suffix else "folder",
                    import_ms=110, list_ms=90, steps=steps, sampled_rss_bytes=2000)

    routes = ["mpr", "2d-mpr", "3d"]
    monkeypatch.setattr(study, "worker", read)
    monkeypatch.setattr(study, "make_case", make_case)
    monkeypatch.setattr(sys, "argv", ["bench", str(output), "--slices", "90", "32", "--repeats", "4",
                                      "--routes", *routes, "--hu", "--reference", str(reference)])
    study.main()
    data = json.loads(output.read_text())
    assert len(data["runs"]) == 48 and len(data["reference"]["runs"]) == 24
    assert len({r[3] for r in seen}) == len(seen) == 72
    assert all(not r[4] and r[1] == 32 for r in seen[48:])
    for left, right in zip(seen[:48:2], seen[1:48:2], strict=True):
        assert left[:3] == right[:3] and left[4] != right[4]
    for prior, cohort in enumerate((data, data["reference"])):
        actual = [(i, r) for i, r in enumerate(seen[:48]) if r[4] == bool(prior)]
        for (i, r), row in zip(actual, cohort["runs"][:24], strict=True):
            assert row["route"] == r[2] and row["slices"] == r[1]
            assert row["source"] == ("zip" if r[0].suffix else "folder")
            assert (row["repeat"], row["source_order"], row["build_order"]) == (i//12 + 1, i//2 % 2 + 1, i%2 + 1)
        for route in routes:
            for medium in ("folder", "zip"):
                subset = [row for row in cohort["runs"][:24] if row["route"] == route and row["source"] == medium]
                assert Counter((s["source_order"], s["build_order"]) for s in subset) == {
                    (1, 1): 1, (1, 2): 1, (2, 1): 1, (2, 2): 1}


def test_comparison_refuses_mismatched_kernel_or_wrong_import_location(tmp_path, monkeypatch):
    import pytest
    import subprocess

    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_study as study
    from benchmark_study_worker import verify_reference

    for part in ("voxplane", "isotome"):
        (tmp_path / part / ".git").mkdir(parents=True)

    def output(argv, **kwargs):
        if "rev-parse" in argv:
            return ("9" if Path(argv[2]).name == "isotome" else "8") * 40 + "\n"
        return ""

    monkeypatch.setattr(subprocess, "check_output", output)
    (tmp_path/"voxplane"/"pyproject.toml").write_text("[tool.uv.sources]\n" + "".join(
        f'isotome-{part} = {{rev = "' + ("7" if part == "core" else "9")*40 + '"}\n'
        for part in ("core", "pacs", "ai")))
    with pytest.raises(ValueError, match="kernel"):
        study.reference_revisions(tmp_path)
    with pytest.raises(RuntimeError, match="wrong voxplane"):
        verify_reference(tmp_path)
