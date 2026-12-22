"""Time a real series-row activation while the synthetic HU study is arriving.

The benchmark records an unobstructed frame swap, then verifies the displayed
slice and its source again after all files arrive. A fast import may finish
before the first swap. Keep those trials and say how often this happened.
"""
from time import perf_counter


def measure(controller, window, guard, frame, source, count):
    from PySide6.QtCore import QObject, QPointF, Qt, QTimer, QUrl
    from PySide6.QtGui import QGuiApplication

    from benchmark_study_worker import check_plane, observe_preparation, visible, wait

    panel, workspace = controller.panelController, controller.workspaceController
    screen = QGuiApplication.screenAt(window.frameGeometry().center())
    content = window.contentItem()
    dialog = window.findChild(QObject, "importTaskDialog")
    button = dialog.findChild(QObject, "importTaskClose")
    bar = window.findChild(QObject, "sidebarImportProgress")
    assert screen and button and bar
    listed, finished, ticks, overlays = [], [], [], []
    reading = False

    def clear(item):
        if not item or not item.isVisible() or min(item.width(), item.height()) <= 0:
            return False
        center = item.mapToScene(QPointF(item.width()/2, item.height()/2)).toPoint()
        point = window.mapToGlobal(center)
        if not window.geometry().contains(point):
            return False
        if not dialog.property("visible"):
            return True
        popup = button.window()
        if not popup or not popup.isVisible():
            return True
        assert QGuiApplication.screenAt(popup.frameGeometry().center()) == screen
        return not popup.frameGeometry().contains(point)

    def canvas():
        return visible(content, "scalarDisplayShader") or visible(content, "scalarDisplayFallback")

    def tick():
        ticks.append(perf_counter())
        if reading and dialog.property("visible") and not clear(canvas()):
            overlays.append(ticks[-1])

    def row():
        if panel.importError:
            raise RuntimeError(panel.statusMessage)
        if not listed or len(panel.seriesItems) != 1:
            return None
        uid = panel.seriesItems[0]["seriesInstanceUid"]
        item = visible(content, "series-" + uid)
        if clear(item) and item.isEnabled() and panel.canOpenSeriesView(uid, "2d"):
            return item
        return None

    def ready():
        guard.verify(workspace.activeTabType)
        state, view = workspace.activeLoadState, workspace.activeViewport
        if state and state.status == "error":
            raise RuntimeError(state.errorMessage)
        if view and view.loadState == "error":
            raise RuntimeError(view.errorMessage)
        return (workspace.activeTabType == "2d" and state and state.status == "ready"
                and view and view.loadState == "ready" and not view.render_pending and clear(canvas()))

    def record_listing():
        if not listed and panel.seriesItems:
            listed.append(perf_counter())

    def record_scan():
        if not panel.scanning:
            finished.append(perf_counter())

    def ms(seconds):
        return round(1000 * seconds, 3)

    panel.seriesItemsChanged.connect(record_listing)
    panel.scanningChanged.connect(record_scan)
    monitor = QTimer()
    monitor.setTimerType(Qt.PreciseTimer)
    monitor.timeout.connect(tick)
    try:
        with observe_preparation(panel._import_store) as prep:
            monitor.start(10)
            start = perf_counter()
            ticks.append(start)
            assert panel.importUrls([QUrl.fromLocalFile(str(source))])
            wait(lambda: row() is not None)
            frame()
            item = row()
            assert item is not None
            shown = perf_counter()
            uid = panel.seriesItems[0]["seriesInstanceUid"]
            series = controller._series_catalog.get_series(uid)
            first = series.instances[0]
            # make_case tags each slice's corner with its physical z index.
            z = round(first.image_position_patient[2] / .75)
            assert 0 <= z < count
            guard.expect("2d")
            opened = perf_counter()
            item.activate()
            wait(ready)
            view = workspace.activeViewport

            def check_source():
                assert workspace.activeViewport is view
                entry = controller._series_catalog.get_series(uid).instances[view.sliceIndex]
                assert entry.frame_identity == first.frame_identity and entry.path == first.path
                assert view._modality_pixel[256, 256] == 112 and view._modality_pixel[0, 0] == z

            def pixels():
                check_source()
                meta = view._frame_meta
                assert view.sliceIndex == meta.slice_index and meta.pixel_value_meta.unit == "HU"
                assert meta.instance_meta.sop_instance_uid == first.sop_instance_uid
                assert QGuiApplication.screenAt(window.frameGeometry().center()) == screen
                assert window.isExposed() and clear(canvas())
                return check_plane(window.grabWindow(), content)

            while True:
                before = view.sliceCount
                drawn = frame()
                if ready():
                    break
                # The rest of the series can arrive between readiness and the
                # swap. Only accept a verified extension on the same source.
                check_source()
                assert before < view.sliceCount <= count and view.render_pending
                wait(ready)
            reading = True
            partial, first_count = panel.scanning, view.sliceCount
            if partial:
                assert bar.isVisible() and not dialog.property("visible")
            tick()
            rgb = pixels()
            wait(lambda: not panel.scanning)
            assert not panel.importError and len(finished) == 1
            wait(ready)
            last = frame()
            assert rgb == pixels()
            assert panel.seriesItems[0]["dicomFileCount"] == count
            assert view.sliceCount == count and view.sliceIndex == z
            assert int(visible(content, "sliceControl").property("value")) == z + 1
            assert not overlays and not guard.blocked and guard.requested == ["2d"]
            (prepared, expanded), = prep
            assert start <= prepared <= expanded <= listed[0] <= shown <= opened <= drawn <= last
            assert finished[0] <= last and len(series.instances) <= first_count <= count
            times = [t for t in ticks if t < drawn] + [drawn]
            return dict(list_ms=ms(listed[0]-start), prepare_ms=ms(expanded-prepared),
                        row_ms=ms(shown-start), first_ms=ms(drawn-start), activate_ms=ms(drawn-opened),
                        scan_ms=ms(finished[0]-start), final_ms=ms(last-start),
                        gap_ms=ms(max(b-a for a, b in zip(times, times[1:]))), partial=partial,
                        first_slices=first_count, final_slice=z+1, same_source=True,
                        rgb=rgb, overlays=len(overlays), unit=view._frame_meta.pixel_value_meta.unit)
    finally:
        monitor.stop()
        panel.seriesItemsChanged.disconnect(record_listing)
        panel.scanningChanged.disconnect(record_scan)
