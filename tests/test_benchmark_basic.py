"""The native perf harness must use unambiguous synthetic pixels and real swaps."""
from pathlib import Path

import pydicom
import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_basic_images
    return benchmark_basic_images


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
