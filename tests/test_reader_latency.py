"""Priority, cancellation and identity of stack requests."""
from threading import Event

from test_dicom_tags import qt_app, wait_until
from test_pet_fusion import paired_series
from test_series_sidebar import sidebar_scene
from voxplane.core.volume_manager import VolumeManager
from voxplane.model import StackRenderRequest
from voxplane.service.render_serivce import RenderService


def test_speculative_read_does_not_delay_or_publish_a_frame(qt_app, paired_series, monkeypatch):
    catalog, ct, _ = paired_series
    service = RenderService(catalog, VolumeManager())
    start, release = Event(), Event()
    reads, completed = [], []
    service.rendered.connect(completed.append)

    def held(path):
        reads.append(path)
        start.set()
        release.wait(5)

    def request(key, index):
        service.submit(StackRenderRequest(request_id=key, viewport_id="test",
                                         series_uid=ct.series_instance_uid, slice_index=index,
                                         window=None, inverted=False))
        wait_until(lambda: completed and completed[-1].response_id == key)
        assert completed[-1].frame_meta.slice_index == index

    try:
        monkeypatch.setattr(service._read_ahead, "_warm", held)
        request("first", 0)
        assert not reads
        request("next", 1)
        wait_until(start.is_set)
        assert reads == [ct.instances[2].path]
        # Reversing must take precedence immediately, even if a remote file
        # blocks the speculative job. A burst must never build a second queue.
        request("reverse", 0)
        request("again", 1)
        service.cancel(["test"])
        release.set()
        service._read_ahead.waitForDone()
        assert reads == [ct.instances[2].path]
        assert len(completed) == 4
        request("restart", 2)
        request("back", 1)
        service._read_ahead.waitForDone()
        assert reads[-1] == ct.instances[0].path
    finally:
        release.set()
        service.shutdown()


def test_toolbar_does_not_rebuild_all_shortcut_bindings_per_button(sidebar_scene, monkeypatch):
    from test_tag_qml import find

    window, app, records, warnings = sidebar_scene
    settings = app.settingsController
    reads = []
    section = settings.section

    def counted(key):
        if key == "shortcuts":
            reads.append(key)
        return section(key)

    monkeypatch.setattr(settings, "section", counted)
    app.workspaceController.createTab(records[0].series_instance_uid, "CT", "2d")
    wait_until(lambda: app.workspaceController.activeLoadState.status == "ready")
    assert find(window, "primaryTool-window").isEnabled()
    # Opening a series should not serialize the entire preferences list for
    # each of the normal and compact toolbar delegates.
    assert len(reads) <= 1
    assert not warnings
