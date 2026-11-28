"""Exercise real HTTP behavior through the installer's locked, verified cache."""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import threading
import time

import pytest

from voxplane.infrastructure import managed_ai as ai


@contextmanager
def origin(mode, payload):
    log = []
    active = peak = 0
    lock = threading.Lock()
    broken = False
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            nonlocal active, peak, broken
            bounds = self.headers.get('Range')
            start, end = (0, len(payload) - 1)
            if bounds:
                start, end = map(int, re.fullmatch(r'bytes=(\d+)-(\d+)', bounds).groups())
            with lock:
                active += 1
                peak = max(peak, active)
                log.append((start, end) if bounds else None)
                truncate = mode == 'disconnect' and start == 1 and not broken
                broken |= truncate
                if mode in ('twice', 'persistent'):
                    truncate = start in (1, 8193) or mode == 'persistent' and start == 16385
            try:
                ranged = bounds and mode != 'ignore'
                if mode == 'unavailable' and bounds or mode == 'reject' and bounds and start > 0:
                    self.send_error(416 if mode == 'reject' else 503)
                    return
                if not ranged:
                    start, end = 0, len(payload) - 1
                self.send_response(206 if ranged else 200)
                if ranged:
                    advertised = start + 1 if mode == 'malformed' and start > 0 else start
                    self.send_header('Content-Range', f'bytes {advertised}-{end}/{len(payload)}')
                length = end - start + 1
                self.send_header('Content-Length', str(length + 1 if ranged and mode == 'wrong-length' else length))
                self.end_headers()
                if truncate:
                    end = start + 8191
                for offset in range(start, end + 1, 4096):
                    time.sleep(.005)
                    self.wfile.write(payload[offset:min(offset + 4096, end + 1)])
                    if mode == 'stalled' and start > 0 and offset == start:
                        release.wait(6)
            except (ConnectionError, OSError):
                pass
            finally:
                with lock:
                    active -= 1

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/model', log, lambda: peak
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize('mode', ['ranges', 'wrapped', 'ignore', 'malformed', 'wrong-length', 'unavailable', 'reject', 'persistent', 'disconnect', 'twice', 'cancel', 'stalled', 'bad-digest'])
def test_pinned_model_streams(tmp_path, monkeypatch, mode):
    from voxplane.infrastructure import model_download
    payload = bytes(range(251)) * 6400
    digest = 'f' * 64 if mode == 'bad-digest' else hashlib.sha256(payload).hexdigest()
    events = []
    cancel = threading.Event()
    owner = threading.get_ident()

    def report(update):
        assert threading.get_ident() == owner
        assert update.total == len(payload)
        events.append(update.received)
        if mode in ('cancel', 'stalled') and update.received > 1:
            cancel.set()

    with origin(mode, payload) as (url, log, peak):
        timeouts = []
        urlopen = model_download.request.urlopen

        def observe(req, **options):
            timeouts.append((req.get_header('Range'), options['timeout']))
            response = urlopen(req, **options)
            if mode == 'wrapped':
                class Wrapped:
                    fp = None

                    def __getattr__(self, key):
                        return getattr(response, key)

                    def __enter__(self):
                        return self

                    def __exit__(self, *_):
                        response.close()
                return Wrapped()
            return response

        monkeypatch.setattr(model_download.request, 'urlopen', observe)
        monkeypatch.setattr(ai, 'PINNED_MODEL_SIZES', {(url, digest): len(payload)})
        monkeypatch.setattr(model_download, 'PART_SIZE', 128 * 1024)
        if mode in ('cancel', 'stalled', 'bad-digest'):
            started = time.monotonic()
            with pytest.raises(ValueError if mode == 'bad-digest' else InterruptedError):
                ai._download(url, digest, tmp_path, cancel, report)
            assert not (tmp_path / digest).exists()
            if mode == 'stalled':
                assert time.monotonic() - started < 3
        else:
            assert ai._download(url, digest, tmp_path, cancel, report).read_bytes() == payload
            assert events[-1] == len(payload)
        assert all(0 <= n <= len(payload) for n in events) and events == sorted(events)
        assert not list(tmp_path.rglob('partial'))
        if mode == 'ranges':
            assert timeouts[0] == ('bytes=0-0', 8)
            assert all(seconds == 20 for _, seconds in timeouts[1:])
            assert 2 <= peak() <= 4 and None not in log
            spans = sorted(log)
            assert spans[0] == (0, 0) and spans[-1][1] == len(payload) - 1
            assert all(previous[1] + 1 == current[0] for previous, current in zip(spans, spans[1:]))
        if mode == 'ignore':
            assert len(log) == 1  # The probe's 200 body is the complete download.
        if mode in ('malformed', 'wrong-length', 'unavailable', 'reject', 'persistent'):
            assert log.count(None) == 1
        if mode == 'disconnect':
            assert None not in log and (8193, 128 * 1024) in log
        if mode == 'twice':
            assert None not in log and log[-1] == (16385, 128 * 1024)
            assert len(log) == len(set(log))
            assert all(log.count((n, min(n + 128 * 1024, len(payload)) - 1)) == 1
                       for n in range(1, len(payload), 128 * 1024))
        if mode in ('cancel', 'stalled'):
            assert None not in log
