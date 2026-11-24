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
    with pytest.raises(ValueError, match='Checksum'):
        ai._download('https://example.test/archive', digest, cache, threading.Event())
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
