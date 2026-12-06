import hashlib
import io
import json
import sys
import threading
import zipfile

import pytest

from voxplane.infrastructure import managed_ai as ai


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    """Stub package resolution while exercising the install transaction and filesystem."""
    monkeypatch.setattr(ai, '_target', lambda tool: 'darwin-arm64')
    wheel = tmp_path / 'uv.whl'
    exe = 'uv.exe' if ai.os.name == 'nt' else 'uv'
    with zipfile.ZipFile(wheel, 'w') as archive:
        archive.writestr('uv-0.11.26.data/scripts/' + exe, b'fake installer')
    monkeypatch.setattr(ai, '_download', lambda *args: wheel)

    def run(command, env, work, cancel):
        if 'venv' in command:
            py = ai.ToolPaths(work).python
            py.parent.mkdir(parents=True)
            py.touch()
    monkeypatch.setattr(ai, '_run', run)
    monkeypatch.setattr(ai.shutil, 'disk_usage', lambda folder: type('Disk', (), {'free': 2**40})())
    return tmp_path / 'tools'


def test_cancel_rolls_back_then_retry_commits_one_environment(runtime):
    cancel = threading.Event()
    def stop(stage):
        assert ai.paths('radiomics', root=runtime) is None
        if stage == 'Checking installed runtime':
            cancel.set()

    with pytest.raises(InterruptedError):
        ai.install('radiomics', cancel, stop, root=runtime)
    assert not list((runtime / 'radiomics').glob('*/venv'))
    assert ai.status('radiomics', root=runtime) == 'available'
    stale = runtime / 'radiomics' / ('e' * 32)
    stale.mkdir()
    (stale / '.incomplete').touch()
    cancel.clear()
    result = ai.install('radiomics', cancel, lambda stage: None, root=runtime)
    assert not stale.exists()
    assert ai.paths('radiomics', root=runtime) == result
    assert ai.install('radiomics', cancel, pytest.fail, root=runtime) == result
    assert not (result.root / '.incomplete').exists()
    result.python.unlink()
    assert ai.status('radiomics', root=runtime) == 'available'


def test_missing_model_or_incomplete_manifest_invalidates_readiness(tmp_path, monkeypatch):
    monkeypatch.setattr(ai, '_target', lambda tool: 'windows-amd64')
    generation = 'c' * 32
    folder = tmp_path / 'nodules'
    result = ai.ToolPaths(folder / generation)
    result.scripts.mkdir(parents=True)
    result.python.touch()
    record = dict(version=1, target='windows-amd64', id=generation, files={})
    (folder / 'current.json').write_text(json.dumps(record))
    assert ai.paths('nodules', root=tmp_path) is None
    for filename in ai.BUNDLE_FILES:
        file = result.models / filename
        file.parent.mkdir(parents=True)
        file.write_bytes(b'x')
        record['files'][filename] = 1
    (folder / 'current.json').write_text(json.dumps(record))
    assert ai.paths('nodules', root=tmp_path) == result
    (result.models / 'models/model.pt').unlink()
    assert ai.paths('nodules', root=tmp_path) is None


def test_hash_failure_does_not_publish_download(tmp_path, monkeypatch):
    digest = hashlib.sha256(b'correct').hexdigest()
    cache = tmp_path / 'downloads'
    monkeypatch.setattr(ai.request, 'urlopen', lambda *a, **kw: io.BytesIO(b'corrupt'))
    with pytest.raises(ValueError) as failure:
        ai._download('https://example.test/archive', digest, cache, threading.Event())
    from voxplane.i18n import error_message
    assert error_message(failure.value).key == 'ai.checksumFailed'
    assert error_message(failure.value).values == {'name': 'archive'}
    assert not (cache / digest).exists()
    assert not list(cache.rglob('partial'))
    monkeypatch.setattr(ai.request, 'urlopen', lambda *a, **kw: io.BytesIO(b'correct'))
    entry = ai._download('https://example.test/archive', digest, cache, threading.Event())
    assert entry.read_bytes() == b'correct'
    monkeypatch.setattr(ai.request, 'urlopen', pytest.fail)
    assert ai._download('unused', digest, cache, threading.Event()) == entry


def test_platform_and_disk_space_preflight(tmp_path, monkeypatch):
    monkeypatch.setattr(ai.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(ai.platform, 'machine', lambda: 'x86_64')
    monkeypatch.setattr(ai.platform, 'mac_ver', lambda: ('14.0', (), 'x86_64'))
    assert ai.status('nodules', root=tmp_path) == 'unsupported'
    assert ai.status('radiomics', root=tmp_path) == 'available'
    monkeypatch.setattr(ai.shutil, 'disk_usage', lambda folder: type('Disk', (), {'free': 1})())
    with pytest.raises(OSError, match='2 GiB'):
        ai.install('radiomics', threading.Event(), pytest.fail, root=tmp_path)
    assert not list(tmp_path.glob('*/*/venv'))


def test_cancellation_stops_external_command(tmp_path):
    cancel = threading.Event()
    timer = threading.Timer(.3, cancel.set)
    timer.start()
    try:
        with pytest.raises(InterruptedError):
            ai._run([sys.executable, '-c', 'import time;time.sleep(30)'], dict(ai.os.environ), tmp_path, cancel)
    finally:
        timer.join()


def test_frozen_worker_environment_excludes_bundle_libraries(tmp_path, monkeypatch):
    from voxplane.infrastructure.local_inference_process import external_environment
    bundle = tmp_path / 'gui'
    external = tmp_path / 'external'
    monkeypatch.setattr(sys, '_MEIPASS', str(bundle), raising=False)
    monkeypatch.setenv('PATH', ai.os.pathsep.join(map(str, (bundle / 'bin', external))))
    monkeypatch.setenv('_PYI_APPLICATION_HOME_DIR', str(bundle))
    monkeypatch.setenv('DYLD_LIBRARY_PATH', str(bundle))
    monkeypatch.setenv('PYTHONHOME', str(bundle))
    monkeypatch.setenv('LD_LIBRARY_PATH_ORIG', str(external))
    env = external_environment()
    assert env['PATH'] == env['LD_LIBRARY_PATH'] == str(external)
    assert not {'_PYI_APPLICATION_HOME_DIR', 'DYLD_LIBRARY_PATH', 'PYTHONHOME'} & env.keys()


def test_concurrent_installers_fetch_shared_bootstrap_once(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    calls = []
    def fetch(*args, **kwargs):
        calls.append(1)
        return io.BytesIO(b'uv')
    monkeypatch.setattr(ai.request, 'urlopen', fetch)
    digest = hashlib.sha256(b'uv').hexdigest()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(ai._download, 'unused', digest, tmp_path, threading.Event()) for _ in range(2)]
        assert [future.result(timeout=5) for future in futures] == [tmp_path / digest] * 2
    assert calls == [1]


@pytest.fixture
def existing_total(tmp_path, monkeypatch):
    from voxplane.infrastructure import existing_totalseg as external
    python = tmp_path / 'existing' / 'bin' / 'python'
    python.parent.mkdir(parents=True)
    python.touch()
    models = tmp_path / 'user weights'
    files = {name: name.encode() for name in external._FILES}
    monkeypatch.setattr(external, '_FILES', {name: hashlib.sha256(data).hexdigest() for name, data in files.items()})
    monkeypatch.setattr(external, 'installed_pythons', lambda: [str(python)])
    monkeypatch.setattr(external, 'weight_locations', lambda p: [models])
    package_file = python.parent / 'python_api.py'
    package_file.touch()
    monkeypatch.setattr(external, 'probe_runtime', lambda candidate, cancel:
                        external.ExistingRuntime(candidate.python, candidate.models, package_file) if candidate.python == python else None)
    archive = tmp_path / '297.zip'
    with zipfile.ZipFile(archive, 'w') as zipped:
        for name, data in files.items():
            zipped.writestr(f'{ai.MODEL}/{ai.TRAINER}/{name}', data)
    return python, models, archive


def test_compatible_totalseg_missing_weights_installs_only_private_model(tmp_path, existing_total, monkeypatch):
    python, models, archive = existing_total
    root = tmp_path / 'managed'
    calls = []
    def download(url, *args):
        calls.append(url)
        return archive
    monkeypatch.setattr(ai, '_download', download)
    monkeypatch.setattr(ai, '_run', lambda *args: pytest.fail('Tried to install Python or dependencies'))
    cancel = threading.Event()
    # Broken input weights must stay untouched, even when model setup is retried.
    original = models / ai.TOTAL_FILES[-1]
    original.parent.mkdir(parents=True)
    original.write_bytes(b'incomplete')
    result = ai.install('totalseg', cancel, lambda text: None, root=root)
    assert result.python == python and result.models.is_relative_to(root)
    assert ai.verified_weights(result.models, cancel) and original.read_bytes() == b'incomplete'
    assert ai.paths('totalseg', root=root) == result
    assert ai.install('totalseg', cancel, lambda text: None, root=root) == result
    assert calls == [ai.TOTAL_ARCHIVE]
    (python.parent / 'python_api.py').unlink()
    assert ai.paths('totalseg', root=root) is None


def test_incompatible_totalseg_falls_back_without_replacing_its_python_or_downloading_weights(runtime, existing_total, monkeypatch):
    from voxplane.infrastructure import existing_totalseg as external
    python, models, archive = existing_total
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(models)
    monkeypatch.setattr(external, 'probe_runtime', lambda candidate, cancel: None)
    # Exercise a model file beyond MAX_PATH even on a CI runner with short temp paths.
    if sys.platform == 'win32':
        runtime = runtime / ('deep-' + 'x' * max(1, 90 - len(str(runtime))))
    original_download = ai._download
    def download(url, *args):
        assert url != ai.TOTAL_ARCHIVE
        return original_download(url, *args)
    monkeypatch.setattr(ai, '_download', download)
    cancel = threading.Event()
    result = ai.install('totalseg', cancel, lambda text: None, root=runtime,
                        segmentation_config=(str(python), str(models)))
    assert result.python != python and python.read_bytes() == b''
    assert result.models.is_relative_to(runtime) and ai.verified_weights(result.models, cancel)
    assert result.models != models and ai.verified_weights(models, cancel)


def test_cancel_during_local_probe_never_falls_back_to_install(tmp_path, existing_total, monkeypatch):
    from voxplane.infrastructure import existing_totalseg as external
    def interrupt(*args):
        raise InterruptedError()
    monkeypatch.setattr(external, 'probe_runtime', interrupt)
    monkeypatch.setattr(ai, '_download', lambda *args: pytest.fail('Unexpected download after cancellation'))
    with pytest.raises(InterruptedError):
        ai.install('totalseg', threading.Event(), lambda text: None, root=tmp_path / 'managed')
    assert not list((tmp_path / 'managed').rglob('*.json'))


def test_existing_base_python_uses_private_venv_and_detects_removed_base(runtime, monkeypatch):
    python = runtime.parent / 'python'
    python.touch()
    commands = []
    original_run = ai._run
    def run(command, *args):
        commands.append(command)
        if 'find' in command:
            assert '--offline' in command and 'cpython-3.9.25-macos-aarch64-none' in command
            return str(python)
        return original_run(command, *args)
    monkeypatch.setattr(ai, '_run', run)
    result = ai.install('radiomics', threading.Event(), lambda text: None, root=runtime)
    assert ai.status('radiomics', root=runtime) == 'ready'
    assert not any('python' in cmd and 'install' in cmd for cmd in commands)
    assert all(cmd[cmd.index('--python') + 1] == result.python for cmd in commands if 'pip' in cmd)
    assert any('venv' in cmd and python in cmd and result.root / 'venv' in cmd for cmd in commands)
    python.unlink()
    assert ai.status('radiomics', root=runtime) == 'available'


@pytest.mark.parametrize("known_size", [True, False])
def test_network_error_retries_pypi_file_on_mirror_with_verified_progress(tmp_path, monkeypatch, known_size):
    payload = b'x' * (2**20 + 1)
    response = io.BytesIO(payload)
    response.headers = {'Content-Length': str(len(payload))} if known_size else {}
    calls, events = [], []
    def fetch(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise ai.error.URLError("network unreachable")
        return response
    monkeypatch.setattr(ai.request, 'urlopen', fetch)
    digest = hashlib.sha256(payload).hexdigest()
    cached = ai._download(ai.PYPI + 'test.whl', digest, tmp_path, threading.Event(), events.append)
    assert calls == [ai.PYPI + 'test.whl', ai.TUNA_PYPI + 'packages/test.whl']
    assert cached.read_bytes() == payload and 'Retrying via TUNA' in events
    assert events[-1] == ai.DownloadProgress(len(payload), len(payload) if known_size else 0)


@pytest.mark.parametrize("reason", ["error sending request", "Failed to download distribution due to network timeout"])
def test_dependency_retry_uses_same_lock_and_require_hashes(runtime, monkeypatch, reason):
    calls = []
    run = ai._run
    def fail_official(command, env, work, cancel):
        if '--require-hashes' in command:
            calls.append((list(command), env['UV_INDEX_URL']))
            if len(calls) == 1:
                raise RuntimeError(reason)
        return run(command, env, work, cancel)
    monkeypatch.setattr(ai, '_run', fail_official)
    events = []
    ai.install('radiomics', threading.Event(), events.append, root=runtime)
    assert calls == [(calls[0][0], 'https://pypi.org/simple'), (calls[0][0], ai.TUNA_PYPI + 'simple')]
    assert 'Retrying via TUNA' in events


def test_failed_download_identifies_host_in_ui_language(tmp_path, monkeypatch):
    from voxplane.i18n import error_message, localize
    from voxplane.i18n.messages import builtin

    url = ai.PYPI + 'runtime.whl'

    def unavailable(url, **kwargs):
        raise ai.error.HTTPError(url, 404, 'Not Found', None, None)

    monkeypatch.setattr(ai.request, 'urlopen', unavailable)
    with pytest.raises(RuntimeError) as failure:
        ai._download(url, '0' * 64, tmp_path, threading.Event())

    value = error_message(failure.value)
    assert value.key == 'ai.downloadFailed'
    for locale, expected in [('zh-CN', '下载'), ('en-US', 'download'), ('pt-BR', 'baixar')]:
        text = localize(value, builtin(locale)['messages'])
        assert expected in text and 'files.pythonhosted.org' in text and '404' in text
    assert not list(tmp_path.rglob('partial'))


def test_downloading_reports_first_available_bytes_and_honors_cancel():
    # A buffered HTTP response can receive many packets before read(1 MiB)
    # returns. Expose one received packet per read1, as HTTPResponse does.
    class Response(io.BytesIO):
        def read1(self, limit):
            return self.read(min(limit, 8192))

    cancel = threading.Event()
    received = []

    def report(update):
        received.append(update.received)
        cancel.set()

    destination = io.BytesIO()
    with pytest.raises(InterruptedError):
        ai._copy(Response(b'x' * 2**20), destination, cancel, report=report, total=2**20)
    assert received == [8192] and destination.tell() == 8192
