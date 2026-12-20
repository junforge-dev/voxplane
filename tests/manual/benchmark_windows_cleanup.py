"""Separate diagnostic for a new 1,878-frame SC. No changes to application defaults.

Alternate the same installed desktop and kernel on freshly generated inputs. Leave
both live file checks, the data reader and all pixel assertions synchronous. Only
the close of shareable attribute descriptors is moved to a bounded worker. The
worker drains completely before the process can report a successful observation.
"""
import argparse
from contextlib import contextmanager
from functools import partial
import json
import os
from pathlib import Path
from queue import Queue
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter
from unittest.mock import patch


@contextmanager
def schedule_closes(module, defer):
    original = module.os
    completed, failures = [], []
    queue = Queue(maxsize=6)

    def release(fd, offered):
        started = perf_counter()
        try:
            original.close(fd)
        finally:
            completed.append(dict(close_ms=round(1000 * (perf_counter() - started), 3),
                                  queued_ms=round(1000 * (started - offered), 3)))

    def drain():
        while (item := queue.get()) is not None:
            try:
                release(*item)
            except Exception as exc:
                failures.append(exc)

    class AttributeOS:
        def __getattr__(self, name):
            return getattr(original, name)

        def close(self, fd):
            item = (fd, perf_counter())
            if defer:
                queue.put(item)
            else:
                release(*item)

    # Replace the module's local os binding in this synthetic child only.
    if defer:
        worker = Thread(target=drain, name='test-attribute-close')
        worker.start()
    try:
        with patch.object(module, 'os', AttributeOS()):
            yield completed
    finally:
        if defer:
            queue.put(None)
            worker.join()
        if failures:
            raise failures[0]


def verify_frame_checks(timeline, expected):
    """Count both identity checks on the thread doing each full frame read."""
    reads = [v for v in timeline if v["phase"] == "read_frame"]
    assert len(reads) == expected, (len(reads), expected)
    check = ["attribute_stat", "windows_change", "revision"]
    for i, read in enumerate(reads):
        # Concurrent thumbnails can add revisions to a wall-clock snapshot.
        # These events are recorded on return and rounded to microseconds.
        start = read["start_ms"]
        end = start + read["wall_ms"]
        phases = [v["phase"] for v in timeline
                  if v["thread"] == read["thread"] and start <= v["start_ms"]
                  and v["start_ms"] + v["wall_ms"] <= end + .002
                  and (v["phase"] in check or v["phase"] == "decode")]
        assert phases == [*check, "decode", *check], (i, phases)


def observe_capture(source, count, defer, *, path_stat=False):
    from isotome_core import source_identity
    from benchmark_basic_worker import observe, run
    from benchmark_image_phases import profile_sources

    timeline = []
    with TemporaryDirectory(prefix="cleanup-profile-") as profile:
        with schedule_closes(source_identity, defer) as released:
            with profile_sources(timeline=timeline) as snapshot:
                data = run(Path(profile), source, count, "sc-rgb", None,
                           measure=partial(observe, "sc-rgb", count, False, snapshot=snapshot))
            finished = perf_counter()
        data["drain_ms"] = round((perf_counter() - finished) * 1000, 3)
    assert data["outcome"] == 'shown' and len(data["seek_work"]) == 24
    assert all(w["calls"]["read_frame"]["calls"] == 1 for w in data["seek_work"])
    # The full SC fixture shows the first image, 24 distinct seeks and the last image.
    verify_frame_checks(timeline, 26)
    if path_stat:
        # The path is queried before and after decoding every frame.
        # No attribute-only reader is opened by this experiment.
        assert not released and not any(e["phase"] == "attribute_close" for e in timeline)
        assert all(w["calls"]["stat"]["calls"] >= 2 for w in data["seek_work"])
    else:
        assert len(released) == sum(e["phase"] == "attribute_close" for e in timeline) == 52
    return dict(data, deferred=defer, close_events=released, phase_events=timeline)


def compare(output, files):
    from benchmark_basic_images import create_input
    from benchmark_study import sample_process
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open('x', encoding='utf-8') as stream:
        for number in range(1, files + 1):
            with TemporaryDirectory(prefix='cleanup-input-') as work:
                source, count, size = create_input(Path(work), 'sc-rgb')
                start = perf_counter()
                first = bool(number % 2 == 0)
                for index, defer in enumerate((first, not first, not first, first), 1):
                    cmd = [sys.executable, __file__, '--worker', str(source), str(count), str(int(defer))]
                    age = round((perf_counter() - start) * 1000, 3)
                    with TemporaryDirectory(prefix='cleanup-worker-') as profile:
                        data = sample_process(cmd, Path(profile), 'sc-rgb', os.environ.copy())
                    assert data['deferred'] is defer
                    data.update(file=number, position=index, input_age_at_launch_ms=age, size_bytes=size)
                    print(number, index, defer, max(data["seeks_ms"]), data["drain_ms"], flush=True)
                    print(json.dumps(data), file=stream, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, nargs='?')
    parser.add_argument('--files', type=int, default=6)
    parser.add_argument('--worker', nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not __debug__ or os.name != 'nt':
        parser.error("Requires Windows and enabled assertions")
    if args.worker:
        path, count, mode = args.worker
        print(json.dumps(observe_capture(Path(path), int(count), bool(int(mode)))), flush=True)
    elif args.output and args.files > 0 and args.files % 2 == 0:
        compare(args.output, args.files)
    else:
        parser.error("Provide a new output path and a positive even number of files")
