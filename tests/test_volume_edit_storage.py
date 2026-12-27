"""Dense 3D edit masks must stay bounded in history, documents and VTK."""
import base64
import json
import zlib

import numpy as np
import pytest

from voxplane.core import workspace_state as codec
from voxplane.ui.volume_texture import prepare_edit_mask
from voxplane.ui.workers.volume_edit_task import VolumeEditTask
from test_dicom_tags import qt_app, wait_until
from test_volume_display import loaded_tab
from test_volume_view import volume
from test_workspace_persistence import populated_app


def produce(mask, kind="crop"):
    results = []
    task = VolumeEditTask(7, kind, lambda: mask)
    task.signals.finished.connect(lambda *args: results.append(args))
    task.run()
    (_, _, result, error), = results
    assert not error, error
    return result


def test_worker_packs_dense_edits_but_neither_shared_planes_nor_render_masks(qt_app):
    shape = (257, 256, 257)
    grid = np.zeros(shape, dtype=bool)
    grid[::3, :, 9:21] = True
    packed = produce(grid)
    assert packed.nbytes == (grid.size + 7) // 8
    for part in (0, 1, 45, -1, slice(2, 7), slice(120, 120)):
        np.testing.assert_array_equal(packed[part], grid[part])
    plane = np.broadcast_to(grid[:1], shape)
    assert produce(plane) is plane
    assert produce(grid, "mask") is grid
    # Portable files that fit must keep the exact old representation.
    assert codec.dumps(packed) == codec.dumps(grid)
    assert codec.fingerprint(packed) == codec.fingerprint(grid)
    grid[:] = False
    assert packed[0].any()
    assert codec.fingerprint(packed) != codec.fingerprint(grid)


@pytest.fixture
def tiny_packing(monkeypatch):
    from voxplane.core import volume_edit_storage as storage
    monkeypatch.setattr(storage, "_PACK_THRESHOLD", 1)


def test_packed_budget_is_document_wide_and_does_not_change_plain_masks(qt_app, tiny_packing, monkeypatch):
    first = np.arange(63).reshape(3, 3, 7) % 3 == 0
    second = ~first
    pair = [produce(first), produce(second, "bed")]
    assert codec.dumps(pair) == codec.dumps([first, second])
    monkeypatch.setattr(codec, "MAX_MASK_VOXELS", 16)
    saved = codec.dumps(pair)
    restored = codec.loads(saved)
    assert all(mask.nbytes == 8 for mask in restored)
    for mask, expected in zip(restored, (first, second)):
        np.testing.assert_array_equal(mask[:], expected)
    assert codec.fingerprint(restored) == codec.fingerprint(pair)
    with pytest.raises(ValueError):
        codec.dumps(first)
    monkeypatch.setattr(codec, "MAX_MASK_VOXELS", 15)
    with pytest.raises(ValueError):
        codec.dumps(pair)
    with pytest.raises(ValueError):
        codec.loads(saved)


def test_packed_record_rejects_bad_lengths_trailing_data_and_untrusted_shapes(
        qt_app, tiny_packing, monkeypatch):
    values = np.arange(63).reshape(3, 3, 7) % 2 == 0
    monkeypatch.setattr(codec, "MAX_MASK_VOXELS", 8)
    record = codec.encode(produce(values))
    data = base64.b64decode(record["$volumeMask"])
    for raw in (data[:-1], data + b"x", zlib.compress(b"0" * 9), zlib.compress(b"0" * 7),
                zlib.compress(b"\xff" * 8)):
        with pytest.raises(ValueError):
            codec.loads(json.dumps({**record, "$volumeMask": base64.b64encode(raw).decode()}))
    for shape in ([1, 1, 65], [1, 0, 2], [True, 9, 7], [63], [3, 3, 7, 1], [2**48, 2**48, 2**48]):
        with pytest.raises(ValueError):
            codec.decode(dict(record, shape=shape))


@pytest.mark.parametrize("shape", [(9, 5, 7), (5, 5, 7), (6, 4, 3)])
@pytest.mark.parametrize("paired", [False, True])
def test_packed_layers_match_dense_vtk_coverage(qt_app, tiny_packing, shape, paired):
    grid = (9, 5, 7)
    rng = np.random.default_rng(215)
    crop, bed = (rng.random(grid) < .90 for _ in range(2))
    valid = (rng.random(shape) > .12).astype(np.uint8) * 255
    dense = (crop, bed) if paired else crop
    packed = (produce(crop), produce(bed, "bed")) if paired else produce(crop)
    expected = prepare_edit_mask(dense, grid, shape, valid)
    np.testing.assert_array_equal(prepare_edit_mask(packed, grid, shape, valid), expected)


@pytest.mark.parametrize("shape", [(13, 7, 16), (6, 7, 16), (8, 4, 8)])
@pytest.mark.parametrize("paired", [False, True])
def test_intersect_byte_aligned_edits_before_unpacking(qt_app, tiny_packing, monkeypatch, shape, paired):
    from voxplane.ui.volume_texture import resize_grid

    grid = (13, 7, 16)
    rng = np.random.default_rng(885)
    crop, bed = (rng.random(grid) > .09 for _ in range(2))
    valid = rng.integers(0, 256, shape, dtype=np.uint8)
    packed = (produce(crop), produce(bed, "bed")) if paired else produce(crop)
    expected = resize_grid(np.logical_and(crop, bed if paired else True), shape)
    expanded = []
    unpack = np.unpackbits

    def recorded(*args, **kwargs):
        values = unpack(*args, **kwargs)
        expanded.append(values.size)
        return values

    monkeypatch.setattr(np, "unpackbits", recorded)
    target = prepare_edit_mask(packed, grid, shape, valid)
    np.testing.assert_array_equal(target, np.where(expected, valid, 0))
    assert sum(expanded) == shape[0] * grid[1] * grid[2]
    if paired:
        mixed = (packed[0], bed)
        np.testing.assert_array_equal(prepare_edit_mask(mixed, grid, shape, valid), target)
    np.testing.assert_array_equal((packed[0] if paired else packed)[:], crop)


def test_dense_volume_edits_survive_undo_workspace_reopen_and_another_crop(
        qt_app, tmp_path, tiny_packing, monkeypatch):
    from voxplane.core.volume_edit import crop_keep_mask
    from voxplane.ui.workspace_snapshot import apply_edits, view_key
    from test_volume_edit import draw, wait_edit

    app, series = populated_app(tmp_path)
    try:
        ws = app.workspaceController
        ws.createTab(series.series_instance_uid, "3D", "3d")
        view = ws.activeViewport
        wait_until(lambda: view.loadState == "ready")
        shape = view.volume.modality_pixels.shape
        original = np.arange(np.prod(shape)).reshape(shape)
        crop, bed = original % 7 != 0, original % 9 != 0
        packed_bytes = (original.size + 7) // 8
        monkeypatch.setattr(codec, "MAX_MASK_VOXELS", 2 * packed_bytes)
        history = ws.activeTab.historyController
        for kind, mask in (("crop", crop), ("bed", bed)):
            view._start_edit(kind, lambda: mask)
            wait_edit(qt_app, view)
            assert history.capture(), history.error
        np.testing.assert_array_equal(view.visible_mask, crop & bed)
        history.undo()
        assert not view.bedRemovalEnabled and view.crop_mask.nbytes == packed_bytes
        np.testing.assert_array_equal(view.visible_mask, crop)
        history.redo()
        np.testing.assert_array_equal(view.visible_mask, crop & bed)
        path = tmp_path / "tilt.voxworkspace"
        manager = app.workspaceDocumentController
        assert manager.save_to(path)
        wait_until(lambda: not manager.busy, timeout=15000)
        assert not manager.isError, manager.message
        assert manager.restore_from(path)
        wait_until(lambda: not manager.busy, timeout=20000)
        assert not manager.isError, manager.message
        new_view = ws.activeViewport
        assert new_view is not view and new_view.bedRemovalEnabled
        for result, expected in zip(new_view.render_mask, (bed, crop)):
            assert result.nbytes == packed_bytes
            np.testing.assert_array_equal(result[:], expected)
        np.testing.assert_array_equal(new_view.visible_mask, crop & bed)
        for bad in (dict(crop=produce(crop.transpose(2, 1, 0))),
                    dict(crop=produce(crop[:1]), cropGrid=shape)):
            with pytest.raises(ValueError):
                apply_edits(ws.activeTab, {"views": {view_key(new_view): bad}})
            np.testing.assert_array_equal(new_view.visible_mask, crop & bed)
        points = [(0, 0), (320, 0), (320, 480), (0, 480)]
        new_view.setViewFace("A")
        expected = crop_keep_mask(new_view.volume.geometry, new_view.state, (640, 480),
                                  points, "outside", crop)
        draw(new_view, points, "outside")
        wait_edit(qt_app, new_view)
        np.testing.assert_array_equal(new_view.visible_mask, expected & bed)
    finally:
        app.shutdown()


def test_redo_keeps_only_compressed_data_until_worker_requests_plane(qt_app, tiny_packing, monkeypatch):
    import weakref
    from types import SimpleNamespace
    from test_volume_view import make_tab
    from voxplane.ui.controller.edit_history_controller import EditHistoryController

    tab = make_tab("edit")
    history = tab._edit_history = EditHistoryController(tab)
    try:
        view = tab.activeViewport
        shape = (33, 15, 13)
        view.volume = SimpleNamespace(modality_pixels=np.zeros(shape, dtype=np.float32))
        expected = np.arange(np.prod(shape)).reshape(shape) % 7 == 2
        view.crop_mask = produce(expected)
        view._update_mask()
        assert history.capture()
        before = weakref.ref(view.crop_mask)
        with monkeypatch.context() as m:
            m.setattr(zlib, "decompressobj", lambda: pytest.fail("GUI tried to decompress an edit"))
            history.undo()
            assert before() is None
            history.redo()
            assert view.hasCrop and history.capture()
        np.testing.assert_array_equal(view.crop_mask[17], expected[17])
        # Reading it on the worker must not attach a new full cache to history.
        after = weakref.ref(view.crop_mask)
        history.undo()
        assert after() is None
    finally:
        tab.dispose()


@pytest.mark.parametrize("enabled,with_bed", [(True, False), ("false", True), (1, True)])
def test_missing_or_invalid_table_removal_record_does_not_change_the_live_view(
        qt_app, loaded_tab, enabled, with_bed):
    from voxplane.ui.workspace_snapshot import apply_edits, view_key

    view = loaded_tab.activeViewport
    original = view.crop_mask = np.ones_like(view.volume.modality_pixels, dtype=bool)
    view._update_mask()
    state = dict(crop=None, bed=original if with_bed else None, bedEnabled=enabled)
    with pytest.raises(ValueError):
        apply_edits(loaded_tab, {"views": {view_key(view): state}})
    assert view.crop_mask is original and not view.bedRemovalEnabled


def test_history_accounts_for_a_packed_and_a_plain_layer_together(qt_app, loaded_tab, tiny_packing, monkeypatch):
    from voxplane.ui.controller.edit_history_controller import EditHistoryController

    view = loaded_tab.activeViewport
    history = EditHistoryController(loaded_tab)
    try:
        dense = np.ones_like(view.volume.modality_pixels, dtype=bool)
        view.crop_mask = produce(dense)
        view._bed_mask = dense.copy()
        view._update_mask()
        limit = dense.size + view.crop_mask.nbytes
        monkeypatch.setattr(codec, "MAX_MASK_VOXELS", limit - 1)
        assert not history.capture() and history.error
        monkeypatch.setattr(codec, "MAX_MASK_VOXELS", limit)
        assert history.capture() and history.canUndo
    finally:
        history.dispose()


def test_large_legacy_edit_uses_checked_stream_without_expanding_or_changing_format(
        tiny_packing, monkeypatch):
    from voxplane.core.volume_edit_storage import PackedEditMask

    values = np.arange(385).reshape(5, 7, 11) % 3 == 1
    legacy = codec.dumps(dict(crop=values, bed=~values, bedEnabled=True))
    assert b'"$volumeMask"' not in legacy
    with monkeypatch.context() as m:
        m.setattr(np, "unpackbits", lambda *a, **kw: pytest.fail("Expanded a complete dense edit"))
        restored = codec.loads(legacy)
        assert codec.dumps(restored) == legacy
    for key, grid in (("crop", values), ("bed", ~values)):
        assert isinstance(restored[key], PackedEditMask)
        np.testing.assert_array_equal(restored[key][:], grid)
    # VOI and shared planes must stay ordinary arrays. In particular, a
    # broadcast crop needs exactly one axis with a single stored sample.
    other = codec.loads(codec.dumps(dict(mask=values, crop=values)))
    assert all(type(v) is np.ndarray for v in other.values())
    plane = dict(crop=values[:1], cropGrid=values.shape, bed=~values, bedEnabled=True)
    loaded = codec.loads(codec.dumps(plane))
    assert isinstance(loaded["crop"], np.ndarray)
    assert isinstance(loaded["bed"], PackedEditMask)
    monkeypatch.setattr(codec, "MAX_MASK_VOXELS", values.size)
    with pytest.raises(ValueError):
        codec.loads(legacy)


@pytest.mark.parametrize("kind", ["bed", "crop"])
def test_cancel_during_packing_stops_before_next_block_and_allows_retry(qt_app, monkeypatch, kind):
    from voxplane.core import volume_edit_storage as storage

    grid = np.ones((17, 1024, 1024), dtype=bool)
    task = VolumeEditTask(7, kind, lambda: grid)
    results, blocks = [], []
    task.signals.finished.connect(lambda *args: results.append(args))
    pack = np.packbits

    def interrupt(block):
        blocks.append(block.size)
        task.cancel()
        return pack(block)

    with monkeypatch.context() as m:
        m.setattr(storage.np, "packbits", interrupt)
        task.run()
    assert len(blocks) == 1 and blocks[0] < grid.size
    assert results == []
    retry = produce(grid, kind)
    assert isinstance(retry, storage.PackedEditMask)
    assert retry[-1].all()


@pytest.mark.parametrize("recovery", [False, True])
def test_closed_volume_edits_save_off_ui_and_share_a_storage_budget(
        qt_app, tmp_path, tiny_packing, monkeypatch, recovery):
    from threading import get_ident
    from test_volume_edit import wait_edit

    app, series = populated_app(tmp_path, settings_path=tmp_path / "settings.json")
    try:
        ws, doc = app.workspaceController, app.workspaceDocumentController
        doc._autosave.stop()
        expected = []
        for step in (2, 3):
            ws.createTab(series.series_instance_uid, "3D", "3d")
            view = ws.activeViewport
            wait_until(lambda: view.loadState == "ready")
            shape = view.volume.modality_pixels.shape
            crop = np.arange(np.prod(shape)).reshape(shape) % step != 0
            expected.append(crop)
            view._start_edit("crop", lambda: crop)
            wait_edit(qt_app, view)
            assert ws.closeTab(ws.activeTabId)
        assert doc.closedTabCount == 2
        assert all(b'"$mask"' in data for data in ws._closed_tab_snapshots.values())
        # Both tabs were small enough for a legacy record in isolation.
        # The combined file has to budget their packed sizes together.
        monkeypatch.setattr(codec, "MAX_MASK_VOXELS", crop.size)
        threads = []
        gui, decode = get_ident(), codec.decode_bits

        def trace(*a, **kw):
            threads.append(get_ident())
            return decode(*a, **kw)

        target = doc._recovery_path if recovery else tmp_path / "closed.voxworkspace"
        with monkeypatch.context() as m:
            m.setattr(codec, "decode_bits", trace)
            assert doc.save_to(target, recovery=recovery)
            wait_until(lambda: not doc.busy, timeout=15000)
        assert not doc.isError, doc.message
        assert gui not in threads
        raw = target.read_bytes()
        assert raw.count(b'"$volumeMask"') == 2
        assert doc.restore_from(target)
        wait_until(lambda: not doc.busy, timeout=15000)
        assert not doc.isError and doc.closedTabCount == 2
        for wanted in reversed(expected):
            assert doc.reopenLastClosed()
            wait_until(lambda: not doc.busy, timeout=15000)
            assert not doc.isError, doc.message
            np.testing.assert_array_equal(ws.activeViewport.visible_mask, wanted)
    finally:
        app.shutdown()


def test_combining_closed_tabs_stops_before_exceeding_total_mask_budget(
        qt_app, tmp_path, tiny_packing, monkeypatch):
    from test_volume_edit import wait_edit

    app, series = populated_app(tmp_path)
    try:
        ws, doc = app.workspaceController, app.workspaceDocumentController
        doc._autosave.stop()
        ws.createTab(series.series_instance_uid, "3D", "3d")
        view = ws.activeViewport
        wait_until(lambda: view.loadState == "ready")
        shape = view.volume.modality_pixels.shape
        crop = np.ones(shape, dtype=bool)
        view._start_edit("crop", lambda: crop)
        wait_edit(qt_app, view)
        # Each snapshot fits individually. The combined budget allows two.
        budget = 2 * ((crop.size + 7) // 8)
        monkeypatch.setattr(codec, "MAX_MASK_VOXELS", budget)
        assert ws.closeTab(ws.activeTabId)
        packed, = ws._closed_tab_snapshots.values()
        assert b'"$volumeMask"' in packed
        ws._closed_tab_snapshots.update((str(i), packed) for i in range(5))
        calls, decode = [], codec.decode_bits

        def trace(value, length):
            calls.append(length)
            return decode(value, length)

        target = tmp_path / "existing.voxworkspace"
        target.write_bytes(b"original")
        with monkeypatch.context() as m:
            m.setattr(codec, "decode_bits", trace)
            doc.save_to(target)
            wait_until(lambda: not doc.busy, timeout=15000)
        assert doc.isError and target.read_bytes() == b"original"
        assert sum(calls) <= budget
        assert doc.closedTabCount == 6
    finally:
        app.shutdown()


def test_edits_while_saving_closed_volumes_stay_dirty_and_out_of_the_first_file(
        qt_app, tmp_path, tiny_packing, monkeypatch):
    from threading import Event, get_ident
    from test_measurement_controller import _position, _drag
    from test_workspace_persistence import draw_length
    from test_volume_edit import wait_edit
    from voxplane.model import MeasurementKind
    from voxplane.core.workspace_document import read_document
    from voxplane.ui.workspace_snapshot import view_key

    app, series = populated_app(tmp_path)
    started, resume = Event(), Event()
    try:
        ws, doc = app.workspaceController, app.workspaceDocumentController
        doc._autosave.stop()
        ws.createTab(series.series_instance_uid, "3D", "3d")
        view = ws.activeViewport
        wait_until(lambda: view.loadState == "ready")
        crop = np.ones_like(view.volume.modality_pixels, dtype=bool)
        view._start_edit("crop", lambda: crop)
        wait_edit(qt_app, view)
        assert ws.closeTab(ws.activeTabId)
        reader = ws.activeViewport
        first = draw_length(reader)
        history = ws.activeTab.historyController
        assert history.capture()
        gui, decode = get_ident(), codec.decode_bits

        def stall(*args):
            assert get_ident() != gui
            started.set()
            assert resume.wait(15)
            return decode(*args)

        path = tmp_path / "pending.voxworkspace"
        with monkeypatch.context() as m:
            m.setattr(codec, "decode_bits", stall)
            assert doc.save_to(path)
            wait_until(started.is_set)
            assert doc.busy
            # Draw away from the first line so this is a new measurement.
            tool = reader._measure_controller
            tool.begin(_position(30, 32), reader._measurement_context(30, 32, kind=MeasurementKind.LENGTH))
            tool.update(_drag(_position(30, 32), _position(53, 32)))
            tool.end(_position(53, 32))
            assert len(tool._measurements) == 2
            assert history.capture() and doc.dirty
            resume.set()
            wait_until(lambda: not doc.busy, timeout=15000)
        assert not doc.isError and doc.dirty
        key = view_key(reader)
        saved, closed = read_document(path)["tabs"]
        assert set(saved["edits"]["views"][key]["measurements"]) == {first}
        assert "closedId" in closed
        assert doc.save_to(path)
        wait_until(lambda: not doc.busy, timeout=15000)
        assert not doc.isError and not doc.dirty
        saved, closed = read_document(path)["tabs"]
        assert len(saved["edits"]["views"][key]["measurements"]) == 2
    finally:
        resume.set()
        app.shutdown()


@pytest.mark.parametrize("outcome", ["cancel", "decode_error", "rescan", "replaced", "missing", "ok"])
def test_reopen_volume_decodes_off_thread_and_checks_snapshot_before_restoring(
        qt_app, tmp_path, tiny_packing, monkeypatch, outcome):
    from dataclasses import replace
    from threading import Event, get_ident
    from test_volume_edit import wait_edit

    app, series = populated_app(tmp_path)
    started, resume = Event(), Event()
    try:
        ws, doc = app.workspaceController, app.workspaceDocumentController
        doc._autosave.stop()
        reader = ws.activeTab
        ws.createTab(series.series_instance_uid, "3D", "3d")
        view = ws.activeViewport
        wait_until(lambda: view.loadState == "ready")
        shape = view.volume.modality_pixels.shape
        crop = np.arange(np.prod(shape)).reshape(shape) % 3 != 0
        view._start_edit("crop", lambda: crop)
        wait_edit(qt_app, view)
        key = ws.activeTabId
        assert ws.closeTab(key)
        snapshot = ws._closed_tab_snapshots[key]
        gui, decode = get_ident(), codec.decode_bits

        def stall(*args):
            assert get_ident() != gui
            started.set()
            assert resume.wait(15)
            if outcome == "decode_error":
                raise ValueError("decode failed")
            return decode(*args)

        catalog = app._series_catalog._series_by_uid
        uid = series.series_instance_uid
        original = catalog[uid]
        finished = []
        doc.restored.connect(lambda: finished.append(doc.isError))
        with monkeypatch.context() as m:
            m.setattr(codec, "decode_bits", stall)
            if outcome == "missing":
                ws._unresolved_tabs[key] = {uid}
                attempted = []
                m.setattr(codec, "decode_bits", lambda *a: attempted.append(True))
                assert not doc.reopenLastClosed()
                assert not attempted and doc.isError and not doc.busy
                from voxplane.i18n import message
                assert doc.message == message("workspace.reopenMissingSource")
                assert doc.closedTabCount == 1 and ws.activeTab is reader
                return
            assert doc.reopenLastClosed()
            wait_until(started.is_set)
            assert doc.busy and doc.restoring and not doc.canReopenClosed
            if outcome == "cancel":
                doc.cancel()
            elif outcome == "rescan":
                catalog[uid] = replace(original)
            elif outcome == "replaced":
                ws._closed_tab_snapshots[key] = snapshot + b" "
            resume.set()
            wait_until(lambda: not doc.busy, timeout=15000)
        assert finished == [outcome != "ok"]
        if outcome != "ok":
            assert doc.isError and doc.closedTabCount == 1
            assert ws.activeTab is reader and len(ws.tabs) == 1
            assert ws._closed_tab_snapshots[key] == (snapshot + b" " if outcome == "replaced" else snapshot)
            catalog[uid] = original
            assert doc.reopenLastClosed()
            wait_until(lambda: not doc.busy, timeout=15000)
            assert finished[-1] is False
        assert not doc.isError and doc.closedTabCount == 0
        np.testing.assert_array_equal(ws.activeViewport.visible_mask, crop)
    finally:
        resume.set()
        app.shutdown()


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("packed", [False, True])
def test_restore_retired_bed_layer_keeps_manual_crop_and_forgets_hidden_voxels(
        qt_app, loaded_tab, monkeypatch, enabled, packed):
    from voxplane.core import volume_edit_storage
    from voxplane.ui.workspace_snapshot import apply_tab_snapshot, tab_snapshot, view_key

    if packed:
        monkeypatch.setattr(volume_edit_storage, "_PACK_THRESHOLD", 1)
    tab = loaded_tab
    view = tab.activeViewport
    assert view.bedRemovalAvailable
    crop = np.ones(view.volume.modality_pixels.shape, dtype=bool)
    crop[:, :2] = False
    old = np.ones_like(crop)
    old[:, -2:] = False
    view.crop_mask = crop
    view._bed_mask, view._bed_enabled = old, enabled
    view._update_mask()
    record = tab_snapshot(tab)
    layer = record["edits"]["views"][view_key(view)]
    layer.pop("bedModel", None)
    loaded = codec.loads(codec.dumps(record))
    notice = apply_tab_snapshot(tab, loaded)
    assert view._bed_mask is None and not view.bedRemovalEnabled
    np.testing.assert_array_equal(view.visible_mask, crop)
    assert bool(notice) == enabled
    # A new snapshot cannot revive a stale layer, even if it was turned off.
    saved = tab_snapshot(tab)["edits"]["views"][view_key(view)]
    assert saved["bed"] is None and saved["bedEnabled"] is False


def test_current_table_model_can_reopen_and_undo_without_recomputing(qt_app, loaded_tab, tiny_packing):
    from voxplane.ui.workspace_snapshot import apply_tab_snapshot, editable_state, apply_edits, tab_snapshot

    tab = loaded_tab
    view = tab.activeViewport
    crop = np.ones(view.volume.modality_pixels.shape, dtype=bool)
    crop[:, :2] = False
    bed = np.ones_like(crop)
    bed[:, -2:] = False
    view.crop_mask = crop
    view._bed_mask, view._bed_enabled = bed, True
    view._update_mask()
    history = editable_state(tab, history=True)
    saved = codec.loads(codec.dumps(tab_snapshot(tab)))
    view._bed_mask, view._bed_enabled = None, False
    assert not apply_tab_snapshot(tab, saved)
    assert view.bedRemovalEnabled
    np.testing.assert_array_equal(view.visible_mask, crop & bed)
    view.setBedRemovalEnabled(False)
    assert not view.bedRemovalEnabled
    apply_edits(tab, history)
    assert view.bedRemovalEnabled
    np.testing.assert_array_equal(view.visible_mask, crop & bed)


def test_old_saved_table_mask_reopens_with_a_notice_and_the_original_crop(qt_app, tmp_path):
    from voxplane.i18n import message

    app, series = populated_app(tmp_path)
    try:
        workspace = app.workspaceController
        workspace.createTab(series.series_instance_uid, "3D", "3d")
        view = workspace.activeViewport
        wait_until(lambda: view.loadState == "ready")
        assert view.bedRemovalAvailable
        crop = np.ones_like(view.volume.modality_pixels, dtype=bool)
        crop[:, :10] = False
        view.crop_mask = crop
        view._bed_mask = np.zeros_like(crop)
        view._bed_enabled = True
        view._update_mask()
        path = tmp_path / "legacy.voxworkspace"
        manager = app.workspaceDocumentController
        manager.save_to(path)
        wait_until(lambda: not manager.busy)
        assert not manager.isError, manager.message
        doc = json.loads(path.read_bytes())
        edits = doc["tabs"][-1]["edits"]["views"]
        layer, = [v for v in edits.values() if v.get("bedEnabled")]
        assert layer.pop("bedModel")
        path.write_text(json.dumps(doc), encoding="utf-8")
        before = path.read_bytes()
        manager.restore_from(path)
        wait_until(lambda: not manager.busy, timeout=20000)
        assert not manager.isError, manager.message
        assert message("workspace.retiredBedRemoval") in manager.message
        view = workspace.activeViewport
        assert not view.bedRemovalEnabled and view._bed_mask is None
        np.testing.assert_array_equal(view.visible_mask, crop)
        assert path.read_bytes() == before
    finally:
        app.shutdown()
