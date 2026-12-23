"""Edits belong to the visible tabs until the incoming workspace replaces them."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import copytree
from threading import Event

import pytest

from test_dicom_tags import qt_app, wait_until
from test_workspace_pending_edits import finish_save, hold_save, named
from test_workspace_persistence import draw_length
from test_workspace_retained_tabs import edited
from voxplane.i18n.widgets import QMessageBox
from voxplane.ui.controller import recent_workspace_checks
from voxplane.ui.dialogs import local_import_dialog


def pending_target(tmp_path):
    fixture = Path(__file__).parent / "fixtures/upgrades/v2.5.0"
    document = json.loads((fixture / "workspace.voxworkspace").read_bytes())
    root = tmp_path / "other"
    root.mkdir()
    for record in document["series"]:
        for source in record["sources"]:
            source["path"] = str(root / source["relative"])
    target = root / "other.voxworkspace"
    target.write_text(json.dumps(document), encoding="utf-8")
    relocated = copytree(fixture / "images", tmp_path / "elsewhere")
    return target, relocated


def answer_prompt(monkeypatch, answer):
    calls = []

    def question(*args):
        calls.append(True)
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    return calls


@pytest.mark.parametrize("outcome", ["ready", "cancel", "missing", "remove", "clear"])
@pytest.mark.parametrize("when", ["before", "during"])
def test_recent_check_preserves_completed_edit(edited, tmp_path, monkeypatch, when, outcome):
    doc, ws, current = named(edited, tmp_path)
    original = current.read_bytes()
    other = tmp_path / "other.voxworkspace"
    if outcome != "missing":
        other.write_bytes(original)
    doc._remember_recent(other)
    wait_until(lambda: not doc._recent_checks._pending, timeout=15000)
    assert not doc.dirty and doc.hasContent
    tab = ws.activeTab
    asked = answer_prompt(monkeypatch, QMessageBox.Cancel)
    check = recent_workspace_checks._check_file
    proceed = Event()

    def inspect(*args):
        proceed.wait(timeout=15)
        check(*args)

    monkeypatch.setattr(recent_workspace_checks, "_check_file", inspect)
    try:
        if when == "before":
            mark = draw_length(ws.activeViewport)
        assert doc.openRecent(str(other)) and doc.busy
        if when == "during":
            mark = draw_length(ws.activeViewport)
        wait_until(lambda: not tab._edit_history._timer.isActive())
        assert tab._edit_history.canUndo
        if outcome == "cancel":
            doc.cancel()
        elif outcome == "remove":
            assert doc.removeRecent(str(other))
        elif outcome == "clear":
            assert doc.clearRecent()
    finally:
        proceed.set()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.dirty and doc._recovery_dirty and ws.activeTab is tab
    assert mark in ws.activeViewport._measure_controller._measurements
    assert asked == ([True] if outcome == "ready" else [])
    assert current.read_bytes() == original and doc.path == str(current)


@pytest.mark.parametrize("timer", [True, False])
@pytest.mark.parametrize("outcome", ["ready", "failed", "canceled"])
def test_changes_while_loading_survive(edited, tmp_path, monkeypatch, timer, outcome):
    doc, ws, current = named(edited, tmp_path)
    tab = ws.activeTab
    before = current.read_bytes()
    loads = []
    monkeypatch.setattr(doc, "_submit", lambda job, kind: loads.append(job) or True)
    assert doc.restore_from(current)
    mark = draw_length(ws.activeViewport)
    if timer:
        wait_until(lambda: not tab._edit_history._timer.isActive())
    if outcome == "failed":
        doc._accept(dict(kind="load", error="failed"))
    else:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(loads.pop()).result(timeout=15)
            if outcome == "canceled":
                doc.cancel()
            doc._accept(result)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.dirty and doc.isError and not doc.restoring
    assert ws.activeTab is tab and mark in ws.activeViewport._measure_controller._measurements
    assert before == current.read_bytes()
    assert doc.message


def test_last_montage_frame_does_not_cancel_an_approved_open(edited, tmp_path, monkeypatch):
    doc, ws, current = named(edited, tmp_path)
    app, record = edited
    app.panelController.openSeriesView(record.series_instance_uid, "montage")
    wait_until(lambda: ws.activeTabType == "montage" and ws.activeLoadState.status == "ready")
    loads = []
    monkeypatch.setattr(doc, "_submit", lambda job, kind: loads.append(job) or True)
    assert doc.restore_from(current)
    ws.activeViewport.displayStateChanged.emit()
    with ThreadPoolExecutor(max_workers=1) as pool:
        doc._accept(pool.submit(loads.pop()).result(timeout=15))
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.isError and ws.activeTabType == "2d"


def test_save_does_not_overwrite_pending_workspace(edited, tmp_path):
    doc, ws, current = named(edited, tmp_path)
    target, _ = pending_target(tmp_path)
    before = target.read_bytes()
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources
    mark = draw_length(ws.activeViewport)
    ok = doc.save_to(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert before == target.read_bytes()
    assert not ok and doc.isError and doc.dirty
    assert doc.hasMissingSources and mark in ws.activeViewport._measure_controller._measurements


@pytest.mark.parametrize("action", ["skip", "locate"])
@pytest.mark.parametrize("answer", ["cancel", "discard", "save", "clean", "already_asked"])
def test_missing_offer_covers_only_previous_edits(edited, tmp_path, monkeypatch, action, answer):
    doc, ws, current = named(edited, tmp_path)
    old = current.read_bytes()
    target, relocated = pending_target(tmp_path)
    other = target.read_bytes()
    tab = ws.activeTab
    decision = {"cancel": QMessageBox.Cancel, "save": QMessageBox.Save}.get(answer, QMessageBox.Discard)
    asked = answer_prompt(monkeypatch, decision)
    monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(relocated)])
    if answer == "already_asked":
        draw_length(ws.activeViewport)
        assert doc._confirm_replace(target)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and ws.activeTab is tab
    if answer not in {"clean", "already_asked"}:
        mark = draw_length(ws.activeViewport)
        if action == "locate":
            wait_until(lambda: doc.dirty)
    if action == "skip":
        doc.skipMissing()
    else:
        doc.locateMissing()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert target.read_bytes() == other
    assert asked == ([] if answer == "clean" else [True])
    assert (current.read_bytes() != old) == (answer == "save")
    if answer == "cancel":
        assert doc.dirty and ws.activeTab is tab and doc.hasMissingSources
        assert mark in ws.activeViewport._measure_controller._measurements
    else:
        assert ws.activeTab is not tab and not doc.hasMissingSources
        if action == "locate":
            assert not doc.isError and ws.activeTab is not None
        if answer == "save":
            assert doc.restore_from(current)
            wait_until(lambda: not doc.busy, timeout=15000)
            assert mark in ws.activeViewport._measure_controller._measurements


@pytest.mark.parametrize("outcome", ["error", "another_edit"])
def test_failed_or_outdated_save_cannot_resume_later(edited, tmp_path, monkeypatch, outcome):
    doc, ws, current = named(edited, tmp_path)
    tab = ws.activeTab
    target, relocated = pending_target(tmp_path)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources
    asked = answer_prompt(monkeypatch, QMessageBox.Save)
    saves = hold_save(doc, monkeypatch)
    mark = draw_length(ws.activeViewport)
    monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(relocated)])
    doc.locateMissing()
    assert asked == [True] and len(saves) == 1
    if outcome == "error":
        saves.clear()
        doc._accept(dict(kind="save", error="failed"))
    else:
        ws.activeViewport._measure_controller.clear_all()
        finish_save(doc, saves)
        saves.clear()
    assert doc.dirty and not doc.busy and doc.hasMissingSources and ws.activeTab is tab
    assert (mark in ws.activeViewport._measure_controller._measurements) == (outcome == "error")
    assert doc.save_to(current)
    finish_save(doc, saves)
    assert not doc.busy and not doc.dirty and doc.hasMissingSources and ws.activeTab is tab


def test_picker_return_must_match_the_original_offer(edited, tmp_path, monkeypatch):
    doc, ws, current = named(edited, tmp_path)
    target, relocated = pending_target(tmp_path)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources

    def select():
        # Simulate a different workspace load completing in the native picker.
        assert doc.restore_from(current)
        wait_until(lambda: not doc.busy, timeout=15000)
        assert not doc.hasMissingSources and not doc.isError
        return [str(relocated)]

    monkeypatch.setattr(local_import_dialog, "select_import_paths", select)
    doc.locateMissing()
    assert not doc.busy and doc.path == str(current) and ws.activeTab is not None


@pytest.mark.parametrize("previous_copy", [False, True])
def test_recovery_continues_for_current_tabs_while_another_document_waits(edited, tmp_path, previous_copy):
    doc, ws, current = named(edited, tmp_path)
    assert doc.setAutomaticRecovery(True)
    doc._autosave.stop()
    backup = Path(doc.recoveryPath)
    if previous_copy:
        assert doc.save_to(backup, recovery=True)
        wait_until(lambda: not doc.busy, timeout=15000)
    old = backup.read_bytes() if previous_copy else None
    original = current.read_bytes()
    target, _ = pending_target(tmp_path)
    other = target.read_bytes()
    tab = ws.activeTab
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and not doc.recoveryAvailable
    pending = doc._pending
    mark = draw_length(ws.activeViewport)
    wait_until(lambda: doc.dirty)
    assert doc.recoveryState == "pending"
    doc._autosave.timeout.emit()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc._pending is pending and ws.activeTab is tab and doc.dirty
    assert current.read_bytes() == original and target.read_bytes() == other
    assert doc.recoveryState == "saved" and backup.read_bytes() != old
    assert doc.restore_from(backup)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert mark in ws.activeViewport._measure_controller._measurements


@pytest.mark.parametrize("alias", [False, True])
@pytest.mark.parametrize("discard", [False, True])
def test_only_an_explicit_discard_removes_a_pending_recovery(edited, tmp_path, alias, discard, monkeypatch):
    from voxplane.i18n import message

    doc, ws, current = named(edited, tmp_path)
    assert doc.setAutomaticRecovery(True)
    doc._autosave.stop()
    backup = Path(doc.recoveryPath)
    assert doc.save_to(backup, recovery=True)
    wait_until(lambda: not doc.busy, timeout=15000)
    original = backup.read_bytes()
    target, moved = pending_target(tmp_path)
    assert doc.restore_from(target, extra_paths=[moved])
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.isError and doc._owns_recovery
    requested = target.parent / ".." / backup.name if alias else backup
    # Missing sources belong to the recovery copy. The live document must
    # remain independently writable or a failed autosave could mask the bug.
    _, record = edited
    for item in record.instances:
        item.path.unlink()
    assert doc.restore_from(requested)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and doc.recoveryAvailable
    assert doc.recoveryStatusText == message("workspace.recovery.waitingForSources")
    doc.mark_dirty()
    doc._autosave.timeout.emit()
    assert not doc.busy and doc.dirty and doc.hasMissingSources
    assert backup.read_bytes() == original
    if discard:
        doc.discardRecovery()
        assert not doc.hasMissingSources and not backup.exists() and not doc.recoveryAvailable
        assert doc.dirty and ws.activeTab is not None
    else:
        monkeypatch.setattr(doc, "_ask_new_workspace", lambda: QMessageBox.Discard)
        assert doc.newWorkspace()
        assert backup.read_bytes() == original and doc.recoveryAvailable


@pytest.mark.parametrize("action", ["locate", "skip"])
@pytest.mark.parametrize("change", ["replace", "remove"])
def test_deferred_open_requires_the_reviewed_document(edited, tmp_path, monkeypatch, action, change):
    doc, ws, current = named(edited, tmp_path)
    tab, before = ws.activeTab, current.read_bytes()
    target, relocated = pending_target(tmp_path)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources
    if change == "remove":
        target.unlink()
    else:
        other = json.loads(target.read_bytes())
        other["tabs"][0]["label"] = "Another session"
        target.write_text(json.dumps(other), encoding="utf-8")
    monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(relocated)])
    if action == "locate":
        doc.locateMissing()
    else:
        doc.skipMissing()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.isError and doc._message.key == "workspace.open.changed"
    assert ws.activeTab is tab and doc.path == str(current) and current.read_bytes() == before


def sibling_target(tmp_path, source):
    from zipfile import ZipFile
    from test_series_sidebar import phantom_series
    from voxplane.core.local_import import LocalImportStore
    from voxplane.core.workspace_document import source_manifest
    from voxplane.core.workspace_state import dumps, loads

    target, relocated = pending_target(tmp_path)
    data = loads(target.read_bytes())
    if source == "other_phase":
        from test_four_d import _cross_series_four_d
        series = _cross_series_four_d(target.parent / "phases")[1]
        last = series.phases[-1].instances[-1].path
        assert last not in {item.path for item in series.instances}
    else:
        series = phantom_series(target.parent, 2, "B", "1.2.3.99", "20261020")
        last = series.instances[-1].path
    record = source_manifest(series, LocalImportStore(), target)
    if source.startswith("legacy"):
        for item in record["instances"]:
            item.pop("content_digest")
    if source.endswith("zip"):
        last = target.parent / "original.zip"
        with ZipFile(last, "w") as output:
            for item in series.instances:
                output.write(item.path, item.path.name)
        record["sources"] = [{"path": str(last), "relative": last.name}]
    data["series"].append(record)
    target.write_bytes(dumps(data))
    return target, relocated, series, last


@pytest.mark.parametrize("source", ["last", "legacy", "zip", "other_phase"])
@pytest.mark.parametrize("changed", [True, False])
def test_skip_rechecks_all_retained_sources(edited, tmp_path, source, changed):
    doc, ws, current = named(edited, tmp_path)
    tab = ws.activeTab
    target, _, series, last = sibling_target(tmp_path, source)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and ws.activeTab is tab
    assert [s.series_instance_uid for s in doc._pending["snapshot"].series] == [series.series_instance_uid]
    if changed:
        with last.open("r+b") as stream:
            stream.seek(-1, 2)
            byte = stream.read(1)[0]
            stream.seek(-1, 2)
            stream.write(bytes([byte ^ 1]))
    doc.skipMissing()
    wait_until(lambda: not doc.busy, timeout=15000)
    if changed:
        assert ws.activeTab is tab and doc.path == str(current)
        assert doc.hasMissingSources and doc.isError and doc._message.key == "workspace.open.sourceChanged"
    else:
        assert not doc.hasMissingSources and ws.activeTab is not tab
        assert edited[0]._series_catalog.get_series(series.series_instance_uid) is not None


@pytest.mark.parametrize("source", ["legacy", "legacy_zip"])
@pytest.mark.parametrize("changed", [True, False])
def test_legacy_siblings_remain_bound_across_location_attempts(edited, tmp_path, monkeypatch, source, changed):
    from zipfile import ZipFile

    doc, ws, current = named(edited, tmp_path)
    target, relocated, series, last = sibling_target(tmp_path, source)
    tab, original = ws.activeTab, target.read_bytes()
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.hasMissingSources and len(doc._pending["snapshot"].series) == 1
    member = series.instances[-1].path
    data = member.read_bytes()
    if changed:
        data = data[:-1] + bytes([data[-1] ^ 1])
    if source == "legacy_zip":
        with ZipFile(last, "w") as output:
            output.comment = b"Repacked"
            for item in series.instances:
                output.writestr(item.path.name, data if item.path == member else item.path.read_bytes())
    else:
        last.write_bytes(data)
    empty = tmp_path / "empty"
    empty.mkdir()
    for folder in (empty, relocated):
        monkeypatch.setattr(local_import_dialog, "select_import_paths", lambda: [str(folder)])
        doc.locateMissing()
        wait_until(lambda: not doc.busy, timeout=15000)
    assert target.read_bytes() == original
    if changed:
        assert doc.isError and doc.hasMissingSources and doc.path == str(current)
        assert ws.activeTab is tab and series.series_instance_uid in doc._pending["missing"]
    else:
        assert not doc.isError and not doc.hasMissingSources and ws.activeTab is not tab


@pytest.mark.parametrize("outcome", ["edit", "cancel"])
def test_changes_while_skipping_preserve_the_extracted_offer(edited, tmp_path, monkeypatch, outcome):
    doc, ws, current = named(edited, tmp_path)
    target, _, _, _ = sibling_target(tmp_path, "zip")
    tab = ws.activeTab
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    pending = doc._pending
    extracted = pending["snapshot"].series[0].instances[-1].path
    assert extracted.is_file()
    jobs = []
    with monkeypatch.context() as patch:
        patch.setattr(doc, "_submit", lambda job, kind: jobs.append(job) or True)
        doc.skipMissing()
        assert doc.busy and len(jobs) == 1
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(jobs.pop()).result(timeout=15)
        if outcome == "edit":
            mark = draw_length(ws.activeViewport)
        else:
            doc.cancel()
        doc._accept(result)
    assert ws.activeTab is tab and doc.isError and doc.path == str(current)
    assert doc._pending is pending and extracted.is_file()
    if outcome == "edit":
        assert doc.dirty and mark in ws.activeViewport._measure_controller._measurements
        answer_prompt(monkeypatch, QMessageBox.Discard)
    doc.skipMissing()
    wait_until(lambda: not doc.busy, timeout=15000)
    assert not doc.hasMissingSources and ws.activeTab is not tab and extracted.is_file()


def test_replaced_document_while_scanning_cannot_replace_the_tabs(edited, tmp_path, monkeypatch):
    from voxplane.ui.controller import workspace_document_controller as controller

    doc, ws, current = named(edited, tmp_path)
    tab, other = ws.activeTab, tmp_path / "scanning.voxworkspace"
    other.write_bytes(current.read_bytes())
    scan = controller.load_referenced_series

    def replace_after_scan(*args, **kwargs):
        result = scan(*args, **kwargs)
        current_copy = tmp_path / "replacement.voxworkspace"
        current_copy.write_bytes(other.read_bytes() + b" ")
        current_copy.replace(other)
        return result

    monkeypatch.setattr(controller, "load_referenced_series", replace_after_scan)
    assert doc.restore_from(other)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.isError and doc._message.key == "workspace.open.changed"
    assert ws.activeTab is tab and doc.path == str(current)


@pytest.mark.parametrize("missing", [True, False])
def test_replacing_archive_between_extraction_and_scan_does_not_replace_tabs(
        edited, tmp_path, monkeypatch, missing):
    from zipfile import ZipFile
    from voxplane.core.local_import import LocalImportStore
    from voxplane.core.workspace_state import dumps, loads

    doc, ws, current = named(edited, tmp_path)
    target, relocated, series, archive = sibling_target(tmp_path, "zip")
    if not missing:
        data = loads(target.read_bytes())
        for entry in data["series"][0]["sources"]:
            entry["path"] = str(relocated / Path(entry["path"]).name)
        target.write_bytes(dumps(data))
    original = ws.activeTab
    replacement = tmp_path / "new.zip"
    with ZipFile(replacement, "w") as output:
        output.writestr("other", b"different files")
    prepare = LocalImportStore.prepare
    extracted = []

    def replace_after_extract(store, *args, **kwargs):
        files = prepare(store, *args, **kwargs)
        extracted.extend(p for p in files if store.source_for(p) == archive.resolve())
        replacement.replace(archive)
        return files

    monkeypatch.setattr(LocalImportStore, "prepare", replace_after_extract)
    assert doc.restore_from(target)
    wait_until(lambda: not doc.busy, timeout=15000)
    assert doc.isError and doc._message.key == "workspace.open.sourceChanged"
    assert not doc.hasMissingSources and doc.path == str(current) and ws.activeTab is original
    assert not edited[0]._series_catalog.get_series(series.series_instance_uid)
    assert extracted and all(not item.exists() for item in extracted)
