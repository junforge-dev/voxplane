"""The native perf harness must use unambiguous synthetic pixels and real swaps."""
from pathlib import Path
import sys

import pydicom
import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_basic_images
    return benchmark_basic_images


def test_sample_process_tracks_the_worker_behind_a_launcher(tmp_path, bench):
    # Windows venv launchers wait for the real interpreter. Reproduce that
    # process tree on every platform, with a measurable allocation in the leaf.
    worker = tmp_path / "payload.py"
    worker.write_text(
        "import sys, time\n"
        f"sys.path.insert(0, {str(Path(bench.__file__).parent)!r})\n"
        "from benchmark_study_worker import report_worker_pid\n"
        "report_worker_pid()\n"
        "payload = bytearray(b'x') * (48 * 1024**2)\n"
        "time.sleep(.5)\n"
        "print('{}')\n", encoding="utf8")
    launcher = "import subprocess, sys; sys.exit(subprocess.call([sys.executable, sys.argv[1]]))"
    run = bench.benchmark_study.sample_process(
        [sys.executable, "-c", launcher, str(worker)], tmp_path, "launcher")
    assert run["sampled_rss_bytes"] >= 48 * 1024**2
    assert run["worker_is_child"] is True


def test_sample_process_refuses_to_guess_when_worker_is_missing(tmp_path, bench):
    with pytest.raises(RuntimeError, match="worker RSS"):
        bench.benchmark_study.sample_process(
            [sys.executable, "-c", "print('{}')"], tmp_path, "missing")


@pytest.mark.parametrize("kind", ["dx", "es", "us", "xa", "mr", "petct"])
def test_probe_data_has_independent_frame_markers(tmp_path, bench, kind):
    source, count, size = bench.create_input(tmp_path, kind, small=True)
    paths = list(source.rglob("*.dcm")) if source.is_dir() else [source]
    assert size == sum(p.stat().st_size for p in paths)
    ds = [pydicom.dcmread(p) for p in paths]
    if kind == "petct":
        assert {d.Modality for d in ds} == {"CT", "PT"}
        assert len(ds) == count * 2 and len({d.FrameOfReferenceUID for d in ds}) == 1
        assert all(d.RescaleType == "HU" for d in ds if d.Modality == "CT")
        for d in ds:
            pixels = d.pixel_array
            assert pixels[d.Rows // 3, d.Columns // 3] == 0
            assert pixels[d.Rows // 3, d.Columns * 2 // 3] == 65535
        return
    assert len(ds) == (count if kind in {"es", "mr"} else 1)
    assert all(d.file_meta.TransferSyntaxUID == pydicom.uid.ExplicitVRLittleEndian for d in ds)
    for item in ds:
        frames = item.pixel_array
        if kind not in ("us", "xa"):
            frames = frames[None, ...]
        for i, frame in enumerate(frames):
            index = i if kind in {"us", "xa"} else int(item.InstanceNumber) - 1
            y, x = frame.shape[:2]
            for column in (x // 3, x * 2 // 3):
                sample = frame[y // 2, column]
                level = 20 + index % 200 if column < x // 2 else 40 + 120 * (index // 200)
                if kind == "es":
                    assert tuple(sample) == (level, 255 - level, 87)
                else:
                    assert sample == round(level * (2 ** item.BitsStored - 1) / 255)
    assert sum(int(getattr(d, "NumberOfFrames", 1)) for d in ds) == count


def test_spatial_color_probe_has_independent_pixel_and_location_indices(bench, tmp_path):
    source, count, size = bench.create_input(tmp_path, "sc-rgb", small=True)
    assert source.stat().st_size == size
    ds = pydicom.dcmread(source)
    assert ds.SOPClassUID == pydicom.uid.MultiFrameTrueColorSecondaryCaptureImageStorage
    assert ds.Modality == "XC" and ds.NumberOfFrames == count == 8
    assert ds.FrameIncrementPointer == 0x00182005 and "FrameTime" not in ds
    assert list(ds.SliceLocationVector) == list(range(count))
    assert len(ds.PerFrameFunctionalGroupsSequence) == count
    for i, pixels in enumerate(ds.pixel_array):
        plane, = ds.PerFrameFunctionalGroupsSequence[i].PlanePositionSequence
        assert plane.ImagePositionPatient[2] == count - i
        left = pixels[ds.Rows // 2, ds.Columns // 3]
        right = pixels[ds.Rows // 2, 2 * ds.Columns // 3]
        assert tuple(left) == (30, i, 255 - i)
        assert tuple(right) == (255 - i, i, 30)


def test_profile_separates_source_checks_and_color_reads_and_restores_hooks(bench, tmp_path):
    from benchmark_image_phases import profile_sources
    from isotome_core import dicom_loader, dicom_scanner, pixel_codecs, source_identity

    source, count, _ = bench.create_input(tmp_path, "sc-rgb", small=True)
    loader = dicom_loader.DicomLoader()
    originals = (dicom_scanner._read_frames, source_identity.file_revision,
                 pixel_codecs.decode_pixels, dicom_loader.DicomLoader.read_frame)
    with profile_sources() as snapshot:
        assert len(dicom_scanner._read_frames(source)) == count
        scan = snapshot()
        assert scan["scan"]["calls"] == 1 and scan["revision"]["calls"] == 2
        assert "decode" not in scan and snapshot() == {}
        _, pixels = loader.read_frame(source, 2)
        assert pixels.shape[-1] == 3
        cold = snapshot()
        assert cold["revision"]["calls"] >= 2 and cold["decode"]["calls"] == 1
        assert cold["load"]["ms"] >= cold["decode"]["ms"] >= 0
        loader.read_frame(source, 2)
        warm = snapshot()
        assert warm["revision"]["calls"] and "decode" not in warm
        assert str(tmp_path) not in str((scan, cold, warm))
    assert originals == (dicom_scanner._read_frames, source_identity.file_revision,
                         pixel_codecs.decode_pixels, dicom_loader.DicomLoader.read_frame)


def test_profile_separates_cine_display_work_and_restores_static_methods(bench, tmp_path):
    from benchmark_image_phases import profile_sources
    from isotome_core import scalar_display
    from isotome_core.dicom_loader import DicomLoader
    from voxplane.model import WindowLevel
    from voxplane.ui.workers import dicom_render_worker as worker

    source, _, _ = bench.create_input(tmp_path, "xa", small=True)
    originals = (DicomLoader.apply_window, DicomLoader.rescale_pixels, worker.pixel_fingerprint)
    scalar_functions = scalar_display.pack_scalar, scalar_display.resample_display
    loader = DicomLoader()
    with profile_sources(presentation=True) as snapshot:
        header, values = loader.read_frame(source, 1)
        loaded = loader.load_dataset(header, None, False, modality_pixels=values)
        fingerprint = worker.pixel_fingerprint(loaded.modality_pixel)
        work = snapshot()
        for label in ("load", "decode", "rescale", "prepare_display", "window", "fingerprint"):
            assert work[label]["calls"] == 1 and work[label]["ms"] >= 0
        frame = scalar_display.ScalarDisplayFrame(loaded.modality_pixel, WindowLevel(1000, 2000))
        scalar_display.pack_scalar(frame.pixels)
        scalar_display.resample_display(frame, 15, 19)
        draw = snapshot()
        for label in ("pack", "resample"):
            assert draw[label]["calls"] == 1 and draw[label]["ms"] >= 0
        assert draw["resample"]["ms"] >= draw["window"]["ms"]
        assert fingerprint not in str(work) and str(source) not in str(work)
        assert snapshot() == {}
    assert originals == (loader.apply_window, loader.rescale_pixels, worker.pixel_fingerprint)
    assert scalar_functions == (scalar_display.pack_scalar, scalar_display.resample_display)


def test_profile_reports_digest_fallback_without_recording_the_digest(bench, tmp_path, monkeypatch):
    from benchmark_image_phases import profile_sources
    from isotome_core import source_identity

    real = source_identity.file_revision
    sample = tmp_path / "sample"
    sample.write_bytes(b"123")
    monkeypatch.setattr(source_identity, "file_revision",
                        lambda p: real(p)._replace(change="private-content-hash"))
    with pytest.raises(FileNotFoundError), profile_sources() as snapshot:
        source_identity.file_revision(sample)
        stats = snapshot()
        assert stats["digest"]["calls"] == 1 and "private-content-hash" not in str(stats)
        source_identity.file_revision(tmp_path / "absent")
    assert source_identity.file_revision(sample).change == "private-content-hash"


def test_seeks_are_reproducible_and_missing_swaps_are_rejected(bench):
    indices = bench.seeks(300, 0)
    assert len(indices) == len(set(indices)) == 24 and 0 not in indices
    assert indices == bench.seeks(300, 0)
    assert bench.display_fps([(1, .01), (2, .06), (3, .1)], [.03, .05, .08, .13]) == pytest.approx(20)
    with pytest.raises(AssertionError):
        bench.display_fps([(1, .01), (2, .06), (3, .1)], [.03, .05, .13])
    with pytest.raises(AssertionError):
        bench.display_fps([(1, .01), (3, .1)], [.03, .13])


def test_gray_reader_control_has_known_frames_and_no_spatial_assumptions(bench, tmp_path):
    import check_slicer_basic as check

    files = check.generate(tmp_path)
    assert len(files) == 16
    for path in files:
        ds = pydicom.dcmread(path)
        assert ds.Modality in ("US", "XA", "RF", "OT")
        assert "ImagePositionPatient" not in ds
        check.verify(path, ds.pixel_array)
        with pytest.raises(AssertionError):
            check.verify(path, ds.pixel_array[::-1])


def test_profile_splits_file_identity_cost_and_only_logs_durations(bench, tmp_path):
    from benchmark_image_phases import profile_sources
    from isotome_core import source_identity
    import os

    sample = tmp_path / "private-frame.dcm"
    sample.write_bytes(b"123")

    def hooks():
        return (Path.open, Path.stat, source_identity.fstat,
                source_identity._windows_path_stat, source_identity._windows_change)

    original = hooks()
    with profile_sources() as snapshot:
        with sample.open("rb") as stream:
            revision = source_identity.file_revision(sample, stream=stream)
        groups = snapshot()
        assert groups["open"]["calls"] == 1
        # On Windows an open frame uses an independent attribute-only handle.
        path_query = "attribute_stat" if os.name == "nt" else "stat"
        assert groups[path_query]["calls"] == 1
        assert groups.get("same_file", groups.get("fstat", {}))["calls"] == 1
        assert groups["revision"]["calls"] == 1
        if os.name == "nt":
            assert groups["windows_change"]["calls"] == 1
        assert all(set(values) == {"calls", "ms", "max_ms"} for values in groups.values())
        assert revision.path not in str(groups)
        assert snapshot() == {}
    assert hooks() == original


def test_profile_keeps_window_static_and_observes_software_resampling(bench):
    import numpy as np
    from benchmark_image_phases import profile_sources
    from isotome_core import dicom_loader, scalar_display
    from voxplane.model import WindowLevel

    pixels = np.arange(16, dtype="float32").reshape(4, 4)
    loader = dicom_loader.DicomLoader()
    window = WindowLevel(8, 16)
    frame = scalar_display.ScalarDisplayFrame(pixels, window)
    reference = loader.apply_window(pixels, window, False)
    original = loader.apply_window
    with profile_sources() as snapshot:
        np.testing.assert_array_equal(loader.apply_window(pixels, window, False), reference)
        scalar_display.resample_display(frame, 8, 8)
        groups = snapshot()
        assert groups["window"]["calls"] >= 1 and groups["resample"]["calls"] == 1
    assert loader.apply_window is original


def test_profile_splits_independent_attribute_handle_and_restores_hooks(bench, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from benchmark_image_phases import profile_sources
    from isotome_core import source_identity

    native = SimpleNamespace(CreateFile=lambda *a: 14, CloseHandle=lambda h: None, OPEN_EXISTING=3, NULL=0)
    runtime = SimpleNamespace(open_osfhandle=lambda h, flags: 30)
    handles = SimpleNamespace(name="nt", fstat=lambda fd: 37, close=lambda fd: None, O_RDONLY=0)
    monkeypatch.setitem(sys.modules, "_winapi", native)
    monkeypatch.setitem(sys.modules, "msvcrt", runtime)
    monkeypatch.setattr(source_identity, "os", handles)
    original = (native.CreateFile, runtime.open_osfhandle, handles.fstat, handles.close)
    events = []
    with profile_sources(timeline=events) as snapshot:
        handles.fstat(17)  # Unrelated work must not be attributed to the image.
        assert snapshot() == {}
        assert source_identity._windows_path_stat(tmp_path / "sensitive.dcm") == 37
        groups = snapshot()
    assert original == (native.CreateFile, runtime.open_osfhandle, handles.fstat, handles.close)
    expected = ["attribute_open", "attribute_adopt", "attribute_fstat", "attribute_close", "attribute_stat"]
    assert list(groups) == expected and all(group["calls"] == 1 for group in groups.values())
    assert [e["phase"] for e in events] == expected
    assert all(set(e) == {"phase", "thread", "start_ms", "wall_ms", "cpu_ms"} for e in events)
    assert all(e["thread"] == 0 and min(e["wall_ms"], e["cpu_ms"], e["start_ms"]) >= 0 for e in events)
    assert "sensitive" not in str(events)


def test_profile_keeps_inner_read_timing_and_thread_order_across_snapshots(bench, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from benchmark_image_phases import profile_sources
    from isotome_core.dicom_loader import DicomLoader

    source, _, _ = bench.create_input(tmp_path, "sc-rgb", small=True)
    events = []
    with ThreadPoolExecutor(max_workers=1) as pool, profile_sources(timeline=events) as snapshot:
        loader = DicomLoader()
        for index in (1, 2):
            pool.submit(loader.read_frame, source, index).result()
            groups = snapshot()
            assert groups["load"]["calls"] == groups["read_frame"]["calls"] == 1
            assert groups["load"]["ms"] >= groups["read_frame"]["ms"]
    assert [e["thread"] for e in events if e["phase"] == "load"] == [1, 1]
    assert str(source) not in str(events)


def test_second_capture_can_start_with_the_candidate(bench, tmp_path, monkeypatch):
    calls = []
    ref = tmp_path / "ref"

    def run(source, count, kind, reference):
        calls.append(reference)
        return {"outcome": "shown"}

    monkeypatch.setattr(bench, "sample", run)
    monkeypatch.setattr(sys, "argv", ["benchmark", str(tmp_path / "data.jsonl"), "--cases", "sc-rgb",
                                    "--small", "--reference", str(ref), "--repeats", "2", "--candidate-first"])
    bench.main()
    assert calls == [None, ref.resolve(), ref.resolve(), None]
