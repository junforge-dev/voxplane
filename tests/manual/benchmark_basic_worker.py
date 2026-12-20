"""Single native observation, launched by benchmark_basic_images.py on generated data only."""
from contextlib import nullcontext
from functools import partial
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from benchmark_basic_images import display_fps, seeks
from benchmark_study_worker import run, visible, wait


def check_image(window, view, kind, index):
    from PySide6.QtCore import QPointF
    assert view._frame_meta.slice_index == view.sliceIndex == index
    canvas = visible(window.contentItem(), "imageViewport-" + view.viewportId)
    layer = visible(canvas, "dicomPixelLayer")
    assert layer and layer.width() > 0 and layer.height() > 0
    image = window.grabWindow()
    seen = []
    for x, level in [(1/3, 20 + index % 200), (2/3, 40 + 120 * (index // 200))]:
        pt = layer.mapToScene(QPointF(view.imageColumns * x, view.imageRows / 2))
        point = (pt * image.devicePixelRatio()).toPoint()
        assert image.rect().contains(point)
        rgb = image.pixelColor(point).getRgb()[:3]
        expected = (level, 255 - level, 87) if kind == "es" else (level,) * 3
        if kind == "sc-rgb":
            high, low = divmod(index, 256)
            expected = (30 + high * 26, low, 255 - low)
            if x > .5:
                expected = expected[::-1]
        assert max(abs(a-b) for a, b in zip(rgb, expected)) <= 2, (kind, index, rgb, expected)
        seen.append(rgb)
    return seen


def observe(kind, count, reference, controller, window, guard, frame, swaps, dropped, *, snapshot=None):
    import_work = snapshot() if snapshot else None
    panel, ws = controller.panelController, controller.workspaceController
    records = controller._series_catalog.snapshot()
    uid = panel.activeSeriesUid
    observed = len(records[uid].instances)
    if kind == "petct":
        uids = {s.modality: k for k, s in records.items()}
        assert len(records) == 2 and all(len(s.instances) == count for s in records.values())
        ws.createFusionTab(uids["CT"], uids["PT"])
        assert ws.activeTab and ws.activeTab.isFusion
        wait(lambda: ws.activeTab.ready, 90)
        end = frame()
        views = ws.activeTab.viewports_by_id.values()
        assert all(v.imageSource and v.loadState == "ready" for v in views)
        roles = sorted(v.viewportRole for v in views)
        assert roles == ["ct", "fusion", "mip", "pet"], roles
        from PySide6.QtCore import QPointF
        shot = window.grabWindow()
        samples = {}
        for v in views:
            canvas = visible(window.contentItem(), "imageViewport-" + v.viewportId)
            assert canvas and not shot.isNull() and canvas.width() > 0
            if v.viewportRole == "mip":
                continue  # Different projection geometry.
            layer = visible(canvas, "dicomPixelLayer")
            pair = []
            for x in (1/3, 2/3):
                pt = layer.mapToScene(QPointF(layer.width() * x, layer.height() / 3))
                point = (pt * shot.devicePixelRatio()).toPoint()
                assert shot.rect().contains(point)
                pair.append(shot.pixelColor(point).getRgb()[:3])
            assert max(abs(a-b) for a, b in zip(*pair)) >= 64, (v.viewportRole, pair)
            samples[v.viewportRole] = pair
        return dict(outcome="shown", first_ms=round(1000 * (end - dropped), 3), views=roles,
                    first_rgb=samples)

    guard.expect("2d")
    panel.openSeriesView(uid, "2d")

    def ready():
        guard.verify(ws.activeTabType)
        view = ws.activeViewport
        return ws.activeTabType == "2d" and view and (view.loadState == "error" or (
            ws.activeLoadState.status == "ready" and view.loadState == "ready" and not view.render_pending))

    wait(ready, 90)
    end = frame()
    view = ws.activeViewport
    if view.loadState == "error" or observed != count:
        assert reference and kind in ("us", "xa", "sc-rgb") and not view.imageSource
        return dict(outcome="frame-layout-unsupported", registered=observed, first_ms=None)
    assert view.sliceCount == count
    first = view.sliceIndex
    data = dict(outcome="shown", first_ms=round(1000 * (end - dropped), 3), first_index=first,
                first_rgb=check_image(window, view, kind, first), seeks_ms=[])
    if snapshot:
        data.update(import_work=import_work, initial_work=snapshot(), seek_work=[])

    def jump(index, *, record=False):
        if snapshot:
            snapshot()
        started = perf_counter()
        view.setSliceIndex(index)
        wait(lambda: view.loadState == "error" or (view._frame_meta is not None and
             view._frame_meta.slice_index == index and not view.render_pending), 30)
        ready_at = perf_counter() if snapshot else None
        presented = frame()
        elapsed = 1000 * (presented - started)
        if snapshot and record:
            data["seek_work"].append(dict(
                calls=snapshot(), ready_ms=round(1000 * (ready_at - started), 3),
                swap_ms=round(1000 * (presented - ready_at), 3)))
        check_image(window, view, kind, index)
        return round(elapsed, 3)

    for index in seeks(count, first):
        data["seeks_ms"].append(jump(index, record=True))

    if kind == "sc-rgb":
        if view.sliceIndex != count - 1:
            jump(count - 1)
        data["last_rgb"] = check_image(window, view, kind, count - 1)
        if not reference:
            assert ws.activeTab.cine.info["frame"] == count
            assert ws.activeTab.cine.info["timeMs"] is None
            assert not view.showScaleBar and not panel.canOpenSeriesView(uid, "mpr")

    if kind in ("us", "xa"):
        # Measure the last 50 frame intervals. No synthetic mouse input or
        # screen readback during playback. A complete list of swaps is required.
        start = max(0, count - 52)
        if view.sliceIndex != start:
            jump(start)
        commits = []
        tab = ws.activeTab
        def published():
            commits.append((view.sliceIndex, perf_counter()))
        view.imageSourceChanged.connect(published)
        if snapshot:
            snapshot()
        tab.setPlaying(True)
        assert tab.playing
        wait(lambda: not tab.playing, 120)
        view.imageSourceChanged.disconnect(published)
        assert [idx for idx, _ in commits] == list(range(start + 1, count))
        data["display_fps"] = round(display_fps(commits, swaps), 3)
        data["intervals"] = len(commits) - 1
        if snapshot:
            data["cine_work"] = snapshot()
        data["last_rgb"] = check_image(window, view, kind, count - 1)
    return data


if __name__ == "__main__":
    import isotome_core
    import voxplane
    source, count, kind, *reference = sys.argv[1:]
    count = int(count)
    if reference:
        root = Path(reference[0])
        assert all(Path(m.__file__).resolve().is_relative_to(root) for m in (voxplane, isotome_core))
    with TemporaryDirectory(prefix="basic-window-") as profile:
        if kind in ("ct", "ct-zip"):
            data = run(Path(profile), Path(source), count, "2d", None)
            data.update(outcome="shown", route=kind, first_ms=data["steps"][0]["from_drop_ms"])
        else:
            trace = nullcontext()
            if kind in ("es", "sc-rgb", "us", "xa") and os.environ.get("VOXPLANE_BENCHMARK_PHASES") == "1":
                from benchmark_image_phases import profile_sources
                timeline = []
                trace = profile_sources(presentation=kind in ("us", "xa"), timeline=timeline)
            with trace as snapshot:
                data = run(Path(profile), Path(source), count, kind, None,
                           measure=partial(observe, kind, count, bool(reference), snapshot=snapshot))
                if snapshot and data["outcome"] == "shown":
                    assert data["import_work"]["scan"]["calls"] >= 1
                    assert len(data["seek_work"]) == len(data["seeks_ms"]) > 0
                    data["phase_events"] = timeline
        print(json.dumps(data), flush=True)
