"""Single-worker CT research jobs. Checkpoints and identity maps are local only."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import tempfile
import time
from threading import Event
from uuid import uuid4

import numpy as np
from isotome_ai import bridge_path, ct_radiomics, managed_ai
from isotome_ai.local_inference_process import run_process
from isotome_ai.radiomics_bridge import FEATURES, PRESET, SETTINGS
from isotome_core.utils import atomic_write

from voxplane import __version__
from .ct_batch import (CtReader, InputError, Inputs, Issue, Region, csv_bytes, digest, load_region,
                       read_manifest, statistics)

STATISTICS = "native-mask-v1"
METRICS = {"voxel_count": "voxel", "volume_cm3": "cm³", "mean_hu": "HU", "sd_hu": "HU"}
FEATURE_UNITS = {f"original_{group}_{name}": unit
                 for group, features in FEATURES.items() for name, unit in features.items()}
_ENV = {"ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS": "1", "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1", "PYTHONNOUSERSITE": "1"}
_PROBE = """
from importlib.metadata import version
from radiomics import featureextractor, cMatrices, cShape
import SimpleITK, json
print('VOXPLANE_EVENT ' + json.dumps({
    'version': version('pyradiomics'), 'simpleitk_version': version('SimpleITK'),
    'numpy_version': version('numpy')}), flush=True)
"""


@dataclass(frozen=True)
class Engine:
    python: Path
    versions: dict

    @property
    def parameters(self):
        return dict(preset=PRESET, imageType="Original", settings=SETTINGS, **self.versions)


def probe_engine(cancel, *, tools_root=None, python=None):
    """No installer, shell, or path supplied by the manifest."""
    if python is None:
        paths = managed_ai.paths("radiomics", root=tools_root)
        if not paths:
            raise InputError("tool")
        python = paths.python
    versions = {}
    with tempfile.TemporaryDirectory(prefix="voxplane-ct-check-") as folder:
        run_process([str(python), "-I", "-c", _PROBE], Path(folder) / "check.log",
                    cancel, versions.update, env=_ENV, timeout=60)
    if (set(versions) != {"version", "simpleitk_version", "numpy_version"}
            or not all(re.fullmatch("[0-9][0-9.a-zA-Z+-]{0,39}", v) for v in versions.values())):
        raise InputError("tool")
    return Engine(Path(python), versions)


def radiomics(inputs: Inputs, engine: Engine, cancel: Event):
    with tempfile.TemporaryDirectory(prefix="voxplane-ct-features-") as temporary:
        folder = Path(temporary)
        source = ct_radiomics.prepare_inputs(folder, inputs.volume, inputs.record, modality="CT",
                                             phase=inputs.record["phase"], cancelled=cancel.is_set)
        command = [str(engine.python), "-I", str(bridge_path("radiomics_bridge.py")), str(folder)]
        run_process(command, folder / "worker.log", cancel, env=_ENV, timeout=1800)
        result = ct_radiomics.read_result(folder, source)
    if any(result[key] != value for key, value in engine.versions.items()):
        raise InputError("tool")
    return {f["name"]: f["value"] for f in result["features"]}


@dataclass(frozen=True)
class Job:
    region: Region
    fingerprint: str
    feature_error: bool = False


@dataclass(frozen=True)
class Plan:
    manifest: Path
    checksum: str
    jobs: list[Job]
    issues: list[Issue]
    sample: dict
    engine: Engine | None
    tool_missing: bool

    @property
    def tasks(self):
        return ("statistics", "radiomics") if self.engine else ("statistics",)

    @property
    def parameters(self):
        settings = {"statistics": _stats_parameters()}
        if self.engine:
            settings["radiomics"] = self.engine.parameters
        return settings

    @property
    def counts(self):
        reasons = Counter(issue.reason for issue in self.issues)
        return dict(ready=len(self.jobs), duplicate=reasons["duplicate"], missing=reasons["missing"],
                    incompatible=len(self.issues) - reasons["duplicate"] - reasons["missing"],
                    cases=len({job.region.study_id for job in self.jobs}),
                    tasks=len(self.jobs) * len(self.tasks),
                    invalidFeatures=sum(j.feature_error for j in self.jobs))


def _stats_parameters():
    return dict(algorithm=STATISTICS, ddof=0, numpy_version=np.__version__)


def _check(cancel):
    if cancel.is_set():
        raise InterruptedError()


def _reason(exc):
    if isinstance(exc, InputError):
        return str(exc)
    return "missing" if isinstance(exc, FileNotFoundError) else "format"


def _validate_features(inputs):
    try:
        crop, mask, *_ = ct_radiomics.mask_on_ct_grid(
            inputs.volume, inputs.record, modality="CT", phase=inputs.record["phase"])
        ct_radiomics.validate_foreground(crop, mask)
    except ValueError:
        return False
    return True


def preflight(manifest, *, features=False, tools_root=None, python=None, root=None,
              cancel=None, progress=lambda event: None):
    cancel = cancel or Event()
    path = Path(manifest).resolve()
    checksum, rows, issues = read_manifest(path)
    engine, sample, jobs = None, {}, []
    if features:
        try:
            engine = probe_engine(cancel, tools_root=tools_root, python=python)
        except InterruptedError:
            raise
        except Exception:
            pass  # Explicitly block execution until installed or deselected.
    reader = CtReader(rows)
    for index, row in enumerate(rows):
        _check(cancel)
        try:
            data = load_region(row, cancel.is_set, reader=reader)
            if not sample:
                key = digest(data.fingerprint, "statistics", _stats_parameters())
                cached = _checkpoint(Path(root) / "tasks" / f"{key}.json", key, "statistics") if root else None
                sample = dict(row.public(), **(cached or statistics(data)))
            jobs.append(Job(row, data.fingerprint, bool(engine and not _validate_features(data))))
            del data
        except InterruptedError:
            raise
        except Exception as exc:
            issues.append(Issue(row.line, _reason(exc), row.study_id))
        progress(dict(checked=index + 1, checking=len(rows)))
    _check(cancel)
    return Plan(path, checksum, jobs, sorted(issues, key=lambda item: item.line), sample,
                engine, features and engine is None)


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def save_session(root, manifest, output, features):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(root / "last.json", _json(dict(manifest=str(manifest), output=str(output), features=features)))


def _checkpoint(path, key, task):
    """Treat an incomplete, corrupted or mismatched receipt as a cache miss."""
    try:
        receipt = json.loads(path.read_bytes())
        values = receipt["values"]
        fields = METRICS if task == "statistics" else FEATURE_UNITS
        if (receipt["checksum"] == digest(key, values) and values.keys() == fields.keys()
                and all(type(v) in (int, float) and math.isfinite(v) for v in values.values())):
            return values
    except (ValueError, OSError, TypeError, KeyError, AttributeError, OverflowError):
        pass
    return None


@dataclass
class Run:
    output: Path
    mapping: Path
    rows: list[dict]
    failures: list[Issue]
    reused: int
    elapsed: float


def _dictionary(features):
    fields = {
        "study_id": ("", "Assigned study code"),
        "result_id": ("", "Stable pseudonymous identifier for the source, phase and region"),
        "phase": ("index", "Zero-based source phase, 0 for unphased CT"),
        "region_id": ("", "Assigned region code"),
        "revision": ("", "SHA-256 of source, mask, version and geometry"),
        "voxel_count": ("voxel", "Foreground voxel count on the native grid"),
        "volume_cm3": ("cm³", "Voxel count times absolute affine determinant / 1000"),
        "mean_hu": ("HU", "Arithmetic mean of foreground CT values"),
        "sd_hu": ("HU", "Population standard deviation of foreground CT values, ddof=0"),
    }
    if features:
        fields.update({name: (unit, f"PyRadiomics {PRESET}, Original, {name.split('_')[1]}")
                       for name, unit in FEATURE_UNITS.items()})
    return [dict(field=name, unit=unit, definition=definition)
            for name, (unit, definition) in fields.items()]


def _publish(plan, root, output, rows, failures, reused, elapsed, cancel):
    run_id = uuid4().hex
    folder = output / f"CT-{run_id}"
    mapping = root / "history" / f"{run_id}.json"
    fields = _dictionary(plan.engine is not None)
    failures.sort(key=lambda issue: issue.line)
    run = dict(schema="voxplane.ct-batch.v1", run_id=run_id, voxplane=__version__,
               completed_at=datetime.now(timezone.utc).isoformat(), elapsed_seconds=elapsed,
               parameters=plan.parameters, preflight=plan.counts, reused_tasks=reused,
               studies=len({r["study_id"] for r in rows}), rows=len(rows), failures=len(failures),
               inputs=[dict(line=j.region.line, **j.region.public(), revision=j.fingerprint)
                       for j in plan.jobs])
    local = dict(manifest=str(plan.manifest), checksum=plan.checksum, output=str(folder),
                 regions=[dict(line=j.region.line, **j.region.public(), series_uid=j.region.series_uid,
                               mask_revision=j.region.mask_revision, ct=str(j.region.ct), mask=str(j.region.mask),
                               revision=j.fingerprint) for j in plan.jobs])
    # No partially written export is visible under its final name. Never replace
    # an earlier run or place a local identity map inside the export directory.
    with tempfile.TemporaryDirectory(dir=output, prefix=".vp-ct-") as stage:
        staged = Path(stage) / "results"
        atomic_write(staged / "statistics.csv", csv_bytes([f["field"] for f in fields], rows))
        atomic_write(staged / "dictionary.csv", csv_bytes(("field", "unit", "definition"), fields))
        atomic_write(staged / "failures.csv",
                     csv_bytes(("line", "study_id", "task", "reason"), (vars(f) for f in failures)))
        atomic_write(staged / "run.json", _json(run))
        _check(cancel)
        atomic_write(mapping, _json(local))
        try:
            staged.rename(folder)
        except OSError:
            mapping.unlink(missing_ok=True)
            raise
    return Run(folder, mapping, rows, failures, reused, elapsed)


def execute(plan: Plan, root, output, *, cancel=None, pause=None, progress=lambda event: None,
            retry: Run | None = None):
    """Revalidate frozen inputs, resume verified tasks, and isolate a failed region.

    In retry mode, even an evicted receipt must not silently rerun a successful task.
    """
    cancel, pause = cancel or Event(), pause or Event()
    root, output = Path(root).resolve(), Path(output).resolve()
    started = time.monotonic()
    if plan.tool_missing or not plan.jobs:
        raise InputError("tool" if plan.tool_missing else "manifest")
    if (not plan.manifest.is_file() or plan.manifest.stat().st_size > 8 * 1024**2
            or sha256(plan.manifest.read_bytes()).hexdigest() != plan.checksum):
        raise InputError("changed")
    if not output.is_dir() or output.is_relative_to(root):
        raise InputError("output")
    save_session(root, plan.manifest, output, bool(plan.engine))
    failures, rows = list(plan.issues), []
    remaining = Counter(job.region.study_id for job in plan.jobs)
    totals = plan.counts
    params = plan.parameters
    done = cases = reused = 0
    requested = {(f.line, f.task) for f in retry.failures} if retry else set()
    reader = CtReader(job.region for job in plan.jobs)
    for job in plan.jobs:
        region = job.region
        data = None
        error = ""
        values = dict(region.public(), revision=job.fingerprint)
        for task in plan.tasks:
            _check(cancel)
            if pause.is_set():
                progress(dict(paused=True))
                while pause.is_set():
                    if cancel.wait(0.1):
                        raise InterruptedError()
                progress(dict(paused=False))
            progress(dict(study=region.study_id, task=task))
            if data is None and not error:
                try:
                    data = load_region(region, cancel.is_set, reader=reader)
                    if data.fingerprint != job.fingerprint:
                        error = "changed"
                except InterruptedError:
                    raise
                except Exception as exc:
                    error = _reason(exc)
            key = digest(job.fingerprint, task, params[task])
            receipt = root / "tasks" / f"{key}.json"
            try:
                if error:
                    raise InputError(error)
                if task == "radiomics" and job.feature_error:
                    raise InputError("extent")
                cached = _checkpoint(receipt, key, task)
                if cached is not None:
                    result = cached
                    reused += 1
                elif retry and (region.line, task) not in requested:
                    raise InputError("changed")
                else:
                    result = statistics(data) if task == "statistics" else radiomics(data, plan.engine, cancel)
                    _check(cancel)
                    atomic_write(receipt, _json(dict(checksum=digest(key, result), values=result)))
                values.update(result)
            except InterruptedError:
                raise
            except InputError as exc:
                failures.append(Issue(region.line, str(exc), region.study_id, task))
            except Exception:
                failures.append(Issue(region.line, "calculation", region.study_id, task))
            done += 1
            if task == plan.tasks[-1]:
                remaining[region.study_id] -= 1
                cases += int(remaining[region.study_id] == 0)
            progress(dict(done=done, completedCases=cases, reused=reused, failures=len(failures),
                          cases=totals["cases"], tasks=totals["tasks"]))
        if "voxel_count" in values or any(name in values for name in FEATURE_UNITS):
            rows.append(values)
    _check(cancel)
    return _publish(plan, root, output, rows, failures, reused, time.monotonic() - started, cancel)
