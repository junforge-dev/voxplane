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
