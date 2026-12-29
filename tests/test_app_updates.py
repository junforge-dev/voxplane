"""Update safety and state transitions; no real release is installed by these tests."""
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal, QUrl
from PySide6.QtNetwork import QNetworkReply

from voxplane.core.app_updates import (
    Installation, REPOSITORY, RELEASE_API, parse_release, parse_checksum, version_tuple, trusted_download_url,
)
from voxplane.ui.controller.settings_controller import SettingsController
from voxplane.ui.controller.update_controller import UpdateController
from test_dicom_tags import qt_app


PAYLOAD = b'a verified application package'
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


def release_payload(version='1.7.0', kind='macos'):
    suffix = {'macos': 'macos-arm64.dmg', 'windows_installer': 'windows-x64-setup.exe',
              'windows_portable': 'windows-x64-portable.exe'}[kind]
    name = f'VoxPlane-{version}-{suffix}'
    base = f'https://github.com/{REPOSITORY}/releases/download/v{version}/'
    return dict(tag_name='v' + version, draft=False, prerelease=False, body='New features\n\n- Improved viewing.', assets=[
        dict(name=name, state='uploaded', size=len(PAYLOAD), browser_download_url=base + name, digest='sha256:' + DIGEST),
        dict(name=name + '.sha256', state='uploaded', size=100, browser_download_url=base + name + '.sha256'),
    ])


class Reply(QObject):
    readyRead = Signal()
    finished = Signal()
    redirected = Signal(QUrl)

    def __init__(self, parent):
        super().__init__(parent)
        self.buffer = b''
        self.code = 200
        self.failure = QNetworkReply.NoError
        self.allowed = False
        self.aborted = False

    def setReadBufferSize(self, size): pass
    def _allow_redirect(self): self.allowed = True
    @property
    def redirectAllowed(self): return SimpleNamespace(emit=self._allow_redirect)
    def bytesAvailable(self): return len(self.buffer)
    def read(self, size):
        result, self.buffer = self.buffer[:size], self.buffer[size:]
        return result
    def attribute(self, key): return self.code
    def error(self): return self.failure
    def abort(self):
        self.aborted = True
        self.failure = QNetworkReply.OperationCanceledError
        self.finished.emit()
    def deliver(self, data, *, complete=True):
        self.buffer += data
        self.readyRead.emit()
        if complete and not self.aborted:
            self.finished.emit()


class Network(QObject):
    def __init__(self):
        super().__init__()
        self.requests = []
        self.replies = []
    def get(self, request):
        self.requests.append(request.url().toString())
        reply = Reply(self)
        self.replies.append(reply)
        return reply
    @property
    def last(self): return self.replies[-1]


def use_stub_mover(tmp_path, monkeypatch):
    # The controller tests stop at handoff and do not run the signed Mac helper.
    binary = tmp_path / "VoxPlane.app/Contents/MacOS/VoxPlane"
    binary.parent.mkdir(parents=True)
    binary.touch()
    mover = tmp_path / "move-bundle"
    mover.write_bytes(b"test-only mover")
    monkeypatch.setattr("voxplane.infrastructure.update_installer.MAC_MOVER", mover)


@pytest.fixture
def updater(qt_app, tmp_path, monkeypatch):
    use_stub_mover(tmp_path, monkeypatch)
    target = tmp_path / 'VoxPlane.app'
    settings = SettingsController(path=tmp_path / 'settings.json')
    network = Network()
    controller = UpdateController(settings, installation=Installation('macos', target), network=network,
                                  cache=tmp_path / 'updates', version='1.6.0')
    yield controller, settings, network
    controller.shutdown()
    from shiboken6 import delete
    delete(controller)
    delete(network)


def available(updater, manual=False):
    controller, _, network = updater
    controller._check(manual)
    network.last.deliver(json.dumps(release_payload()).encode())
    assert controller.state == 'available'


def download(updater):
    controller, _, network = updater
    available(updater)
    controller.install()
    network.last.deliver(f'{DIGEST}  {controller._release.name}\n'.encode())
    assert controller.state == 'downloading'


def test_numeric_versions_and_pre_releases():
    assert version_tuple('v1.10.0') > version_tuple('1.9.9')
    for value in ['1.7.0-beta', '../1.7.0', '1.7', '01.7.0', None]:
        with pytest.raises(ValueError): version_tuple(value)
    data = release_payload()
    assert parse_release(data, '1.7.0', 'macos') is None
    assert parse_release(data, '1.8.0', 'macos') is None
    for key in ['draft', 'prerelease']:
        assert parse_release(dict(data, **{key: True}), '1.6.0', 'macos') is None


def test_redirect_uses_native_qt_signal(updater):
    """QNetworkReply.redirectAllowed is a signal, not a callable method."""
    controller, _, _ = updater

    class NativeReply(QNetworkReply):
        def abort(self): pass

    reply = NativeReply(controller)
    allowed = []
    reply.redirectAllowed.connect(lambda: allowed.append(True))
    controller._phase = 'checksum'
    controller._redirects = 0
    controller._reply = reply
    try:
        controller._redirect(QUrl('https://release-assets.githubusercontent.com/asset'))
        assert allowed == [True]
    finally:
        controller._reply = None


def test_real_qt_reply_resumes_download_after_verified_redirect(updater, monkeypatch):
    """Exercise Qt's redirect handshake, rather than a fake reply callback."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
    from test_dicom_tags import wait_until

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            if self.path == '/redirect':
                self.send_response(302)
                self.send_header('Location', '/checksum')
                self.send_header('Content-Length', '0')
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header('Content-Length', str(len(DIGEST)))
                self.end_headers()
                self.wfile.write(DIGEST.encode())

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    controller, _, _ = updater
    base = f'http://127.0.0.1:{server.server_port}'
    monkeypatch.setattr('voxplane.ui.controller.update_controller.trusted_download_url',
                        lambda url, redirect=False: redirect and url == base + '/checksum')
    manager = QNetworkAccessManager(controller)
    request = QNetworkRequest(QUrl(base + '/redirect'))
    request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.UserVerifiedRedirectPolicy)
    request.setTransferTimeout(3000)
    reply = manager.get(request)
    controller._phase, controller._redirects, controller._reply = 'checksum', 0, reply
    reply.redirected.connect(controller._redirect)
    finished = []
    reply.finished.connect(lambda: finished.append(True))
    try:
        wait_until(lambda: finished, timeout=5000)
        assert reply.error() == QNetworkReply.NoError
        assert controller._redirects == 1
        assert bytes(reply.readAll()) == DIGEST.encode()
    finally:
        controller._reply = None
        reply.abort()
        reply.deleteLater()
        manager.deleteLater()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize('kind', ['macos', 'windows_installer', 'windows_portable'])
def test_release_platform_and_checksum(kind):
    release = parse_release(release_payload(kind=kind), '1.6.0', kind)
    assert release.digest == DIGEST
    assert parse_checksum(f'{DIGEST} *{release.name}\r\n'.encode(), release.name) == DIGEST
    assert parse_checksum(DIGEST.encode(), release.name) == DIGEST
    for content in [b'bad', f'{DIGEST} another.exe'.encode(), f'{DIGEST}\n{DIGEST}'.encode()]:
        with pytest.raises(ValueError): parse_checksum(content, release.name)


def test_reject_incomplete_malicious_or_unbounded_release():
    for mutate in [lambda d: d['assets'].pop(),
                   lambda d: d['assets'][0].update(state='new'),
                   lambda d: d['assets'][0].update(size=3 * 1024**3),
                   lambda d: d['assets'][0].update(size=True),
                   lambda d: d['assets'][0].update(digest='sha256:no'),
                   lambda d: d['assets'][0].update(browser_download_url='https://evil.example/app.exe'),
                   lambda d: d['assets'][0].update(browser_download_url=d['assets'][0]['browser_download_url'].replace('/v1.7.0/', '/v1.8.0/'))]:
        data = release_payload()
        mutate(data)
        with pytest.raises(ValueError): parse_release(data, '1.6.0', 'macos')
    for url in ['http://github.com/a', 'https://github.com.evil.example/a', 'https://user@github.com/a', 'file:///tmp/a']:
        assert not trusted_download_url(url, redirect=True)


def test_startup_setting_and_dismissal_survive_restart(updater):
    controller, settings, network = updater
    prompts = []
    controller.showDialog.connect(lambda: prompts.append(True))
    settings.setValue('updates', 'enabled', False)
    controller._startup_check()
    assert network.requests == []
    settings.setValue('updates', 'enabled', True)
    controller._startup_check()
    assert network.requests == [RELEASE_API]
    network.last.deliver(json.dumps(release_payload()).encode())
    assert len(prompts) == 1
    controller.dismiss()
    assert controller.hasUpdate
    reloaded = SettingsController(path=settings._path)
    assert reloaded.section('updates') == {'enabled': True, 'dismissedVersion': '1.7.0'}
    controller._settings = reloaded
    controller._startup_check()
    network.last.deliver(json.dumps(release_payload()).encode())
    assert len(prompts) == 1
    controller._startup_check()
    network.last.deliver(json.dumps(release_payload('1.8.0')).encode())
    assert len(prompts) == 2


def test_check_failure_is_silent_only_for_automatic_checks(updater):
    controller, _, network = updater
    prompts = []
    controller.showDialog.connect(lambda: prompts.append(True))
    controller._startup_check()
    network.last.code = 403
    network.last.deliver(b'rate limit')
    assert controller.state == 'idle' and not prompts
    controller.check()
    network.last.code = 403
    network.last.deliver(b'rate limit')
    assert controller.state == 'error' and not prompts
    from voxplane.i18n import message
    assert controller.message == str(message('updates.networkError'))
    assert not controller.busy
    controller.check()
    network.last.deliver(json.dumps(release_payload('1.6.0')).encode())
    assert controller.state == 'current' and not prompts
    controller.check()
    network.last.deliver(json.dumps(release_payload()).encode())
    assert controller.state == 'available' and len(prompts) == 1


def test_disabling_while_check_in_flight_suppresses_prompt(updater):
    controller, settings, network = updater
    prompts = []
    controller.showDialog.connect(lambda: prompts.append(True))
    controller._startup_check()
    settings.setValue('updates', 'enabled', False)
    network.last.deliver(json.dumps(release_payload()).encode())
    assert controller.hasUpdate and not prompts


def test_streamed_download_handoff_only_after_exit(updater, monkeypatch):
    controller, _, network = updater
    exits, launches = [], []
    controller.exitRequested.connect(lambda: exits.append(True))
    monkeypatch.setattr('voxplane.ui.controller.update_controller.launch_installer', lambda *args: launches.append(args))
    download(updater)
    reply = network.last
    reply.deliver(PAYLOAD[:10], complete=False)
    assert 0 < controller.progress < 1 and not exits
    reply.deliver(PAYLOAD[10:])
    assert controller.state == 'ready' and len(exits) == 1 and not launches
    assert (controller._stage / controller._release.name).read_bytes() == PAYLOAD
    assert json.loads((controller._cache / 'pending.json').read_text())['version'] == '1.7.0'
    controller.shutdown()
    controller.install_after_exit()
    assert len(launches) == 1


def test_missing_bundled_mover_does_not_exit_or_install(updater, tmp_path, monkeypatch):
    controller, _, network = updater
    exits = []
    controller.exitRequested.connect(lambda: exits.append(True))
    monkeypatch.setattr("voxplane.infrastructure.update_installer.MAC_MOVER", tmp_path / "missing")
    download(updater)
    network.last.deliver(PAYLOAD)
    assert controller.state == "error" and not exits and controller._command is None
    assert not (controller._cache / "pending.json").exists()


@pytest.mark.parametrize('payload', [b'bad', PAYLOAD + b'excess', PAYLOAD[:-1] + b'X'])
def test_invalid_package_never_exits_or_installs(updater, payload):
    controller, _, network = updater
    exits = []
    controller.exitRequested.connect(lambda: exits.append(True))
    download(updater)
    network.last.deliver(payload)
    assert controller.state == 'error' and not exits and controller._command is None
    assert not (controller._stage / controller._release.name).exists()


def test_mismatched_manifest_checksum_blocks_download(updater):
    controller, _, network = updater
    available(updater)
    controller.install()
    network.last.deliver(('f' * 64).encode())
    assert controller.state == 'error'
    assert len(network.requests) == 2


@pytest.mark.parametrize('at_ready', [False, True])
def test_cancel_cleans_package_and_keeps_badge(updater, at_ready):
    controller, settings, network = updater
    download(updater)
    network.last.deliver(PAYLOAD if at_ready else PAYLOAD[:4], complete=at_ready)
    controller.dismiss()
    assert controller.hasUpdate and controller.state == 'available'
    assert settings.section('updates')['dismissedVersion'] == '1.7.0'
    assert controller._command is None
    assert not (controller._stage / controller._release.name).exists()
    # Late callbacks from cancelled replies cannot complete another request.
    old = network.last
    controller.check()
    old.finished.emit()
    assert controller.state == 'checking'


@pytest.mark.parametrize("action", ["dismiss", "shutdown"])
def test_old_failure_directory_never_owns_a_new_download(updater, action):
    controller, settings, _ = updater
    settings.setValue("updates", "enabled", False)
    available(updater)
    old = controller._cache / "update-failed"
    old.mkdir()
    (old / "result").write_text("failed")
    (old / "install.log").write_text("diagnostic")
    (controller._cache / "pending.json").write_text(json.dumps(
        {"directory": old.name, "version": controller.latestVersion}
    ))
    foreign = old / controller._release.name
    foreign.write_bytes(PAYLOAD)
    controller._startup_check()
    assert controller.hasLog
    getattr(controller, action)()
    assert foreign.read_bytes() == PAYLOAD
    assert controller.hasLog


def test_startup_failure_notice_cannot_redirect_a_live_download(updater):
    controller, settings, network = updater
    settings.setValue("updates", "enabled", False)
    download(updater)
    current = controller._stage
    old = controller._cache / "update-failed"
    old.mkdir()
    (old / "result").write_text("failed")
    (old / "install.log").write_text("diagnostic")
    (controller._cache / "pending.json").write_text(json.dumps(
        {"directory": old.name, "version": "1.6.1"}
    ))
    controller._startup_check()
    assert controller._stage == current
    network.last.deliver(PAYLOAD)
    assert controller.state == "ready"
    assert json.loads((controller._cache / "pending.json").read_text())["directory"] == current.name
    assert not (old / "install.sh").exists()
    controller.dismiss()


@pytest.mark.parametrize("replacement", [b"USER", b"USER-DATA"])
def test_cancel_does_not_flush_partial_contents_over_a_new_writer(updater, replacement):
    controller, _, network = updater
    download(updater)
    network.last.deliver(PAYLOAD[:4], complete=False)
    package = controller._stage / controller._release.name
    package.write_bytes(replacement)
    assert package.read_bytes() == replacement
    controller.dismiss()
    controller.shutdown()
    assert package.is_file() and package.read_bytes() == replacement


def test_failed_helper_records_failure_and_never_reopens_install_path(updater, monkeypatch):
    from voxplane import app as entry
    from voxplane.infrastructure import update_installer

    controller, _, network = updater
    download(updater)
    network.last.deliver(PAYLOAD)
    stage = controller._stage
    assert controller.state == "ready"

    attempts = []

    def cannot_launch(*args, **kwargs):
        attempts.append(args[0])
        raise OSError("test process creation failed")

    def noop(*args, **kwargs):
        pass

    # Exercise the actual event-loop exit path without creating or starting
    # a second GUI application. No native executable may be launched.
    root = SimpleNamespace(
        updateController=controller, shutdown=controller.shutdown,
        render_service=SimpleNamespace(prepare_decoder=noop))
    engine = SimpleNamespace(app_controller=root, load=noop, rootObjects=lambda: [object()])
    app = SimpleNamespace(aboutToQuit=SimpleNamespace(connect=noop), exec=lambda: 0)
    monkeypatch.setattr(entry, "QApplication", lambda argv: app)
    monkeypatch.setattr(entry, "bind_controller", lambda: engine)
    for method in ("configure_process_identity", "configure_application_identity", "configure_logging"):
        monkeypatch.setattr(entry, method, noop)
    monkeypatch.setattr("voxplane.infrastructure.brand_settings.configure_storage_identity", noop)
    monkeypatch.setattr("voxplane.settings.interface_scale.apply_interface_scale", noop)
    monkeypatch.setattr("voxplane.infrastructure.update_health.arm_startup_confirmation", noop)
    monkeypatch.setattr(controller, "start", noop)
    monkeypatch.setattr(update_installer.subprocess, "Popen", cannot_launch)
    monkeypatch.setattr(update_installer, "sys", SimpleNamespace(
        platform="darwin", executable=str(stage / "Test.app/Contents/MacOS/Test"),
    ))

    assert entry.main() == 0
    assert (stage / "result").read_text() == "failed"
    assert controller._lock is None
    assert attempts == [controller._command]
    assert "helper did not start" in (stage / "install.log").read_text()


def test_cannot_delete_file_that_prevented_exclusive_open(updater):
    controller, _, network = updater
    available(updater)
    controller.install()
    occupied = controller._stage / controller._release.name
    occupied.write_bytes(b"another download")
    network.last.deliver(DIGEST.encode())
    assert controller.state == "error" and controller._command is None
    controller.shutdown()
    assert occupied.read_bytes() == b"another download"


@pytest.mark.parametrize("changed", ["rewrite", "replace", "second_cancel"])
def test_cancel_leaves_other_files_at_former_download_path(updater, changed):
    controller, _, network = updater
    download(updater)
    network.last.deliver(PAYLOAD)
    assert controller.state == "ready"
    package = controller._stage / controller._release.name
    info = package.stat()
    content = PAYLOAD
    if changed == "replace":
        sibling = package.with_suffix(".another")
        sibling.write_bytes(content)
        sibling.replace(package)
    elif changed == "rewrite":
        content = PAYLOAD[:-1] + b"!"
        package.write_bytes(content)
    else:
        controller.dismiss()
        assert not package.exists()
        package.write_bytes(content)
    os.utime(package, ns=(info.st_atime_ns, info.st_mtime_ns))
    controller.dismiss()
    controller.shutdown()
    assert package.read_bytes() == content


@pytest.mark.parametrize("replace", [True, False])
def test_scheduled_cleanup_revalidates_the_package_after_dismissal(tmp_path, monkeypatch, replace):
    from voxplane.infrastructure import update_download

    jobs = []
    monkeypatch.setattr(update_download, "Thread", lambda *, target, name: SimpleNamespace(
        start=lambda: jobs.append(target)
    ))
    package = tmp_path / "large.bin"
    payload = b"x" * (1024 ** 2 + 1)
    with package.open("xb") as stream:
        download = update_download.UpdateDownload(stream)
        stream.write(payload)
        download.record(payload)
    download.discard()
    assert package.exists() and len(jobs) == 1
    if replace:
        replacement = tmp_path / "other.bin"
        replacement.write_bytes(payload)
        replacement.replace(package)
    jobs.pop()()
    assert package.exists() == replace


@pytest.mark.parametrize("size", [4096, 1024 ** 2 + 1])
@pytest.mark.parametrize("change", ["none", "replace", "rewrite", "link", "gone", "still_busy"])
def test_cleanup_rechecks_after_sharing_violation(tmp_path, monkeypatch, size, change):
    """A delayed cleanup must re-check both ownership and contents, without holding up Qt."""
    from voxplane.infrastructure import update_download

    package = tmp_path / "package.bin"
    payload = b"x" * size
    with package.open("xb") as output:
        download = update_download.UpdateDownload(output)
        output.write(payload)
        download.record(payload)
    jobs = []
    monkeypatch.setattr(update_download, "Thread", lambda *, target, name: SimpleNamespace(
        start=lambda: jobs.append(target)
    ))
    original = Path.lstat
    attempts = []

    def lstat(path):
        if path == package:
            attempts.append(1)
            if len(attempts) == 1 or change == "still_busy":
                error = PermissionError("temporarily in use")
                error.winerror = 32
                raise error
        return original(path)

    waits = []

    def wait(delay):
        waits.append(delay)
        assert len(waits) <= 8
        if len(waits) != 1:
            return
        if change == "replace":
            sibling = tmp_path / "other.bin"
            sibling.write_bytes(payload)
            sibling.replace(package)
        elif change == "rewrite":
            info = package.stat()
            package.write_bytes(b"y" * size)
            os.utime(package, ns=(info.st_atime_ns, info.st_mtime_ns))
        elif change == "link":
            (tmp_path / "both.bin").hardlink_to(package)
        elif change == "gone":
            package.unlink()

    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(update_download, "sleep", wait, raising=False)
    download.discard()
    assert not waits and len(jobs) == 1
    if size > 1024 ** 2:
        assert not attempts
    jobs.pop()()
    assert waits and len(attempts) >= 2 and sum(waits) <= 2
    if change in ("none", "gone"):
        assert not package.exists()
    else:
        assert package.read_bytes() == (b"y" * size if change == "rewrite" else payload)


@pytest.mark.parametrize("error_code", [5, 33])
def test_cleanup_handles_a_late_lock_but_not_access_denied(tmp_path, monkeypatch, error_code):
    from voxplane.infrastructure import update_download

    package = tmp_path / "package.bin"
    with package.open("xb") as output:
        download = update_download.UpdateDownload(output)
        output.write(PAYLOAD)
        download.record(PAYLOAD)

    jobs, attempts = [], []
    monkeypatch.setattr(update_download, "Thread", lambda *, target, name: SimpleNamespace(
        start=lambda: jobs.append(target)
    ))
    monkeypatch.setattr(update_download, "sleep", lambda delay: None)

    def busy(*args):
        attempts.append(1)
        error = PermissionError("cannot finish cleanup")
        error.winerror = error_code
        raise error

    if os.name == "nt":
        monkeypatch.setattr(update_download, "_delete_windows_download", busy)
    else:
        unlink = Path.unlink

        def check_package(path, *args, **kwargs):
            if path == package:
                return busy()
            return unlink(path, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", check_package)
    download.discard()
    assert len(attempts) == 1 and package.read_bytes() == PAYLOAD
    if error_code == 5:
        assert not jobs
        return
    assert len(jobs) == 1
    # The original check succeeded. A changed file must not be deleted by the retry.
    package.write_bytes(b"y" * len(PAYLOAD))
    jobs.pop()()
    assert len(attempts) == 1 and package.read_bytes() == b"y" * len(PAYLOAD)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing and handle-based deletion")
@pytest.mark.parametrize("replace", [True, False])
def test_windows_download_cleanup_waits_for_reader_and_rechecks(tmp_path, monkeypatch, replace):
    from voxplane.infrastructure import update_download

    package = tmp_path / "download.bin"
    with package.open("xb") as output:
        download = update_download.UpdateDownload(output)
        output.write(PAYLOAD)
        download.record(PAYLOAD)
    jobs = []
    monkeypatch.setattr(update_download, "Thread", lambda *, target, name: SimpleNamespace(
        start=lambda: jobs.append(target)
    ))
    waits = []
    with package.open("rb") as reader:
        def release(delay):
            waits.append(delay)
            if reader.closed:
                return
            assert reader.read() == PAYLOAD
            reader.close()
            if replace:
                other = tmp_path / "other.bin"
                other.write_bytes(PAYLOAD)
                other.replace(package)

        monkeypatch.setattr(update_download, "sleep", release, raising=False)
        download.discard()
        assert not reader.closed and not waits and len(jobs) == 1
        jobs.pop()()
        assert reader.closed and waits
    if replace:
        assert package.read_bytes() == PAYLOAD
    else:
        assert not package.exists()


def test_replaced_package_cannot_reach_the_installer(updater, monkeypatch):
    from voxplane.infrastructure import update_download

    controller, _, network = updater
    download(updater)
    package = controller._stage / controller._release.name
    complete = update_download.UpdateDownload.complete

    def swap_after_close(current, size, digest):
        other = package.with_name("other")
        other.write_bytes(PAYLOAD)
        other.replace(package)
        return complete(current, size, digest)

    monkeypatch.setattr(update_download.UpdateDownload, "complete", swap_after_close)
    network.last.deliver(PAYLOAD)
    assert controller.state == "error" and controller._command is None
    assert not (controller._cache / "pending.json").exists()
    assert package.read_bytes() == PAYLOAD


def test_redirect_and_timeout_are_bounded(updater):
    controller, _, network = updater
    download(updater)
    network.last.redirected.emit(QUrl('https://release-assets.githubusercontent.com/asset'))
    assert network.last.allowed
    network.last.redirected.emit(QUrl('http://evil.example/asset'))
    assert controller.state == 'error'
    controller.check()
    controller._timeout()
    assert controller.state == 'error'
    assert controller.hasUpdate and controller.cachedResultMessage


def test_development_runtime_cannot_replace_python(qt_app, tmp_path):
    controller = UpdateController(SettingsController(path=False), installation=Installation('', None, 'updates.development'),
                                  cache=tmp_path, network=Network(), version="1.6.0")
    controller.check()
    controller._network.last.deliver(json.dumps(release_payload()).encode())
    assert controller.hasUpdate and not controller.canInstall
    controller.install()
    assert len(controller._network.requests) == 1
    controller.shutdown()
    from shiboken6 import delete
    delete(controller._network)
    delete(controller)


def test_last_install_failure_is_silent_and_log_remains_available(updater):
    controller, settings, network = updater
    settings.setValue('updates', 'enabled', False)
    stage = controller._cache / 'update-failed'
    stage.mkdir(parents=True)
    (stage / 'result').write_text('failed')
    (stage / 'install.log').write_text('test failure')
    (controller._cache / 'pending.json').write_text(json.dumps({'directory': stage.name, 'version': '1.7.0'}))
    prompts = []
    controller.showDialog.connect(lambda: prompts.append(True))
    controller._startup_check()
    assert controller.state == 'idle' and not prompts and controller.hasLog
    assert settings.section('updates')['dismissedVersion'] == '1.7.0'
    assert not network.requests


def test_cached_badge_survives_disabled_and_offline_restart(updater):
    controller, settings, network = updater
    available(updater)
    controller.dismiss()
    settings.setValue('updates', 'enabled', False)
    restarted = UpdateController(SettingsController(path=settings._path), installation=controller._installation,
                                 cache=controller._cache, network=Network(), version='1.6.0')
    assert restarted.hasUpdate and restarted.latestVersion == '1.7.0'
    restarted._startup_check()
    assert not restarted._network.requests
    restarted.check()
    restarted._network.last.code = 503
    restarted._network.last.deliver(b'unavailable')
    assert restarted.hasUpdate and restarted.state == 'error'
    assert restarted._last_checked_at in restarted.cachedResultMessage
    restarted.shutdown()
    from shiboken6 import delete
    delete(restarted._network)
    delete(restarted)


def test_disk_full_and_file_write_failure_keep_running(updater, monkeypatch):
    controller, _, network = updater
    available(updater)
    import shutil
    real_usage = shutil.disk_usage
    monkeypatch.setattr(shutil, 'disk_usage', lambda p: type('Usage', (), {'free': 1})())
    controller.install()
    assert controller.state == 'error' and len(network.requests) == 1
    monkeypatch.setattr(shutil, 'disk_usage', real_usage)
    controller.install()
    network.last.deliver(f'{DIGEST}  {controller._release.name}'.encode())
    controller._file.close()
    class FullDisk:
        def write(self, chunk): raise OSError('Disk full')
        def close(self): raise OSError('Flush failed')
    controller._file = FullDisk()
    exits = []
    controller.exitRequested.connect(lambda: exits.append(True))
    network.last.deliver(PAYLOAD)
    assert controller.state == 'error' and not exits and controller._command is None


@pytest.fixture
def windows_runtime(monkeypatch):
    import voxplane.core.app_updates as module
    monkeypatch.setattr(module, 'sys', SimpleNamespace(frozen=True, platform='win32'))
    monkeypatch.setattr(module, 'platform', SimpleNamespace(machine=lambda: 'AMD64'))
    return module


def test_runtime_detection_never_confuses_installer_portable_or_source(tmp_path, windows_runtime):
    exe = tmp_path / 'VoxPlane.exe'
    exe.touch()
    windows_runtime.sys.executable = str(exe)
    assert windows_runtime.detect_installation().kind == 'windows_portable'
    (tmp_path / '_internal').mkdir()
    assert not windows_runtime.detect_installation().kind
    (tmp_path / 'unins000.exe').touch()
    assert windows_runtime.detect_installation().kind == 'windows_installer'
    windows_runtime.sys.frozen = False
    assert windows_runtime.detect_installation().reason == 'updates.development'


@pytest.mark.parametrize('name', [
    'VoxPlane-2.15.0-windows-x64-portable.exe',
    'VOXPLANE-2.14.0-WINDOWS-X64-PORTABLE.EXE',
    'VoxPlane-1.0.10-windows-x64-portable.exe',
])
def test_windows_release_portable_keeps_its_download_path_after_updating(tmp_path, windows_runtime, name):
    exe = tmp_path / name
    exe.touch()
    # A different download and the internal build name can coexist.
    (tmp_path / 'VoxPlane-2.16.0-windows-x64-portable.exe').touch()
    (tmp_path / 'VoxPlane.exe').touch()
    windows_runtime.sys.executable = str(exe)
    current = windows_runtime.detect_installation()
    assert current == Installation('windows_portable', exe.resolve())
    # The running version, not an older version embedded in the filename, determines eligibility.
    assert parse_release(release_payload('2.15.0', current.kind), '2.15.0', current.kind) is None
    candidate = parse_release(release_payload('2.16.0', current.kind), '2.15.0', current.kind)
    assert candidate.name == 'VoxPlane-2.16.0-windows-x64-portable.exe'


@pytest.mark.parametrize('name', [
    'VoxPlane-2.15.0-windows-x64-setup.exe', 'VoxPlane-2.15.0-windows-x86-portable.exe',
    'VoxPlane-v2.15.0-windows-x64-portable.exe', 'VoxPlane-2.015.0-windows-x64-portable.exe',
    'VoxPlane-2.15.0-windows-x64-portable (1).exe', 'VoxPlane-2.15.0-windows-x64-portable.exe.bak',
    'MyVoxPlane-2.15.0-windows-x64-portable.exe', 'Other.exe',
])
def test_windows_portable_only_accepts_release_names(tmp_path, windows_runtime, name):
    exe = tmp_path / name
    exe.touch()
    windows_runtime.sys.executable = str(exe)
    assert windows_runtime.detect_installation().reason == 'updates.unsupported'


def test_windows_mixed_installation_never_selects_another_copy(tmp_path, windows_runtime):
    portable = tmp_path / 'VoxPlane-2.15.0-windows-x64-portable.exe'
    main = tmp_path / 'VoxPlane.exe'
    portable.touch()
    main.touch()
    windows_runtime.sys.executable = str(portable)
    (tmp_path / '_internal').mkdir()
    assert windows_runtime.detect_installation().reason == 'updates.unsupported'
    (tmp_path / 'unins000.exe').touch()
    assert windows_runtime.detect_installation().reason == 'updates.unsupported'
    windows_runtime.sys.executable = str(main)
    assert windows_runtime.detect_installation() == Installation('windows_installer', tmp_path.resolve())
    # A single-file build can also be called VoxPlane.exe. Its extracted runtime
    # lives elsewhere: never replace its entire directory as an installation.
    windows_runtime.sys._MEIPASS = str(tmp_path / '_MEI0')
    assert windows_runtime.detect_installation().reason == 'updates.unsupported'
    windows_runtime.sys._MEIPASS = str(tmp_path / '_internal')
    assert windows_runtime.detect_installation() == Installation('windows_installer', tmp_path.resolve())
    # A stray uninstaller in a download folder is not an installation.
    (tmp_path / '_internal').rmdir()
    assert windows_runtime.detect_installation().reason == 'updates.unsupported'
    windows_runtime.sys.executable = str(portable)
    assert windows_runtime.detect_installation().reason == 'updates.unsupported'


def test_windows_portable_update_handoff_targets_only_the_running_copy(tmp_path, windows_runtime, updater):
    from voxplane.infrastructure.update_health import acknowledge_startup
    controller, _, network = updater
    exe = tmp_path / 'VoxPlane-1.5.0-windows-x64-portable.exe'
    sibling = tmp_path / 'VoxPlane-1.7.0-windows-x64-portable.exe'
    exe.write_bytes(b'old')
    sibling.write_bytes(b'other')
    windows_runtime.sys.executable = str(exe)
    controller._installation = windows_runtime.detect_installation()
    controller.check()
    network.last.deliver(json.dumps(release_payload(kind='windows_portable')).encode())
    assert controller.canInstall
    controller.install()
    network.last.deliver(f'{DIGEST}  {sibling.name}\n'.encode())
    network.last.deliver(PAYLOAD)
    assert controller.state == 'ready'
    manifest = controller._stage / 'health.json'
    assert not acknowledge_startup(manifest, executable=sibling, version='1.7.0')
    assert not acknowledge_startup(manifest, executable=exe, version='1.5.0')
    assert acknowledge_startup(manifest, executable=exe, version='1.7.0')
    assert exe.read_bytes() == b'old' and sibling.read_bytes() == b'other'


@pytest.mark.parametrize('failure', ['http', 'timeout', 'malformed'])
def test_manual_check_failure_preserves_cached_release_but_reports_error(updater, failure):
    controller, _, network = updater
    available(updater)
    controller.check()
    if failure == 'http':
        network.last.code = 403
        network.last.deliver(b'rate limit')
    elif failure == 'timeout':
        controller._timeout()
    else:
        network.last.deliver(b'not json')
    assert controller.state == 'error'
    assert controller.hasUpdate and controller.latestVersion == '1.7.0'
    assert controller.cachedResultMessage
    assert '1.7.0' in controller.cachedResultMessage
    assert not controller.busy
    controller.check()
    network.last.deliver(json.dumps(release_payload('1.6.0')).encode())
    assert controller.state == 'current' and not controller.hasUpdate
    assert not controller.cachedResultMessage

@pytest.mark.parametrize('phase', ['checking', 'checksum', 'downloading'])
def test_actual_request_timer_aborts_cleans_up_and_allows_retry(updater, phase):
    from test_dicom_tags import wait_until
    controller, settings, network = updater
    controller.check()
    if phase != 'checking':
        network.last.deliver(json.dumps(release_payload()).encode())
        controller.install()
    if phase == 'downloading':
        network.last.deliver(f'{DIGEST}  {controller._release.name}'.encode())
        network.last.deliver(PAYLOAD[:4], complete=False)
    reply = network.last
    assert controller._timer.isActive()
    # Shorten only the duration; keep production timer start/connection and real event delivery.
    controller._timer.setInterval(10)
    wait_until(lambda: controller.state == 'error')
    assert reply.aborted and not controller.busy
    assert controller._reply is None and controller._file is None
    assert not controller._timer.isActive()
    controller.check()
    assert controller.state == 'checking' and network.last is not reply
    network.last.deliver(json.dumps(release_payload('1.6.0')).encode())
    assert controller.state == 'current' and not controller.busy
