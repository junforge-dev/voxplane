"""Guards for the optional transfer syntax benchmark. No optional encoder is required."""
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pydicom
from pydicom.uid import ExplicitVRLittleEndian, RLELossless


def _driver(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "manual"))
    import benchmark_lossless
    return benchmark_lossless


def test_six_repetitions_balance_each_syntax_for_every_view(monkeypatch):
    bench = _driver(monkeypatch)
    plan = list(bench.trials(6))
    assert len(plan) == 108 == len(set(plan))
    for view in ("2d", "mpr", "3d"):
        order = [name for _, requested, name in plan if requested == view]
        assert len(order) == 36
        for position in range(6):
            assert Counter(order[position::6]) == Counter(bench.SYNTAX.keys())
    assert {v for _, v, _ in plan[::18]} == {"2d", "mpr", "3d"}


def test_generated_series_share_pixels_and_physical_order(tmp_path, monkeypatch):
    bench = _driver(monkeypatch)
    monkeypatch.setattr(bench, "SYNTAX", {"original": ExplicitVRLittleEndian, "rle": RLELossless})
    cases = bench.generate(tmp_path, 3, None)
    assert [c["syntax"] for c in cases] == [ExplicitVRLittleEndian, RLELossless]
    assert len({c["pixel_sha256"] for c in cases}) == 1
    for item in cases:
        files = sorted((tmp_path / item["folder"]).glob("*.dcm"), reverse=True)
        assert len(files) == 3 and sum(p.stat().st_size for p in files) == item["bytes"]
        digest = sha256()
        for index, path in enumerate(files):
            ds = pydicom.dcmread(path)
            assert ds.file_meta.TransferSyntaxUID == item["syntax"]
            assert float(ds.ImagePositionPatient[2]) == index * .75
            pixels = ds.pixel_array
            assert pixels[0, 0] == 1024 + index and pixels[256, 256] == 1136
            digest.update(pixels.astype("<u2", copy=False).tobytes())
        assert digest.hexdigest() == item["pixel_sha256"]
