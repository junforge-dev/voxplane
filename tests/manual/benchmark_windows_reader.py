"""Measure large SC reader lifetime on freshly generated Windows files only.

Changes one test child's data opens. The application, installed kernel,
live path queries, journal checks, decoder and pixel assertions are unmodified.
A retained reader is a diagnostic only. The shipping reader releases its file
after each request, including on failures.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import get_ident
from time import perf_counter
from unittest.mock import patch

MODES = ("normal", "random", "shared", "kept")
STAT_MODES = ("normal", "random", "stat", "stat-random")


def orders(cycles, modes=MODES):
    """Balance launch position and the mode preceding each process on the same file."""
    for cycle in range(cycles):
        for i in range(4):
            offset = i if cycle % 2 == 0 else 3 - i
            yield tuple(modes[(j + offset) % 4] for j in (0, 1, 3, 2))


@contextmanager
def path_query(module, ordinary):
    """Replace just the attribute-only query with a fresh Path.stat each time."""
    if not ordinary:
        yield
    else:
        with patch.object(module, "_windows_path_stat", lambda path: path.stat()):
            yield


def open_for_read(path, mode):
    if mode == "normal":
        return path.open("rb")
    if mode == "random":
        return open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_RANDOM))
    from _winapi import CloseHandle, CreateFile, NULL, OPEN_EXISTING
    from msvcrt import open_osfhandle

    def share(p, flags):
        # GENERIC_READ, SHARE_READ | SHARE_WRITE | SHARE_DELETE.
        handle = CreateFile(p, 0x80000000, 7, NULL, OPEN_EXISTING, 0, NULL)
        try:
            return open_osfhandle(handle, os.O_RDONLY | os.O_NOINHERIT)
        except BaseException:
            CloseHandle(handle)
            raise

    assert mode in ("shared", "kept")
    return open(path, "rb", buffering=0, opener=share)


@contextmanager
def frame_streams(loader, source, mode, *, opener=open_for_read):
    """Limit the substitution to read_frame on *one* generated file."""
    assert mode in MODES
    # Local import resolves the source (including Windows short names).
    # Resolve once, outside the timed jumps. Keep the exact path passed by the scanner.
    spellings = (source, source.resolve(strict=True))
    stats = dict(reads=0, open_ms=[], close_ms=[])
    retained, owner = None, None

    def close(stream):
        start = perf_counter()
        stream.close()
        stats["close_ms"].append(round((perf_counter() - start) * 1000, 3))

    class CapturePath(type(source)):
        @contextmanager
        def open(self, access="r", *args, **kwargs):
            nonlocal retained, owner
            assert access == "rb" and not args and not kwargs and self in spellings
            stats["reads"] += 1
            if retained is None:
                start = perf_counter()
                stream = opener(Path(self), mode)
                stats["open_ms"].append(round((perf_counter() - start) * 1000, 3))
                if mode == "kept":
                    retained, owner = stream, get_ident()
            else:
                assert mode == "kept" and get_ident() == owner
                stream = retained
                stream.seek(0)
            try:
                yield stream
            finally:
                if mode != "kept":
                    close(stream)

    real_read = loader.read_frame

    def read(self, instance_path, *args, **kwargs):
        if instance_path in spellings:
            instance_path = CapturePath(instance_path)
        return real_read(self, instance_path, *args, **kwargs)

    try:
        with patch.object(loader, "read_frame", read):
            yield stats
    finally:
        if retained is not None:
            close(retained)


def observe(source, count, mode):
    from isotome_core import source_identity
    from isotome_core.dicom_loader import DicomLoader
    from benchmark_windows_cleanup import observe_capture

    start = perf_counter()
    direct = mode in ("stat", "stat-random")
    reader = {"stat": "normal", "stat-random": "random"}.get(mode, mode)
    with frame_streams(DicomLoader, source, reader) as stats, path_query(source_identity, direct):
        data = observe_capture(source, count, False, path_stat=direct)
    # Account for the final close even when it falls outside the timed jumps.
    data["wall_including_close_ms"] = round((perf_counter() - start) * 1000, 3)
    assert stats["reads"] == 26, stats
    assert len(stats["open_ms"]) == len(stats["close_ms"]) == (1 if mode == "kept" else 26)
    assert data["outcome"] == "shown" and len(data["seeks_ms"]) == 24
    data.update(mode=mode, reader=stats)
    return data


def compare(output, cycles, modes):
    from benchmark_basic_images import create_input
    from benchmark_study import sample_process

    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8") as stream:
        for number, order in enumerate(orders(cycles, modes), 1):
            with TemporaryDirectory(prefix="test-reader-") as folder:
                source, count, size = create_input(Path(folder), "sc-rgb")
                assert count == 1878 and size > 1_500_000_000
                created = perf_counter()
                for index, mode in enumerate(order, 1):
                    cmd = [sys.executable, __file__, "--worker", str(source), str(count), mode]
                    age = round((perf_counter() - created) * 1000, 3)
                    with TemporaryDirectory(prefix="sc-view-") as profile:
                        data = sample_process(cmd, Path(profile), "sc-rgb", os.environ.copy())
                    assert data["mode"] == mode
                    data.update(file=number, position=index, age_at_launch_ms=age, size_bytes=size)
                    print(number, index, mode, data["first_ms"], max(data["seeks_ms"]),
                          max(data["reader"]["close_ms"]), flush=True)
                    print(json.dumps(data), file=stream, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--cycles", type=int, default=4)
    parser.add_argument("--compare-stat", action="store_true")
    parser.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if not __debug__ or os.name != "nt":
        parser.error("Needs Windows and enabled assertions")
    if options.worker:
        source, count, mode = options.worker
        print(json.dumps(observe(Path(source), int(count), mode)))
    elif options.output and options.cycles > 0:
        compare(options.output, options.cycles, STAT_MODES if options.compare_stat else MODES)
    else:
        parser.error("Use a fresh output and positive cycle count")
