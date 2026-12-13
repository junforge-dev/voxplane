"""Synthetic, native-grid CT study checkpoint, isolation and privacy checks."""
import csv
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

import numpy as np
import pytest
from isotome_core.nrrd_exchange import read_nrrd, write_nrrd
from isotome_core.segmentation_masks import mask_record

from test_ct_radiomics import phantom
from test_local_segmentation import ct
from voxplane.application import ct_batch_queue as queue
from voxplane.application.ct_batch import InputError, write_manifest, write_region


def cohort(root, count):
    rows, expected = [], {}
    for number in range(1, count + 1):
        base = ct()
        study = f"S{number:04d}"
        for phase, region in [(0, "R001"), *((0, "R002"), (1, "R001")) * (number % 5 == 0)]:
            pixels = base.modality_pixels + number * 10 + phase * .25
            volume = replace(base, series_uid=f"1.2.840.55555.{number}", modality_pixels=pixels)
            mask = np.indices((3, 4, 5)).sum(axis=0) % 3 != 1
            record, evaluation = mask_record(volume, mask, (1 if region == "R001" else 4, 2, 3),
                                             phase=phase, name="=SENSITIVE_NAME")
            rows.append(write_region(root, study, region, 1, volume, record, phase))
            expected[study, phase, region] = evaluation.metrics
    return rows, expected


def table(output, filename="statistics.csv"):
    with (output / filename).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify(output, expected):
    rows = table(output)
    assert len(rows) == len(expected) == len({row["result_id"] for row in rows})
    for row in rows:
        metrics = expected[row["study_id"], int(row["phase"]), row["region_id"]]
        assert int(row["voxel_count"]) == metrics["count"]
        for column, key in (("volume_cm3", "volume"), ("mean_hu", "mean"), ("sd_hu", "sd")):
            assert float(row[column]) == pytest.approx(metrics[key], rel=1e-12, abs=1e-12)


def change_file(path, *, shift=0, metadata=None, modify=lambda a: a):
    image, affine, header = read_nrrd(path)
    affine[0, 3] += shift
    fields = {k: header[k] for k in ("study_id", "series_uid", "phase", "modality",
                                      "unit", "region_id", "mask_revision") if k in header}
    write_nrrd(path, modify(image.copy()), affine, metadata={**fields, **(metadata or {})})


def test_ten_against_single_region_and_export_privacy(tmp_path):
    source = tmp_path / "SENSITIVE_NAME"
    source.mkdir()
    rows, expected = cohort(source, 10)
    assert len({r["ct"] for r in rows}) == 12  # same phase, two masks, one CT
    manifest = source / "private.csv"
    write_manifest(manifest, rows)
    plan = queue.preflight(manifest)
    assert plan.counts["cases"] == 10 and plan.counts["ready"] == 14
    assert plan.sample["study_id"] == "S0001"
    run = queue.execute(plan, tmp_path / "local", tmp_path)
    assert not run.failures and run.reused == 0
    verify(run.output, expected)
    assert "1.2.840.55555" in run.mapping.read_text()
    assert not run.mapping.is_relative_to(run.output)
    assert {p.name for p in run.output.iterdir()} == {"statistics.csv", "dictionary.csv", "failures.csv", "run.json"}
    for path in run.output.iterdir():
        text = path.read_text()
        assert all(word not in text for word in ("SENSITIVE_NAME", "private.csv", "1.2.840.55555",
                                                  "series_uid", "mask_revision", str(tmp_path)))
    assert {r["field"] for r in table(run.output, "dictionary.csv")} == set(run.rows[0])
    assert json.loads((run.output / "run.json").read_text())["studies"] == 10


def test_hundred_force_exit_resume_and_compare(tmp_path):
    output = tmp_path / "export"
    output.mkdir()
    rows, expected = cohort(tmp_path, 100)
    expected = {key: value for key, value in expected.items() if int(key[0][1:]) <= 90}
    extra = [r for r in rows if int(r["study_id"][1:]) > 90 and r["region_id"] == "R001" and r["phase"] == "0"]
    rows = rows[:len(expected)] + extra + [extra[0], extra[1]]
    for r in extra[2:4]:
        (tmp_path / r["mask"]).unlink()
    for r in extra[4:6]:
        (tmp_path / r["ct"]).write_bytes(b"broken")
    for r in extra[6:8]:
        change_file(tmp_path / r["mask"], shift=.2)
    change_file(tmp_path / extra[8]["mask"], modify=np.zeros_like)
    change_file(tmp_path / extra[9]["ct"], metadata={"unit": "SUV"})
    manifest = tmp_path / "study.csv"
    write_manifest(manifest, rows)
    plan = queue.preflight(manifest)
    assert plan.counts == dict(cases=90, ready=126, tasks=126, missing=2, duplicate=4, incompatible=6,
                                invalidFeatures=0)
    assert queue.Counter(i.reason for i in plan.issues) == dict(
        duplicate=4, missing=2, format=2, geometry=2, empty=1, unit=1)
    assert len({i.study_id for i in plan.issues}) == 10
    code = """import os, sys
from pathlib import Path
from voxplane.application.ct_batch_queue import execute, preflight
root = Path(sys.argv[1])
def kill(event):
    if event.get('done') == 47:
        os._exit(77)
execute(preflight(root / 'study.csv'), root / 'recovery', root / 'export', progress=kill)
"""
    assert subprocess.run([sys.executable, "-c", code, str(tmp_path)], timeout=60).returncode == 77
    assert not list(output.iterdir())
    assert len(list((tmp_path / "recovery/tasks").glob("*.json"))) == 47
    resumed = queue.execute(queue.preflight(manifest), tmp_path / "recovery", output)
    assert resumed.reused == 47
    uninterrupted = queue.execute(plan, tmp_path / "fresh", output)
    assert resumed.rows == uninterrupted.rows and resumed.failures == uninterrupted.failures
    verify(resumed.output, expected)
    for name in ("statistics.csv", "failures.csv", "dictionary.csv"):
        assert (resumed.output / name).read_bytes() == (uninterrupted.output / name).read_bytes()


@pytest.mark.parametrize("case,reason", [
    ("phase", "source"), ("series_uid", "source"), ("region_id", "source"), ("mask_revision", "source"),
    ("binary", "binary"), ("nan", "samples"), ("escape", "path"), ("free_text", "identity"),
    ("detached", "format"), ("indented_detached", "format"),
])
def test_reject_unsafe_and_ambiguous_inputs(tmp_path, case, reason):
    rows, _ = cohort(tmp_path, 2)
    row = rows[0]
    if case == "binary":
        change_file(tmp_path / row["mask"], modify=lambda a: a * 2)
    elif case == "nan":
        change_file(tmp_path / row["ct"], modify=lambda a: np.full_like(a, np.nan))
    elif case == "escape":
        row["mask"] = "../private.nrrd"
    elif case in ("detached", "indented_detached"):
        path = tmp_path / row["ct"]
        header, payload = path.read_bytes().split(b"\n\n", 1)
        indent = "  " if case == "detached" else "\u00a0"
        path.write_bytes(header + f"\n{indent}data file: unlisted.raw\n\n".encode())
        (tmp_path / "unlisted.raw").write_bytes(payload)
    elif case == "free_text":
        row["study_id"] = "=password()"
    else:
        change_file(tmp_path / row["mask"], metadata={case: "7"})
    manifest = tmp_path / "a.csv"
    write_manifest(manifest, rows)
    plan = queue.preflight(manifest)
    assert [i.reason for i in plan.issues] == [reason]
    run = queue.execute(plan, tmp_path / "local", tmp_path)
    assert len(run.rows) == 1
    assert "password" not in (run.output / "failures.csv").read_text()


def test_pause_cancel_recover_and_retry_only_failure(tmp_path, monkeypatch):
    output = tmp_path / "export"
    output.mkdir()
    rows, expected = cohort(tmp_path, 3)
    manifest, root = tmp_path / "a.csv", tmp_path / "local"
    write_manifest(manifest, rows)
    plan = queue.preflight(manifest)
    cancel, pause, stopped = Event(), Event(), Event()
    def progress(event):
        if event.get("done") == 1:
            pause.set()
        if event.get("paused"):
            stopped.set()
    def stop():
        stopped.wait(5)
        cancel.set()
    thread = Thread(target=stop)
    thread.start()
    with pytest.raises(InterruptedError):
        queue.execute(plan, root, output, progress=progress, cancel=cancel, pause=pause)
    thread.join()
    assert stopped.is_set() and not list(output.iterdir())

    original = queue.statistics
    def flaky(inputs):
        if inputs.volume.series_uid.endswith(".2"):
            raise RuntimeError("SENSITIVE_NAME")
        return original(inputs)
    monkeypatch.setattr(queue, "statistics", flaky)
    partial = queue.execute(plan, root, output)
    assert len(partial.rows) == 2 and partial.reused == 1
    assert [f.reason for f in partial.failures] == ["calculation"]
    assert "SENSITIVE_NAME" not in (partial.output / "failures.csv").read_text()
    called = []
    def track(inputs):
        called.append(inputs.volume.series_uid)
        return original(inputs)
    monkeypatch.setattr(queue, "statistics", track)
    retried = queue.execute(plan, root, output, retry=partial)
    assert retried.reused == 2 and called == ["1.2.840.55555.2"]
    verify(retried.output, expected)


def test_revalidate_frozen_inputs_receipts_versions_and_manifest(tmp_path, monkeypatch):
    rows, _ = cohort(tmp_path, 2)
    manifest, root = tmp_path / "a.csv", tmp_path / "local"
    write_manifest(manifest, rows)
    plan = queue.preflight(manifest)
    queue.execute(plan, root, tmp_path)
    assert queue.execute(plan, root, tmp_path).reused == 2
    next((root / "tasks").glob("*.json")).write_bytes(b"broken")
    assert queue.execute(plan, root, tmp_path).reused == 1
    change_file(tmp_path / rows[0]["ct"], modify=lambda a: a + 123)
    stale = queue.execute(plan, root, tmp_path)
    assert [i.reason for i in stale.failures] == ["changed"] and len(stale.rows) == 1
    fresh = queue.execute(queue.preflight(manifest), root, tmp_path)
    assert fresh.reused == 1 and fresh.rows[0]["mean_hu"] == plan.sample["mean_hu"] + 123
    rows[1]["mask_revision"] = "2"
    change_file(tmp_path / rows[1]["mask"], metadata={"mask_revision": "2"})
    write_manifest(manifest, rows)
    with pytest.raises(InputError, match="changed"):
        queue.execute(plan, root, tmp_path)
    assert queue.execute(queue.preflight(manifest), root, tmp_path).reused == 1
    monkeypatch.setattr(queue, "STATISTICS", "v2")
    assert queue.execute(queue.preflight(manifest), root, tmp_path).reused == 0


def test_adjacent_masks_share_only_the_ct_decode_within_each_pass(tmp_path, monkeypatch):
    from voxplane.application import ct_batch
    rows, expected = cohort(tmp_path, 5)
    manifest = tmp_path / "study.csv"
    write_manifest(manifest, rows)
    reads = []

    def track(path):
        reads.append(path.name)
        return read_nrrd(path)

    monkeypatch.setattr(ct_batch, "read_nrrd", track)
    plan = queue.preflight(manifest)
    shared = rows[-3]["ct"]
    assert shared == rows[-2]["ct"] and shared != rows[-1]["ct"]
    assert reads.count(shared) == 1
    run = queue.execute(plan, tmp_path / "local", tmp_path)
    verify(run.output, expected)
    assert reads.count(shared) == 2
    assert all(reads.count(row["mask"]) == 2 for row in rows)
    assert reads.count(rows[-1]["ct"]) == 2


def test_recheck_shared_ct_bytes_even_with_same_path_size_and_timestamp(tmp_path):
    rows, _ = cohort(tmp_path, 5)
    manifest = tmp_path / "study.csv"
    write_manifest(manifest, rows[-3:-1])
    plan = queue.preflight(manifest)
    root = tmp_path / "local"
    assert len(queue.execute(plan, root, tmp_path).rows) == 2
    path = tmp_path / rows[-3]["ct"]
    before = path.stat()
    content = path.read_bytes()
    changed = content.replace(b"1.2.840.55555.5", b"1.2.840.55555.6", 1)
    assert changed != content and len(changed) == len(content)

    def replace_after_first(event):
        if event.get("done") == 1:
            path.write_bytes(changed)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    run = queue.execute(plan, root, tmp_path, progress=replace_after_first)
    assert run.reused == 1
    assert [row["region_id"] for row in run.rows] == ["R001"]
    assert [(f.line, f.reason) for f in run.failures] == [(3, "source")]


def test_ct_changed_while_decoding_does_not_enter_the_cache(tmp_path, monkeypatch):
    from voxplane.application import ct_batch
    rows, _ = cohort(tmp_path, 5)
    manifest = tmp_path / "study.csv"
    write_manifest(manifest, rows[-3:-1])
    shared = tmp_path / rows[-3]["ct"]
    original = shared.read_bytes()
    calls = []

    def mutate_once(path):
        result = read_nrrd(path)
        if path == shared:
            calls.append(path)
            if len(calls) == 1:
                shared.write_bytes(original[:-1])
        return result

    def restore(event):
        if event["checked"] == 1:
            shared.write_bytes(original)

    monkeypatch.setattr(ct_batch, "read_nrrd", mutate_once)
    plan = queue.preflight(manifest, progress=restore)
    assert [(i.line, i.reason) for i in plan.issues] == [(2, "changed")]
    assert [job.region.region_id for job in plan.jobs] == ["R002"]
    assert len(calls) == 2


def test_real_radiomics_independent_feature_failure_and_reuse(tmp_path):
    python = os.environ.get("VOXPLANE_RADIOMICS_PYTHON")
    if not python:
        pytest.skip("Set VOXPLANE_RADIOMICS_PYTHON to the managed interpreter")
    volume, record = phantom()
    row = write_region(tmp_path, "S001", "R01", 1, volume, record, 0)
    flat = dict(record, mask=record["mask"][:1])
    other = write_region(tmp_path, "S001", "R02", 1, volume, flat, 0)
    manifest, root = tmp_path / "a.csv", tmp_path / "local"
    write_manifest(manifest, [row, other])
    assert queue.preflight(manifest, features=True, tools_root=tmp_path).tool_missing
    queue.execute(queue.preflight(manifest), root, tmp_path)
    plan = queue.preflight(manifest, features=True, python=python)
    assert plan.counts["invalidFeatures"] == 1
    result = queue.execute(plan, root, tmp_path)
    assert result.reused == 2 and [issue.reason for issue in result.failures] == ["extent"]
    good, flat = table(result.output)
    assert len([k for k in good if k.startswith("original_")]) == 14
    assert float(good["original_shape_VoxelVolume"]) == pytest.approx(50.4)
    assert float(good["original_firstorder_Mean"]) == -12.5
    assert float(good["original_glcm_Contrast"]) == pytest.approx(9 / 13)
    assert flat["original_firstorder_Mean"] == "" and float(flat["mean_hu"]) == -12.5
    assert queue.execute(plan, root, tmp_path).reused == 3


def test_conflicts_do_not_fall_back_to_first_row(tmp_path):
    rows, _ = cohort(tmp_path, 3)
    manifest = tmp_path / "a.csv"
    write_manifest(manifest, [
        *rows,
        dict(rows[0], mask_revision="2", mask="../unsafe.nrrd"),
        dict(rows[1], study_id="S020"),
    ])
    plan = queue.preflight(manifest)
    assert [job.region.study_id for job in plan.jobs] == ["S0003"]
    assert [i.reason for i in plan.issues] == ["duplicate", "source", "path", "source"]


def test_failed_checkpoint_and_failed_export_recover_without_partial_table(tmp_path, monkeypatch):
    output = tmp_path / "export"
    output.mkdir()
    rows, expected = cohort(tmp_path, 3)
    manifest, root = tmp_path / "a.csv", tmp_path / "local"
    write_manifest(manifest, rows)
    plan = queue.preflight(manifest)
    root.mkdir()
    with pytest.raises(InputError, match="output"):
        queue.execute(plan, root, root)
    atomic_write = queue.atomic_write
    damaged = []
    def fail_once(path, data):
        if path.parent.name == "tasks" and not damaged:
            damaged.append(path)
            raise OSError("out of space")
        atomic_write(path, data)
    monkeypatch.setattr(queue, "atomic_write", fail_once)
    partial = queue.execute(plan, root, output)
    assert [f.reason for f in partial.failures] == ["calculation"] and len(partial.rows) == 2
    def fail_export(path, data):
        if path.name == "statistics.csv":
            raise PermissionError
        atomic_write(path, data)
    monkeypatch.setattr(queue, "atomic_write", fail_export)
    with pytest.raises(PermissionError):
        queue.execute(plan, root, output, retry=partial)
    assert list(output.iterdir()) == [partial.output]
    monkeypatch.setattr(queue, "atomic_write", atomic_write)
    monkeypatch.setattr(queue, "statistics", lambda _: pytest.fail("unexpected recompute"))
    run = queue.execute(queue.preflight(manifest, root=root), root, output)
    assert run.reused == 3 and not run.failures
    verify(run.output, expected)


def test_voi_snapshot_phase_and_grid(tmp_path):
    from isotome_core.mpr_voi import evaluate_voi
    volume = ct()
    record, _ = mask_record(volume, np.ones((4, 4, 4), bool), (1, 2, 3), name="ROI", phase=2)
    for key in ("mask", "mask_affine", "mask_offset"):
        del record[key]
    record["kind"] = "voi"
    with pytest.raises(InputError, match="source"):
        write_region(tmp_path, "S1", "R1", "deadbeef", volume, record, phase=1)
    row = write_region(tmp_path, "S1", "R1", "deadbeef", volume, record, phase=2)
    manifest = tmp_path / "a.csv"
    write_manifest(manifest, [row])
    run = queue.execute(queue.preflight(manifest), tmp_path / "local", tmp_path)
    verify(run.output, {("S1", 2, "R1"): evaluate_voi(volume, record["region"]).metrics})
