"""Install optional AI tools into private, independently replaceable environments."""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
from urllib import request
import uuid
import zipfile

from .local_inference_process import external_dll_directory, external_environment, terminate_tree
from .totalsegmentator_bridge import MODEL, TRAINER

ASSETS = Path(__file__).with_name('managed_ai_assets')
TOOLS = ('totalseg', 'nodules', 'radiomics')
PYPI = 'https://files.pythonhosted.org/packages/'
UV = {
    'darwin-arm64': ('7b/5e/cf7b94ed3b1932c2a62573dcd388ad6c1da5c52111cd71ab7f20faa4a0aa/uv-0.11.26-py3-none-macosx_11_0_arm64.whl',
                     '7b6d078d2ce83897884c2330c0676f27be4bf3d223fb2a409460f579fb5f0a98'),
    'darwin-x86_64': ('ec/80/525b73c8188e7052343e7109466a08fcd5195055aff4b0346ce3622e48cb/uv-0.11.26-py3-none-macosx_10_12_x86_64.whl',
                      'a58a06e5a4b0035538d3ab4160ad74c716076ea7148eb3317171c6276ac020b4'),
    'windows-amd64': ('d0/13/9c588226d5b478328d739e654944430719f3ffe8999d6a24d425ec9664ab/uv-0.11.26-py3-none-win_amd64.whl',
                      'd95567e9470dc48ff03265f420c3c6973f6437f18a79d5e00b6eb4b2d9379907'),
}
RADIO = {
    'darwin-arm64': ('pyradiomics-3.1.0-cp39-cp39-macosx_11_0_arm64.whl',
                     '79d48e9484ba14760a2932d4ebcfd45b693be06364ec35ffcdc03125d422e0ff'),
    'darwin-x86_64': (PYPI + 'd0/09/80f28d9dd26e6952d779f2fff6fc37a61a6f5bbfcfc7bd96864a7b84fa9f/pyradiomics-3.1.0-cp39-cp39-macosx_11_0_x86_64.whl',
                      '8552b9cfa77502ff071d7cb8a1aa3388d23abbce5ea0819864128469c9139a1e'),
    'windows-amd64': (PYPI + '0c/42/9bcefd036d0170295df6a545433548917c71687e029bae9d87e8a720432d/pyradiomics-3.1.0-cp39-cp39-win_amd64.whl',
                      '1411f19206a844404110e31c9a211b0e10ae6e32b04153747c7c139fa466fcec'),
}
BUNDLE = ('https://huggingface.co/MONAI/lung_nodule_ct_detection/resolve/'
          '9d6622fda0e52be0a4155fed2e0afb9c17bcd80b/')
BUNDLE_FILES = {
    'configs/inference.json': 'd8e69c1ac4fa419181d0af3a03d5a6aef7f8f4cb1e46cfecbc4dc6879090cda3',
    'models/model.pt': 'b5e79231466adae93a6fe8e8594029e9add142914e223b879aa0343bb2402d01',
}
TOTAL_ARCHIVE = ('https://github.com/wasserth/TotalSegmentator/releases/download/v2.0.0-weights/'
                 + MODEL + '.zip')
TOTAL_DIGEST = '0baa2c8de2975600eb31801dd5c1825cd2b356f794498659cf3348714c073394'
TOTAL_FILES = tuple(f'{MODEL}/{TRAINER}/{name}' for name in
                    ('plans.json', 'dataset.json', 'fold_0/checkpoint_final.pth'))
MODEL_FILES = {'totalseg': TOTAL_FILES, 'nodules': tuple(BUNDLE_FILES), 'radiomics': ()}
CHECK = {
    'radiomics': 'from radiomics import featureextractor, cMatrices, cShape; import SimpleITK, pywt',
    'totalseg': 'from totalsegmentator.python_api import get_task_config; import SimpleITK; '
                'assert get_task_config("total", fast=True, quiet=True)["task_id"] == 297',
    'nodules': 'from monai.apps.detection.networks.retinanet_detector import RetinaNetDetector; '
               'import torch, torchvision, nibabel, SimpleITK, scipy',
}


@dataclass(frozen=True)
class ToolPaths:
    root: Path

    @property
    def scripts(self):
        return self.root / 'venv' / ('Scripts' if os.name == 'nt' else 'bin')

    @property
    def python(self):
        return self.scripts / ('python.exe' if os.name == 'nt' else 'python')

    @property
    def models(self):
        return self.root / 'models'

    @property
    def env(self):
        return {'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'PYTHONNOUSERSITE': '1',
                'TOTALSEG_WEIGHTS_PATH': str(self.models)}


def default_root():
    if os.name == 'nt':
        parent = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local'))
    else:
        parent = Path.home() / 'Library' / 'Application Support'
    return parent / 'VoxPlane' / 'AI-tools'


def requirements(tool):
    if tool not in TOOLS:
        raise ValueError('Unknown AI tool')
    platforms = ('Windows x64, macOS 11+ Intel or Apple Silicon' if tool == 'radiomics'
                 else 'Windows x64, macOS 14+ Apple Silicon')
    return {'min_free_gib': {'totalseg': 10, 'nodules': 4, 'radiomics': 2}[tool],
            'platforms': platforms, 'device': 'CPU / Apple MPS' if tool == 'totalseg' else 'CPU'}


def _target(tool):
    if tool not in TOOLS:
        raise ValueError('Unknown AI tool')
    key = f'{platform.system().lower()}-{platform.machine().lower()}'
    if key not in UV:
        return None
    if key.startswith('darwin'):
        minimum = 11 if tool == 'radiomics' else 14
        if int(platform.mac_ver()[0].split('.')[0]) < minimum:
            return None
        if tool != 'radiomics' and key == 'darwin-x86_64':
            return None
    return key


def paths(tool, *, root=None):
    """Read the atomic completion record and verify expected local files exist."""
    target = _target(tool)
    if target is None:
        return None
    folder = Path(root or default_root()) / tool
    try:
        record = json.loads((folder / 'current.json').read_text(encoding='utf-8'))
        if record['version'] != 1 or record['target'] != target or not re.fullmatch('[a-f0-9]{32}', record['id']):
            return None
        result = ToolPaths(folder / record['id'])
        if not result.python.is_file():
            return None
        if set(record['files']) != set(MODEL_FILES[tool]):
            return None
        for filename, size in record['files'].items():
            if not isinstance(size, int) or size < 1 or (result.models / filename).stat().st_size != size:
                return None
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def status(tool, *, root=None):
    if not _target(tool):
        return 'unsupported'
    return 'ready' if paths(tool, root=root) else 'available'


def _check(cancel):
    if cancel.is_set():
        raise InterruptedError('Installation cancelled')


def _copy(src, dst, cancel, digest=None):
    while True:
        _check(cancel)
        block = src.read(1024 * 1024)
        if not block:
            return
        if digest is not None:
            digest.update(block)
        if dst is not None:
            dst.write(block)


def _download(url, digest, cache, cancel):
    """Publish only completely downloaded and verified content to the shared cache."""
    # Multiple tools share the bootstrap wheel and may install at the same time.
    # Serialize only this digest. Reuse the partial filename after a forced exit.
    lock = cache / '.locks' / digest
    lock.mkdir(parents=True, exist_ok=True)
    with _lock(lock, cancel):
        return _download_locked(url, digest, cache, lock / 'partial', cancel)


def _download_locked(url, digest, cache, pending, cancel):
    cached = cache / digest
    if cached.is_file():
        actual = hashlib.sha256()
        with cached.open('rb') as src:
            _copy(src, None, cancel, actual)
        if actual.hexdigest() == digest:
            return cached
    try:
        for attempt in range(3):
            _check(cancel)
            try:
                actual = hashlib.sha256()
                context = ssl.create_default_context()
                # A frozen interpreter may reference the build machine's CA directory.
                # Windows loads ROOT from the system store in create_default_context.
                if sys.platform == 'darwin' and Path('/etc/ssl/cert.pem').is_file():
                    context.load_verify_locations('/etc/ssl/cert.pem')
                with request.urlopen(url, timeout=20, context=context) as src, pending.open('wb') as dst:
                    _copy(src, dst, cancel, actual)
                if actual.hexdigest() != digest:
                    raise ValueError(f'Checksum mismatch for {url.split("/")[-1]}')
                os.replace(pending, cached)
                return cached
            except InterruptedError:
                raise
            except OSError:
                if attempt == 2:
                    raise
                cancel.wait(1 + attempt)
    finally:
        pending.unlink(missing_ok=True)


def _run(command, env, work, cancel):
    _check(cancel)
    job = None
    options = {'start_new_session': True}
    if os.name == 'nt':
        from .windows_inference_job import WindowsInferenceJob
        job = WindowsInferenceJob()
        options = {'creationflags': subprocess.CREATE_NO_WINDOW | 4}
    try:
        with contextlib.ExitStack() as stack:
            log = stack.enter_context(tempfile.TemporaryFile())
            if os.name != 'nt' and (work / '.incomplete').exists():
                import fcntl
                lease = stack.enter_context((work / '.incomplete').open('rb'))
                fcntl.flock(lease, fcntl.LOCK_SH)
                options['pass_fds'] = (lease.fileno(),)
            with external_dll_directory():
                proc = subprocess.Popen(command, cwd=work, env=env, stdout=log,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **options)
            try:
                if job:
                    job.attach_and_resume(proc.pid)
                while proc.poll() is None:
                    if cancel.wait(.15):
                        raise InterruptedError('Installation cancelled')
                if proc.returncode:
                    log.seek(max(0, log.tell() - 3000))
                    raise RuntimeError(log.read().decode('utf-8', errors='replace').strip()
                                       or f'Installer exited with code {proc.returncode}')
            finally:
                if proc.poll() is None:
                    terminate_tree(proc)
    finally:
        if job:
            job.close()


@contextlib.contextmanager
def _lock(folder, cancel):
    """An OS lock also releases after a crash; environments never move after creation."""
    with (folder / '.install.lock').open('a+b') as handle:
        if os.name == 'nt':
            import msvcrt
            if not handle.tell():
                handle.write(b'0')
                handle.flush()
            def acquire():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            def acquire():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            _check(cancel)
            try:
                acquire()
                break
            except (BlockingIOError, PermissionError):
                cancel.wait(.2)
        yield


def _install_models(tool, result, cache, cancel, report):
    result.models.mkdir()
    if tool == 'nodules':
        for name, digest in BUNDLE_FILES.items():
            report('Downloading ' + name)
            data = _download(BUNDLE + name + '?download=true', digest, cache, cancel)
            dest = result.models / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(data, dest)
    elif tool == 'totalseg':
        report('Downloading CT fast model 297')
        data = _download(TOTAL_ARCHIVE, TOTAL_DIGEST, cache, cancel)
        with zipfile.ZipFile(data) as archive:
            for member in TOTAL_FILES:
                dest = result.models / member
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as src, dest.open('wb') as dst:
                    _copy(src, dst, cancel)


def install(tool, cancel, on_event, *, root=None):
    """Run on a worker thread. on_event receives human-readable stage descriptions."""
    target = _target(tool)
    if not target:
        raise RuntimeError('This AI tool has no compatible runtime for this platform')
    base = Path(root or default_root()).expanduser().resolve()
    cache = base / 'downloads'
    folder = base / tool
    folder.mkdir(parents=True, exist_ok=True)
    with _lock(folder, cancel):
        installed = paths(tool, root=base)
        if installed:
            return installed
        # Only a transaction which never published its completion record carries
        # this marker. Keep old completed environments for already-running jobs.
        for marker in folder.glob('*/.incomplete'):
            if re.fullmatch('[0-9a-f]{32}', marker.parent.name) and not marker.parent.is_symlink():
                if os.name != 'nt':
                    import fcntl
                    with marker.open('rb') as lease:
                        try:
                            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            continue
                shutil.rmtree(marker.parent)
        minimum = requirements(tool)['min_free_gib']
        if shutil.disk_usage(folder).free < minimum * 1024**3:
            raise OSError(f'Installation requires {minimum} GiB of free space')
        generation = uuid.uuid4().hex
        result = ToolPaths(folder / generation)
        result.root.mkdir()
        try:
            pending = result.root / '.incomplete'
            pending.touch()
            on_event('Preparing verified installer')
            uv_file, digest = UV[target]
            uv_wheel = _download(PYPI + uv_file, digest, cache, cancel)
            name = 'uv.exe' if os.name == 'nt' else 'uv'
            uv = result.root / name
            with zipfile.ZipFile(uv_wheel) as whl, whl.open('uv-0.11.26.data/scripts/' + name) as src, uv.open('wb') as dst:
                _copy(src, dst, cancel)
            uv.chmod(0o700)
            env = {k: v for k, v in external_environment().items()
                   if not k.startswith(('UV_', 'PIP_', 'PYTHON', 'QT_', 'DYLD_', '_PYI_'))
                   and k not in ('VIRTUAL_ENV', 'CONDA_PREFIX', '__PYVENV_LAUNCHER__')}
            for scheme, proxy in request.getproxies().items():
                if scheme in ('http', 'https'):
                    env.setdefault(scheme.upper() + '_PROXY', proxy)
            env.update(UV_PYTHON_INSTALL_DIR=str(base / 'python'), UV_PYTHON_NO_REGISTRY='1',
                       UV_CACHE_DIR=str(base / 'package-cache'), UV_NO_CONFIG='1', UV_SYSTEM_CERTS='1', UV_INDEX_URL='https://pypi.org/simple',
                       PYTHONNOUSERSITE='1', PYTHONUTF8='1')
            version = '3.9.25' if tool == 'radiomics' else '3.12.13'
            on_event('Installing Python ' + version)
            _run([uv, 'python', 'install', version, '--no-bin', '--no-registry'], env, result.root, cancel)
            _run([uv, 'venv', '--managed-python', '--python', version, result.root / 'venv'], env, result.root, cancel)
            on_event('Installing locked dependencies')
            pip = [uv, 'pip', 'install', '--python', result.python]
            _run([*pip, '--require-hashes', '-r', ASSETS / f'{tool}-{target}.txt'], env, result.root, cancel)
            if tool == 'radiomics':
                url, digest = RADIO[target]
                if url.startswith('https:'):
                    wheel = result.root / url.rsplit('/', 1)[-1]
                    shutil.copyfile(_download(url, digest, cache, cancel), wheel)
                else:
                    wheel = ASSETS / url
                    if hashlib.sha256(wheel.read_bytes()).hexdigest() != digest:
                        raise ValueError('Bundled PyRadiomics checksum mismatch')
                _run([*pip, '--no-deps', wheel], env, result.root, cancel)
            _install_models(tool, result, cache, cancel, on_event)
            on_event('Checking installed runtime')
            _run([result.python, '-I', '-c', CHECK[tool]], env | result.env, result.root, cancel)
            _check(cancel)
            files = {p.relative_to(result.models).as_posix(): p.stat().st_size
                     for p in result.models.rglob('*') if p.is_file()}
            marker = result.root / 'complete.json'
            marker.write_text(json.dumps(dict(version=1, target=target, id=generation, files=files)), encoding='utf-8')
            uv.unlink()
            pending.unlink()
            os.replace(marker, folder / 'current.json')
            return result
        except BaseException:
            shutil.rmtree(result.root, ignore_errors=True)
            raise
