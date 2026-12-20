"""One decoded frame of lookahead. A timer never changes the visible frame number."""
from collections import deque
from math import ceil
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QObject, Property, QThreadPool, QTimer, Qt, Signal, Slot
from shiboken6 import isValid
from isotome_core.errors import IsotomeValueError, error_code
from isotome_core.source_identity import file_revision

from voxplane.core.clip_index import EMPTY
from voxplane.model import RenderFailure


class _PublishedFrame(QObject):
    """Only a scene synchronized after this publication may present the frame."""

    def __init__(self, window):
        super().__init__()
        self.synchronized = False
        # The sync and swap notifications are queued in render order. A new
        # receiver per publication excludes already queued sync notifications,
        # even when playback is stopped and restarted on the same window.
        window.afterSynchronizing.connect(self._synchronized, Qt.QueuedConnection)

    @Slot()
    def _synchronized(self):
        self.synchronized = True


class CinePlayback(QObject):
    changed = Signal()
    _checked = Signal(str, object)

    def __init__(self, tab):
        super().__init__(tab)
        self.tab = tab
        self.clock = monotonic
        self.prefer_source = True
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.tick)
        self._checked.connect(self._source_checked, Qt.QueuedConnection)
        self._checking = False
        self.view = None
        self._pending = self.staged = self._window = None
        self._waiting_swap = False
        self._published_frame = None
        self._samples = deque(maxlen=31)
        self._last_clip = None
        self._failed = 0
        self._target_frame = 0
        self._started = self._deadline = 0.
        self._restart = False
        tab.activeViewportChanged.connect(self.changed)
        tab.playbackAvailabilityChanged.connect(self.changed)

    @property
    def active(self):
        return self.view is not None

    @staticmethod
    def _index(view):
        config = getattr(view, "viewport_config", None)
        return getattr(getattr(config, "series_meta", None), "clip_index", EMPTY) if hasattr(view, "cine_request") else EMPTY

    @property
    def clip(self):
        view = self.tab.activeViewport
        # A manual seek moves the slider before the new image reaches the screen.
        frame = getattr(view, "_frame_meta", None)
        return self._index(view).at(frame.slice_index if frame is not None else None)

    @Property(bool, notify=changed)
    def canNavigate(self):
        """A single-frame acquisition can still be followed by a playable clip."""
        return len(self._index(self.tab.activeViewport).clips) > 1

    @staticmethod
    def _source_index(view):
        frame = view._frame_meta
        return (frame.instance_meta.frame_index or 0) if frame else 0

    @staticmethod
    def _valid_timing(clip):
        return clip.timing if (clip.timing and clip.timing.times_ms and len(clip.positions) == clip.frame_count) else None

    def _interval(self, clip, frame):
        timing = self._valid_timing(clip)
        if timing and self.prefer_source:
            return timing.interval_after(frame)
        return 1000. / self.tab.fps

    @Property("QVariantMap", notify=changed)
    def info(self):
        view = self.tab.activeViewport
        clip = self.clip
        if not clip:
            return {}
        index = self._index(view)
        frame = self._source_index(view)
        timing = self._valid_timing(clip)
        elapsed = self._samples[-1] - self._samples[0] if len(self._samples) > 1 else 0
        fps = (len(self._samples) - 1) / elapsed if elapsed > 0 and clip is self._last_clip else 0.
        return dict(number=index.by_position[view._frame_meta.slice_index] + 1, count=len(index.clips),
                    frame=frame + 1, frameCount=clip.frame_count,
                    source=timing.source if timing else "", timed=bool(timing and self.prefer_source),
                    spatial=bool(clip.timing and clip.timing.reason == "spatial_frames"),
                    timeMs=timing.times_ms[frame] if timing and frame < len(timing.times_ms) else None,
                    intervalMs=self._interval(clip, frame) if frame + 1 < clip.frame_count else None,
                    recommended=clip.timing.recommended_fps if clip.timing else None,
                    failedFrame=self._failed if clip is self._last_clip else 0, measuredFps=fps)

    @Slot(bool)
    def useSource(self, use):
        if use != self.prefer_source:
            self.prefer_source = use
            self.tab.persistenceChanged.emit()
        if self.active and self._pending and not self._restart:
            self._deadline = self._started + self._interval(self.clip, self._source_index(self.view)) / 1000.
            if self.staged:
                self._arm()
        self.changed.emit()

    @Slot(int)
    def selectClip(self, number):
        view = self.tab.activeViewport
        clips = self._index(view).clips
        if 1 <= number <= len(clips):
            self.tab.pausePlayback()
            view.setSliceIndex(clips[number - 1].first)

    def start(self):
        self.view = self.tab.activeViewport
        self._last_clip = self.clip
        self._failed = 0
        self._samples.clear()
        self._started = self.clock()
        self._window = getattr(self.view, "cine_window", None)
        if self._window is not None and isValid(self._window):
            self._window.frameSwapped.connect(self._swapped, Qt.QueuedConnection)
        else:
            self._window = None
        self._restart = self.view.sliceIndex == self.clip.positions[-1]
        if not self._restart:
            self._samples.append(self._started)
        self._request()

    def stop(self):
        self.timer.stop()
        if self._window is not None and isValid(self._window):
            self._window.frameSwapped.disconnect(self._swapped)
        if self.view is not None and isValid(self.view):
            self.view.cancel_cine_request(self._pending)
        self.view = self._window = self._pending = self.staged = None
        self._checking = False
        self._waiting_swap = False
        self._published_frame = None
        self.changed.emit()

    def _request(self):
        clip = self.clip
        if clip is None or clip is not self._last_clip or self.view is not self.tab.activeViewport:
            self.tab.pausePlayback()
            return
        frame = self._source_index(self.view)
        if self._restart:
            target, interval = clip.first, 0.
        elif frame + 1 < len(clip.positions):
            target, interval = clip.positions[frame + 1], self._interval(clip, frame)
        else:
            self.tab.pausePlayback()
            return
        if interval is None:
            self.tab.pausePlayback()
            return
        self._deadline = self._started + interval / 1000.
        self._target_frame = 1 if self._restart else frame + 2
        request = self.view.cine_request(target)
        self._pending = request.request_id
        self.view.renderRequested.emit(request)

    def handle_failure(self, failure):
        if not self._pending or failure.request_id != self._pending:
            return False
        # A changed or unavailable source invalidates the cached display too.
        if (isinstance(failure.error, OSError) or
                error_code(failure.error) in ("results.changedSource", "viewer.sourceUnavailable")):
            return False
        self._failed = self._target_frame
        self.tab.pausePlayback()
        return True

    def stage(self, result, publish, reject):
        """Intercept only this tab's lookahead, before the image provider is updated."""
        if not self._pending or self._pending != result.response_id:
            return False
        self.staged = result, publish, reject
        self._arm()
        return True

    def _arm(self):
        remaining = self._deadline - self.clock()
        self.timer.start(0 if remaining <= 0 else ceil(min(remaining, 3600.) * 1000))

    @Slot()
    def tick(self):
        if not self.active or not self.staged or self._checking:
            return
        if self._deadline - self.clock() > 1e-7:
            self._arm()
            return
        self.timer.stop()
        result, _, _ = self.staged
        revision, request_id = result.source_revision, result.response_id
        if revision is None:
            self._source_checked(request_id, None)
            return
        # File replacement during the frame interval must invalidate the queued
        # pixels. A network share can require a full digest, so never do I/O on Qt.
        self._checking = True

        def check():
            error = None
            try:
                if file_revision(Path(revision[0])) != revision:
                    error = IsotomeValueError("results.changedSource")
            except OSError as exc:
                error = exc
            if isValid(self):
                self._checked.emit(request_id, error)

        QThreadPool.globalInstance().start(check)

    @Slot(str, object)
    def _source_checked(self, request_id, error):
        if request_id != self._pending or not self.active or not self.staged:
            return
        self._checking = False
        result, publish, reject = self.staged
        if error is not None:
            reject(RenderFailure(request_id=request_id, viewport_id=result.viewport_id, error=error))
            self.tab.pausePlayback()
            return
        if self._deadline - self.clock() > 1e-7:
            self._arm()
            return
        self.staged = self._pending = None
        if self.tab.activeViewport is not self.view or not self.view.accepts_result(result):
            self.tab.pausePlayback()
            return
        publish(result)
        if not self.active:
            return
        self._waiting_swap = True
        if self._window is None:
            # A headless controller has no surface. A committed image is its last stage.
            self._swapped()
        elif not isValid(self._window) or not self._window.isVisible():
            self.tab.pausePlayback()
        else:
            self._published_frame = _PublishedFrame(self._window)
            self._window.update()

    @Slot()
    def _swapped(self):
        if not self.active or not self._waiting_swap:
            return
        if self._published_frame is not None and not self._published_frame.synchronized:
            return
        self._waiting_swap = False
        self._published_frame = None
        now = self.clock()
        self._samples.append(now)
        # A normal swap can take a full display refresh. Keep the source
        # timeline through that latency instead of adding it to every frame.
        # After a stall, restart the clock here to avoid a burst of catch-up
        # frames. The next decode still waits for this swap.
        period = self._deadline - self._started
        self._started = now if now - self._deadline >= 2 * period else self._deadline
        self._restart = False
        self.changed.emit()
        self._request()
