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
            try:
                ranged = bounds and mode != 'ignore'
                if mode == 'unavailable' and bounds:
                    self.send_error(503)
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
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize('mode', ['ranges', 'ignore', 'malformed', 'wrong-length', 'unavailable', 'disconnect', 'cancel', 'bad-digest'])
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
        if mode == 'cancel' and update.received > 1:
            cancel.set()

    with origin(mode, payload) as (url, log, peak):
        monkeypatch.setattr(ai, 'PINNED_MODEL_SIZES', {(url, digest): len(payload)})
        monkeypatch.setattr(model_download, 'PART_SIZE', 128 * 1024)
        if mode in ('cancel', 'bad-digest'):
            with pytest.raises(InterruptedError if mode == 'cancel' else ValueError):
                ai._download(url, digest, tmp_path, cancel, report)
            assert not (tmp_path / digest).exists()
        else:
            assert ai._download(url, digest, tmp_path, cancel, report).read_bytes() == payload
            assert events[-1] == len(payload)
        assert all(0 <= n <= len(payload) for n in events) and events == sorted(events)
        assert not list(tmp_path.rglob('partial'))
        if mode == 'ranges':
            assert 2 <= peak() <= 4 and None not in log
            spans = sorted(log)
            assert spans[0] == (0, 0) and spans[-1][1] == len(payload) - 1
            assert all(previous[1] + 1 == current[0] for previous, current in zip(spans, spans[1:]))
        if mode == 'ignore':
            assert len(log) == 1  # The probe's 200 body is the complete download.
        if mode in ('malformed', 'wrong-length', 'unavailable'):
            assert log.count(None) == 1
        if mode == 'disconnect':
            assert None not in log and (8193, 128 * 1024) in log
        if mode == 'cancel':
            assert None not in log
