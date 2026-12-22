"""Measure folder/ZIP reading on paired 512 x 512 synthetic CT stacks.

Run in a desktop session. Example from the repository root:
    uv run --locked --group dev python tests/manual/benchmark_study.py build/study.json \
        --slices 100 500 1000 --repeats 6 --routes 2d-mpr-3d 2d-3d-mpr mpr 3d

Each route starts a new process with an empty workspace. The directory and ZIP
hold exactly the same DICOM bytes. No clinical data, network, disk cache flush
or time in a file chooser. Output includes individual runs and checked images.
Use --hu for explicit CT calibration. The original fixture has unspecified units.
Add --hu --live-repeats 6 to measure a separate set of first usable images
by opening the series row as soon as it is available during the import.
Use --reference DIR with clean voxplane/ and isotome/ checkouts to pair the
largest stack on this machine. Use a multiple of four repetitions for balance.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import tomllib
import zipfile

import psutil

from benchmark_study_worker import source_kind


def make_case(root, count, *, calibrated=False):
    import numpy as np
    import pydicom
    from benchmark_volume_assembly import generate_case

    folder, archive = root / "ct", root / "ct.zip"
    assert not folder.exists() and not archive.exists()
    paths = generate_case(folder, "ct", count, 512)
    y, x = np.ogrid[-256:256, -256:256]
    radius = (x / 218)**2 + (y / 198)**2
    rng = np.random.default_rng(20261216)
    raw = 0
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as dst:
        for z, path in enumerate(paths):
            ds = pydicom.dcmread(path)
            ds.PixelSpacing = [.75, .75]
            ds.ImagePositionPatient = [0, 0, z * .75]
            ds.SliceThickness = .75
            ds.RescaleSlope, ds.RescaleIntercept = 1, -1024
            if calibrated:
                ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
                ds.RescaleType = "HU"
            ds.WindowCenter, ds.WindowWidth = 128, 256
            # Seeded noise limits overcompression. The shell and two insets
            # project differently as the stack grows. Central pixels are known.
            r = radius + .28 * (2 * z / count - 1)**2
            pixels = rng.integers(0, 128, (512,512), dtype=np.uint16)
            pixels[r <= 1] += 1000
            pixels[(r > .88) & (r <= .91)] += 670
            pixels[((x-113)**2 + (y+22)**2 < 29**2) & (z > count//6)] += 830
            pixels[((x+116)**2 + (y-12)**2 < 32**2) & (z < count*3//5)] += 370
            pixels[188:324, 188:324] = 1024 + 112
            pixels[0, 0] = 1024 + z
            ds.PixelData = pixels.astype("<u2", copy=False).tobytes()
            ds.save_as(path, enforce_file_format=True)
            raw += path.stat().st_size
            dst.write(path, path.name)
    # Compare across platforms by file name, independently of ZIP timestamps
    # and the reversed physical order of the synthetic source series.
    digest = sha256()
    with zipfile.ZipFile(archive) as src:
        assert len(src.infolist()) == count
        for path in sorted(paths):
            data = path.read_bytes()
            assert src.read(path.name) == data
            digest.update(data)
    return folder, archive, dict(slices=count, unit="HU" if calibrated else "a.u.",
                                 dicom_bytes=raw, zip_bytes=archive.stat().st_size,
                                 concatenated_sha256=digest.hexdigest())


def reference_revisions(root):
    def revision(name):
        folder = root / name
        if not (folder / ".git").exists():
            raise ValueError(f"Expected a Git checkout for {name}")
        git = ["git", "-C", str(folder)]
        if subprocess.check_output([*git, "status", "--porcelain"], text=True).strip():
            raise ValueError(f"Expected a clean reference checkout for {name}")
        return subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()

    viewer, kernel = revision("voxplane"), revision("isotome")
    config = tomllib.loads((root / "voxplane" / "pyproject.toml").read_text(encoding="utf-8"))
    pins = config["tool"]["uv"]["sources"]
    if any(pins.get("isotome-" + part, {}).get("rev") != kernel for part in ("core", "ai", "pacs")):
        raise ValueError("The reference viewer and kernel revisions do not match")
    return dict(viewer=viewer, isotome=kernel)


def worker(source, count, route, shots, profile, *, baseline=None):
    script = Path(__file__).with_name("benchmark_study_worker.py")
    cmd = [sys.executable, str(script), str(source), str(count), route, str(shots or "")]
    env = None
    if baseline:
        paths = [baseline / "voxplane" / "src"] + [
            baseline / "isotome" / "packages" / f"isotome-{part}" / "src" for part in ("core", "ai", "pacs")
        ]
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(str(p) for p in paths))
        cmd.append(str(baseline))
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    run = sample_process(cmd, profile, route, environ=env)
    if route == "live":
        assert run["route"] == "live" and not baseline
    else:
        assert [s["view"] for s in run["steps"]] == route.split("-")
    assert run["slices"] == count and run["source"] == source_kind(source)
    return run


def _reported_worker(pid_file, launcher_pid):
    # A Windows venv launcher can live for the entire run without hosting Qt.
    # Only follow the explicitly identified interpreter in this process tree.
    try:
        data = pid_file.read_text(encoding="ascii")
    except FileNotFoundError:
        return None
    if not data.endswith("\n"):  # The report is still being written.
        return None
    worker = psutil.Process(int(data))
    if worker.pid != launcher_pid and psutil.Process(launcher_pid) not in worker.parents():
        raise RuntimeError("Unexpected benchmark process")
    return worker


def sample_process(cmd, profile, route, environ=None):
    """Measure a fresh desktop process with its own profile, no driver RSS."""
    pid_file = profile / "worker.pid"
    env = dict(os.environ if environ is None else environ, HOME=str(profile), CFFIXED_USER_HOME=str(profile),
               VOXPLANE_BENCHMARK_PID_FILE=str(pid_file),
               XDG_CONFIG_HOME=str(profile/".config"), XDG_CACHE_HOME=str(profile/".cache"))
    if sys.platform == "darwin" and env.get("VOXPLANE_TEST_SCREEN"):
        env["QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"] = "1"
    # Drain stdout and stderr via files so a noisy driver cannot stall the sampler.
    with (profile/"stdout").open("w+") as out, (profile/"stderr").open("w+") as err:
        with subprocess.Popen(cmd, stdout=out, stderr=err, env=env) as proc:
            peak = 0
            process = None
            start = monotonic()
            try:
                while proc.poll() is None:
                    try:
                        if process is None:
                            process = _reported_worker(pid_file, proc.pid)
                        if process is not None:
                            peak = max(peak, process.memory_info().rss)
                    except psutil.NoSuchProcess:
                        pass  # A launcher can outlive its worker.
                    try:
                        proc.wait(.05)
                    except subprocess.TimeoutExpired:
                        if monotonic()-start > 600:
                            raise TimeoutError(route)
            finally:
                if proc.poll() is None:
                    if process is not None and process.pid != proc.pid:
                        try:
                            process.kill()
                        except psutil.NoSuchProcess:
                            pass
                    proc.kill()
                proc.wait()
            err.seek(0)
            log = err.read()
            if proc.returncode:
                raise RuntimeError(f"Study process returned {proc.returncode}\n{log[-2200:]}")
            if process is None or not peak:
                raise RuntimeError(f"{route}: no sample of worker RSS")
            out.seek(0)
            run = json.load(out)
    run["worker_is_child"] = process.pid != proc.pid
    run["sampled_rss_bytes"] = peak
    return run


def stats(values):
    values = list(values)
    return dict(n=len(values), median=round(statistics.median(values), 3),
                low=min(values), high=max(values))


def summarize_live(rows):
    """Never merge early activations with runs that wait for the whole study."""
    groups = {}
    for row in rows:
        count = row["slices"]
        assert row["route"] == "live" and row["source"] in ("folder", "zip")
        assert row["unit"] == "HU" and row["same_source"] and not row["overlays"]
        assert len(row["rgb"]) == 6 and all(abs(n - 112) <= 2 for n in row["rgb"])
        assert 1 <= row["first_slices"] <= count and 1 <= row["final_slice"] <= count
        assert 0 <= row["prepare_ms"] <= row["list_ms"] <= row["row_ms"] <= row["first_ms"] <= row["final_ms"]
        assert row["list_ms"] <= row["scan_ms"] <= row["final_ms"]
        if row["partial"]:
            assert row["first_ms"] <= row["scan_ms"]
        groups.setdefault((count, row["source"]), []).append(row)
    result = []
    for (count, source), group in sorted(groups.items()):
        summary = dict(slices=count, source=source, partial=sum(r["partial"] for r in group))
        for key in ("first_ms", "scan_ms", "final_ms", "row_ms", "prepare_ms", "gap_ms", "sampled_rss_bytes"):
            summary[key] = stats(r[key] for r in group)
        result.append(summary)
    return result


def summarize(rows):
    out = []
    for count, source, route in sorted({(r["slices"], r["source"], r["route"]) for r in rows}):
        group = [r for r in rows if (r["slices"],r["source"],r["route"]) == (count,source,route)]
        result = dict(slices=count, source=source, route=route)
        for key in ("import_ms", "list_ms", "sampled_rss_bytes"):
            result[key] = stats(row[key] for row in group)
        for key in ("prepare_ms", "pre_scan_ms", "catalogue_ms"):
            if all(key in r for r in group):
                result[key] = stats(row[key] for row in group)
        result["from_drop_ms"] = stats(row["steps"][0]["from_drop_ms"] for row in group)
        for i, kind in enumerate(route.split("-")):
            result[kind+"_ms"] = stats(row["steps"][i]["ms"] for row in group)
            if kind == "3d" and "preview" in group[0]["steps"][i]:
                grids = {(bool(r["steps"][i]["preview"]), tuple(r["steps"][i]["texture"])) for r in group}
                if len(grids) != 1:
                    raise ValueError("3D display resolution changed between trials")
                result["preview"], result["texture"] = grids.pop()
        out.append(result)
    return out


def format_summary(cases, summary):
    """Keep drop-to-first-frame and subsequent view-only medians distinct."""
    inputs = {}
    for case in cases:
        if "frames" in case:
            n, name = case["frames"], case["name"]
            unit = "frame" if n == 1 else "frames"
            inputs[n, name] = f'{n} {unit}, {name}.dcm {case["bytes"] / 1e6:.2f} MB'
        elif "name" in case:
            n, name = case["slices"], case["name"]
            inputs[n, name] = f'{n} slices, {name} {case["bytes"] / 1e6:.1f} MB'
        else:
            n = case["slices"]
            for name, key in (("zip", "zip_bytes"), ("folder", "dicom_bytes")):
                suffix = f" ({case['unit']})" if "unit" in case else ""
                inputs[n, name] = f"{n} slices{suffix}, {name} {case[key] / 1e6:.1f} MB"
    lines = ["Median seconds for synthetic CT. First view includes import. Arrows time only the switch."]
    for row in summary:
        label = inputs[row["slices"], row["source"]]
        steps = row["route"].upper().split("-")
        first = row["from_drop_ms"]
        cells = [
            f'{label}, n={first["n"]}',
            f'{steps[0]} {first["median"] / 1000:.3f} s ({first["low"] / 1000:.3f}-{first["high"] / 1000:.3f})',
        ]
        for start, end in zip(steps, steps[1:]):
            elapsed = row[end.lower() + "_ms"]["median"]
            cells.append(f"{start} -> {end} {elapsed / 1000:.3f} s")
        if "prepare_ms" in row:
            prep = row["prepare_ms"]["median"]
            cells.append("input prep <0.001 s" if prep < 1 else f"input prep {prep / 1000:.3f} s")
        if row.get("preview"):
            cells.append("3D preview " + "x".join(map(str, row["texture"])))
        cells.append(f'sampled peak RSS {row["sampled_rss_bytes"]["median"] / 1e9:.2f} GB')
        lines.append(" | ".join(cells))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--slices", nargs="+", type=int, default=[100,500,1000])
    parser.add_argument("--repeats", type=int, default=6)
    parser.add_argument("--live-repeats", type=int, default=0,
                        help="Additional runs opening the first available series row (requires --hu)")
    parser.add_argument("--reference", type=Path, help="Compare the largest stack against two matching Git checkouts")
    parser.add_argument("--hu", action="store_true", help="Use original axial CT with explicit HU calibration")
    parser.add_argument("--routes", nargs="+", choices=["2d-mpr-3d","2d-3d-mpr","2d-mpr","mpr","3d","2d"],
                        default=["2d-mpr-3d","2d-3d-mpr"])
    args = parser.parse_args()
    if not __debug__ or min(args.slices) < 32 or max(args.slices) > 4096 or args.repeats < 1:
        parser.error("Enable assertions. Use 32–4096 slices and at least one repetition.")
    if args.live_repeats < 0 or (args.live_repeats and not args.hu):
        parser.error("Use --hu and a positive number of live repeats.")
    if len(set(args.slices)) != len(args.slices) or len(set(args.routes)) != len(args.routes):
        parser.error("Each slice count and route must appear only once.")
    if args.reference:
        if args.repeats % 4:
            parser.error("Paired runs need a multiple of four repetitions.")
        args.reference = args.reference.resolve()
        reference = reference_revisions(args.reference)
    if args.output.exists():
        parser.error("Choose a new output path.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    dest = args.output.with_name(args.output.stem + "-frames")
    draft = dest / "pending.json"
    dest.mkdir()
    result = dict(os=platform.platform(), cpu=platform.machine(), memory_bytes=psutil.virtual_memory().total,
                  python=platform.python_version(), runs=[], cases=[])

    def save():
        draft.write_text(json.dumps(result, indent=2)+"\n")
        draft.replace(args.output)

    if args.reference:
        result["reference"] = dict(**reference, runs=[])
    for count in args.slices:
        with TemporaryDirectory(prefix="study-data-") as root:
            folder, archive, case = make_case(Path(root), count, calibrated=args.hu)
            result["cases"].append(case)
            print("Verified", case, flush=True)
            for i in range(args.repeats):
                routes = args.routes[i%len(args.routes):]+args.routes[:i%len(args.routes)]
                for route in routes:
                    # Keep a stable route index. Using the rotated position here
                    # always tested one source first for an even number of routes.
                    route_index = args.routes.index(route)
                    sources = (folder, archive) if (i + route_index) % 2 == 0 else (archive, folder)
                    for source_order, src in enumerate(sources, 1):
                        builds = [None]
                        if args.reference and count == max(args.slices):
                            builds.append(args.reference)
                            # Flip the build order independently of folder/ZIP.
                            if (i // 2 + route_index + (src == archive)) % 2:
                                builds.reverse()
                        for build_order, baseline in enumerate(builds, 1):
                            current = result["reference"] if baseline else result
                            frames = dest / "reference" if baseline else dest
                            shots = frames / f"{count}-{src.suffix[1:] or 'folder'}-{route}" if i == 0 else None
                            with TemporaryDirectory(prefix="study-profile-") as home:
                                row = worker(src, count, route, shots, Path(home), baseline=baseline)
                            assert all(step["unit"] == case["unit"] for step in row["steps"])
                            row.update(repeat=i + 1, source_order=source_order, build_order=build_order)
                            current["runs"].append(row)
                            current["summary"] = summarize(current["runs"])
                            save()
                            print("reference" if baseline else "candidate", count, i+1, route, row["source"],
                                  "scan", round(row["import_ms"]), "then", [round(s["ms"]) for s in row["steps"]],
                                  "MB", round(row["sampled_rss_bytes"]/1e6), flush=True)
            for i in range(args.live_repeats):
                live = result.setdefault("live", dict(runs=[]))
                sources = (folder, archive) if i % 2 == 0 else (archive, folder)
                for order, src in enumerate(sources, 1):
                    with TemporaryDirectory(prefix="live-profile-") as home:
                        row = worker(src, count, "live", None, Path(home))
                    row.update(repeat=i + 1, source_order=order)
                    live["runs"].append(row)
                    live["summary"] = summarize_live(live["runs"])
                    save()
                    print("live", count, i+1, row["source"], "visible", row["first_ms"],
                          "ms, scan", row["scan_ms"], "ms, slices", row["first_slices"], flush=True)

    print(format_summary(result["cases"], result["summary"]))


if __name__ == "__main__":
    main()
