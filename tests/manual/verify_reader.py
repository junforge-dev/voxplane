"""Local macOS / Windows regression and timing entry point. No builds or uploads.

From the repository root with Python 3.13, uv and the locked build/dev groups:
    uv run --locked --group build python tests/manual/verify_reader.py
Add --native on a desktop to exercise its actual Qt scene graph and VTK.
The default profile uses the offscreen Qt software backend on both platforms.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
FILES = (
    "reader_latency", "view_opening", "tab_windows", "scroll_operation", "enhanced_mr",
    "compare_2d_qml", "qml_tab_metatypes", "qml_viewport_metatypes", "palette_defaults",
    "settings_tasks", "settings_retry", "settings_redesign", "workspace_results",
    "workspace_results_qml", "workspace_ct_batch", "results_to_batch_qml", "ct_batch", "ct_batch_qml",
)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="A new or local diagnostics folder")
    parser.add_argument("--native", action="store_true", help="Use platform windows and measure 3D")
    parser.add_argument("--timings-only", action="store_true", help="Skip the isolated tests")
    parser.add_argument("--smoke", action="store_true", help="Small inputs for checking the runner")
    args = parser.parse_args()
    mode = "native" if args.native else "offscreen"
    output = (args.output or ROOT / "build" / f"reader-{platform.system()}-{mode}").resolve()
    output.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    env["PYTHONPATH"] = os.pathsep.join(str(ROOT / name) for name in ("src", "tests", "tests/manual"))
    if args.native:
        for name in ("QT_QPA_PLATFORM", "QT_QUICK_BACKEND", "QSG_RHI_BACKEND"):
            env.pop(name, None)
    else:
        env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
        if sys.platform == "win32":
            env.setdefault("QT_QPA_FONTDIR", str(Path(env.get("WINDIR", "C:/Windows")) / "Fonts"))

    def call(script, *params, stdout=None):
        print(f"Running {script}", flush=True)
        subprocess.run([sys.executable, str(ROOT / script), *map(str, params)], cwd=ROOT, env=env,
                       check=True, stdout=stdout)

    probes = {}
    runs = 1 if args.smoke else 5
    for name, disable in (("startup", "0"), ("startup-uncached-qml", "1")):
        if disable == "1":
            env["QML_DISABLE_DISK_CACHE"] = "1"
        else:
            env.pop("QML_DISABLE_DISK_CACHE", None)
        path = output / (name + ".json")
        with path.open("w", encoding="utf-8") as stream:
            call("tests/manual/benchmark_startup.py", "--runs", runs, stdout=stream)
        probes[name] = json.loads(path.read_text(encoding="utf-8"))["median"]
    env.pop("QML_DISABLE_DISK_CACHE", None)
    for kind in ("ct", "rle", "zip"):
        count = 24 if args.smoke else 1000 if kind == "ct" else 96
        rounds = 2 if args.smoke else 30 if kind == "ct" else 0
        path = output / (kind + ".json")
        call("tests/manual/benchmark_reader.py", path, "--kind", kind, "--slices", count,
             "--runs", runs, "--rounds", rounds, "--size", 128 if args.smoke else 512,
             *(["--mpr"] if kind == "rle" else []))
        result = json.loads(path.read_text(encoding="utf-8"))
        probes[kind] = dict(result["medians"], rss_growth_pct=result["runs"][0]["rss_growth_pct"],
                            slices=result["slices"], size=result["size"], qt=result["qt"], plugin=result["plugin"])
    path = output / "ct-batch.json"
    call("tests/manual/benchmark_ct_batch.py", path, *(["--smoke"] if args.smoke else []))
    probes["ct_batch"] = json.loads(path.read_text(encoding="utf-8"))
    if args.native:
        path = output / "volume.json"
        call("tests/manual/benchmark_volume_loading.py", path)
        probes["volume"] = json.loads(path.read_text(encoding="utf-8"))["cycles"]
    summary = dict(platform=platform.platform(), machine=platform.machine(), python=platform.python_version(),
                   mode=mode, smoke=args.smoke, runs=runs, probes=probes)
    if not args.timings_only:
        directory = output / "tests"
        call("tests/run_isolated.py", *(f"tests/test_{name}.py" for name in FILES),
             "--workers", 1 if args.native else 2, "--timeout", 900, "--output", directory)
        summary["tests"] = json.loads((directory / "results.json").read_text(encoding="utf-8"))["totals"]
    text = json.dumps(summary, indent=2)
    (output / "summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    run()
