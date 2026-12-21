"""Compare startup and single-frame ES on fresh Windows processes in balanced order."""
from collections import Counter
from itertools import pairwise
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from benchmark_basic_images import create_input, sample


LABELS = ("legacy", "previous", "source", "installed")


def schedule(rounds, reverse):
    """Each build occupies each position and follows each other build once per block."""
    groups = []
    assert rounds > 0 and rounds % 4 == 0
    for run in range(rounds):
        offset = (3 - run if reverse else run) % 4
        order = [LABELS[(offset + i) % 4] for i in (0, 1, 3, 2)]
        groups.append(order)
    assert all(Counter(col) == Counter({key: rounds // 4 for key in LABELS}) for col in zip(*groups))
    assert Counter(transition for group in groups for transition in pairwise(group)) == Counter({
        (a, b): rounds // 4 for a in LABELS for b in LABELS if a != b
    })
    return groups


def compare(first, output):
    assert first in ("startup", "es")
    order = schedule(12, reverse=first == "es")
    with output.open("x", encoding="utf-8") as stream:
        for route in (first, "startup" if first == "es" else "es"):
            with TemporaryDirectory(prefix="voxplane-timing-") as temp:
                source, count, size = create_input(Path(temp), route, small=False)
                expected = None
                for run, labels in enumerate(order, 1):
                    for position, build in enumerate(labels, 1):
                        reference = None if build == "installed" else (Path("build") / build).resolve()
                        row = sample(source, count, route, reference)
                        assert row["outcome"] == "shown" and row["graphics_api"] == "Software"
                        assert not row.get("ignored_inputs", 0)
                        assert 0 < row["first_ms"] < math.inf
                        if route == "es":
                            assert row["platform"] == "windows" and row["dpr"] == 1.
                            assert count == row["slices"] == 100
                            assert row["first_rgb"] and len(row["seeks_ms"]) == 24
                            assert all(0 <= ms < math.inf for ms in row["seeks_ms"])
                            current = row["first_index"], row["first_rgb"]
                            if expected is None:
                                expected = current
                            assert current == expected
                        else:
                            assert not row["vtk_loaded"] and not row["highdicom_loaded"]
                        row.update(build=build, first=first, group=run, position=position, size_bytes=size)
                        print(json.dumps(row), file=stream, flush=True)
                        print(route, run, build, row["first_ms"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.platform != "win32":
        raise SystemExit("Run on Windows with assertions enabled")
    compare(sys.argv[1], Path(sys.argv[2]))
