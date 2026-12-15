"""Compare two installed VoxPlane apps using Cocoa/Metal and disposable profiles."""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import plistlib
import secrets
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from time import monotonic, sleep


def measure(bundle, directory):
    executable = bundle / "Contents/MacOS/VoxPlane"
    info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
    version = info["CFBundleShortVersionString"]
    home = directory / "home"
    prefs = home / "Library/Preferences/VoxPlane/VoxPlane/display-settings.json"
    prefs.parent.mkdir(parents=True)
    prefs.write_text(json.dumps({
        "schemaVersion": 3, "appearance": {"theme": "graphite", "language": "zh-CN"},
        "updates": {"enabled": False},
    }), encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("QT_", "QSG_", "QML_", "DYLD_", "PYTHON", "XDG_", "VOXPLANE_"))}
    env.update(HOME=str(home), CFFIXED_USER_HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
               QML_DISK_CACHE_PATH=str(home / "qml-cache"), QT_QPA_PLATFORM="cocoa",
               QSG_RHI_BACKEND="metal", QSG_RENDER_TIMING="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    # The update health check only acknowledges a visible window with a live event loop.
    # Its deliberate five-second delay does not enter the first-render measurement.
    token = secrets.token_hex(16)
    check = directory / "health.json"
    check.write_text(json.dumps(dict(executable=str(executable), version=version, token=token)))
    ready = directory / "ready"
    tail = deque(maxlen=8)
    first = None

    def collect():
        nonlocal first
        for line in process.stdout:
            if first is None and b"qt.scenegraph.time.renderer:" in line and b"time in renderer:" in line:
                first = monotonic() - start
            tail.append(line.decode("utf-8", "replace"))

    start = monotonic()
    with subprocess.Popen([executable, "--voxplane-update-check", check], cwd=directory, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
        reader = threading.Thread(target=collect)
        reader.start()
        try:
            while process.poll() is None and monotonic() - start < 45 and not ready.exists():
                sleep(.02)
            stable = monotonic() - start
            if process.poll() is not None or not ready.exists() or ready.read_text() != token:
                raise RuntimeError(f"{bundle} failed the visible-window check.\n{''.join(tail)}")
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            reader.join()
    if first is None or first > stable:
        raise RuntimeError(f"{bundle} missing Qt first render.\n{''.join(tail)}")
    return dict(version=version, first_render_ms=round(first * 1000, 2), health_ms=round(stable * 1000, 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pairs", type=int, default=7)
    args = parser.parse_args()
    bundles = {"baseline": args.baseline.resolve(), "candidate": args.candidate.resolve()}
    if sys.platform != "darwin" or args.pairs < 1:
        parser.error("Requires macOS and a positive number of pairs")
    for path in bundles.values():
        if not (path / "Contents/MacOS/VoxPlane").is_file():
            parser.error(f"Missing VoxPlane executable in {path}")
    samples = []
    for pair in range(args.pairs):
        for build in (bundles if pair % 2 == 0 else reversed(bundles)):
            with TemporaryDirectory() as directory:
                result = measure(bundles[build], Path(directory).resolve())
            samples.append(dict(pair=pair + 1, build=build, **result))
            print(samples[-1], flush=True)
    medians = {key: median(x["first_render_ms"] for x in samples if x["build"] == key) for key in bundles}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(samples=samples, median_first_render_ms=medians), indent=2) + "\n")
    print(medians)


if __name__ == "__main__":
    main()
