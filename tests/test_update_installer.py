"""Native updater integration against tiny disposable apps, never the installed app."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import time

import pytest

from voxplane.core.app_updates import Installation, Release
from voxplane.infrastructure.update_installer import prepare_installer, launch_installer


def release(name, version='1.7.0'):
    return Release(version, '', name, '', '', 1, '')


def test_scripts_quote_paths_and_do_not_execute_release_notes(tmp_path, monkeypatch):
    stub = tmp_path / 'test-mover'
    stub.write_bytes(b'not used by the syntax check')
    monkeypatch.setattr('voxplane.infrastructure.update_installer.MAC_MOVER', stub, raising=False)
    target = tmp_path / "My app's $(touch NOT_ALLOWED).app"
    (target / 'Contents/MacOS').mkdir(parents=True)
    (target / 'Contents/MacOS/VoxPlane').touch()
    package = tmp_path / 'update.dmg'
    package.write_bytes(b'test')
    command = prepare_installer(Installation('macos', target), release(package.name), package, 'a'*64, pid=2147483647)
    assert command[0] == '/bin/sh'
    script = Path(command[1]).read_text()
    assert '/usr/bin/codesign --verify --deep --strict' in script
    assert script.index('while kill -0') < script.index('"$stage/move-bundle" "$target" "$backup"')
    assert '/bin/mv' not in script and (tmp_path / 'move-bundle').read_bytes() == stub.read_bytes()
    if sys.platform != 'win32':
        subprocess.run(['/bin/sh', '-n', command[1]], check=True)


@pytest.mark.parametrize("kind", ["macos", "windows_installer"])
def test_directory_update_requires_a_separate_staging_folder(tmp_path, kind):
    target = tmp_path / 'VoxPlane.app'
    package = target / 'download' / 'setup'
    package.parent.mkdir(parents=True)
    exe = target / ('Contents/MacOS/VoxPlane' if kind == 'macos' else 'VoxPlane.exe')
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.touch()
    package.write_bytes(b'package')
    with pytest.raises(OSError):
        prepare_installer(Installation(kind, target), release(package.name), package, 'a' * 64)
    assert not (package.parent / 'health.json').exists()


@pytest.mark.parametrize("kind", ["macos", "windows_installer", "windows_portable"])
def test_replacement_during_download_is_not_treated_as_the_running_app(tmp_path, kind, monkeypatch):
    stub = tmp_path / 'move-bundle'
    stub.write_bytes(b'stub')
    monkeypatch.setattr('voxplane.infrastructure.update_installer.MAC_MOVER', stub)
    target = tmp_path / ('VoxPlane.exe' if kind == 'windows_portable' else 'VoxPlane.app')
    exe = {'macos': target / 'Contents/MacOS/VoxPlane',
           'windows_installer': target / 'VoxPlane.exe', 'windows_portable': target}[kind]
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b'old')
    running = Installation(kind, target)
    # An unrelated application with the same name arrived during the download.
    moved = tmp_path / 'moved'
    target.rename(moved)
    if kind == 'windows_portable':
        shutil.copy2(moved, target)
    else:
        shutil.copytree(moved, target)
        (target / 'user-file').write_text('keep')
    package = tmp_path / 'stage' / 'download'
    package.parent.mkdir()
    package.write_bytes(b'new')
    with pytest.raises(OSError):
        prepare_installer(running, release(package.name), package, 'a' * 64)
    assert sorted(p.name for p in package.parent.iterdir()) == [package.name]
    assert exe.read_bytes() == b'old'
    if kind != 'windows_portable':
        assert (target / 'user-file').read_text() == 'keep'


def test_detached_helper_uses_fresh_pyinstaller_environment(tmp_path, monkeypatch):
    bundle = tmp_path / 'old-bundle'
    bundle.mkdir()
    monkeypatch.setattr(sys, '_MEIPASS', str(bundle), raising=False)
    monkeypatch.setenv('PATH', str(bundle) + os.pathsep + os.environ.get('PATH', ''))
    code = 'import os,json; print(json.dumps({k:os.environ.get(k) for k in ["PATH","PYINSTALLER_RESET_ENVIRONMENT"]}))'
    log = tmp_path / 'helper.log'
    process = launch_installer([sys.executable, '-c', code], log)
    assert process.wait(timeout=15) == 0
    data = json.loads(log.read_text())
    assert data['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
    assert str(bundle) not in data['PATH'].split(os.pathsep)


@pytest.mark.skipif(sys.platform != 'win32', reason='Native Windows PowerShell handoff')
def test_windows_helper_executes_after_launcher_exits(tmp_path):
    script = tmp_path / 'helper.ps1'
    marker = tmp_path / 'completed.txt'
    log = tmp_path / 'helper.log'
    script.write_text("""param([int]$Owner, [string]$Marker)
$ErrorActionPreference = 'Stop'
$parent = Get-Process -Id $Owner -ErrorAction SilentlyContinue
if ($parent) { $parent.WaitForExit() }
# Publish only after the writer closes. A reader can see an open file before Set-Content finishes.
$pending = "$Marker.tmp"
Set-Content -LiteralPath $pending -Value 'completed' -Encoding ASCII
[System.IO.File]::Move($pending, $Marker)
""", encoding='utf-8-sig')
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    parent_code = """import os, sys
from pathlib import Path
from voxplane.infrastructure.update_installer import launch_installer
shell, script, marker, log = sys.argv[1:]
launch_installer([shell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                  '-File', script, str(os.getpid()), marker], Path(log))
"""
    subprocess.run([sys.executable, '-c', parent_code, str(shell), str(script), str(marker), str(log)],
                   check=True, timeout=30)
    deadline = time.monotonic() + 20
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(.1)
    assert marker.exists(), log.read_text(errors='replace')
    assert marker.read_text().strip() == 'completed'


@pytest.fixture(scope="module")
def mac_mover(tmp_path_factory):
    mover = tmp_path_factory.mktemp("mac-mover") / "move-bundle"
    src = Path(__file__).resolve().parents[1] / 'packaging/macos/rename_bundle.c'
    subprocess.run(['/usr/bin/clang', '-Wall', '-Werror', str(src), '-o', str(mover)], check=True)
    return mover


def _mac_test_app(path, version, failure=''):
    (path / 'Contents/MacOS').mkdir(parents=True)
    if version == '1.6.0' or failure == 'startup':
        shutil.copyfile('/usr/bin/false' if failure == 'startup' and version == '1.7.0' else '/usr/bin/true',
                        path / 'Contents/MacOS/VoxPlane')
    else:
        source_code = path.parent.parent / 'probe.c'
        source_code.write_text(r'''#include <stdio.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
if (argc != 3) return 1;
FILE *f = fopen(argv[2], "r"); char data[16384] = {0};
if (!f) return 1; fread(data, 1, sizeof(data)-1, f); fclose(f);
char *p = strstr(data, "\"token\": \""); if (!p) return 1;
char token[33] = {0}; memcpy(token, p + 10, 32);
char path[16384]; strcpy(path, argv[2]); strcpy(strrchr(path, '/') + 1, "ready");
ACKNOWLEDGE
sleep(5); return 0;
}'''.replace('ACKNOWLEDGE', 'sleep(30);' if failure == 'timeout' else
            'f=fopen(path,"w"); if(!f) return 1; fputs(token,f); fclose(f);'))
        subprocess.run(['/usr/bin/clang', str(source_code), '-o', str(path / 'Contents/MacOS/VoxPlane')],
                       check=True, stdout=subprocess.PIPE)
    (path / 'Contents/MacOS/VoxPlane').chmod(0o755)
    (path / 'Contents/Info.plist').write_bytes(plistlib.dumps(dict(
        CFBundleIdentifier='com.junliu.voxplane', CFBundleExecutable='VoxPlane',
        CFBundleName='VoxPlane', CFBundlePackageType='APPL', CFBundleShortVersionString=version)))
    subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(path)], check=True, stdout=subprocess.PIPE)


@pytest.fixture(scope="module")
def mac_test_image(tmp_path_factory):
    # Every case gets its own mutable copy. Only the app's startup behavior
    # differs between image builds, so create and verify each input once.
    images = {}

    def copy(failure, destination):
        mode = failure if failure in {"startup", "timeout"} else "healthy"
        if mode not in images:
            root = tmp_path_factory.mktemp("dmg-" + mode)
            source = root / "dmg-source"
            _mac_test_app(source / "VoxPlane.app", "1.7.0", mode)
            image = root / "fixture.dmg"
            subprocess.run(["/usr/bin/hdiutil", "create", "-srcfolder", str(source),
                            "-volname", "VoxPlaneUpdateTest", "-format", "UDZO", str(image)],
                           check=True, stdout=subprocess.PIPE, timeout=60)
            subprocess.run(["/usr/bin/hdiutil", "verify", str(image)],
                           check=True, stdout=subprocess.PIPE, timeout=60)
            images[mode] = image
        shutil.copyfile(images[mode], destination)

    return copy


@pytest.mark.skipif(sys.platform != 'darwin', reason='Native macOS DMG and app replacement')
@pytest.mark.parametrize('failure', [
    '', 'checksum', 'replace', 'startup', 'timeout',
    'before_backup', 'after_backup', 'before_rollback', 'backup_taken', 'fresh_taken', 'added_file',
    'late_backup', 'late_target', 'late_restore', 'late_failed', 'late_package', 'late_fresh', 'rewritten_package',
    'old_binary', 'rollback_binary', 'backup_added', 'backup_rewritten',
    'root_added_before_snapshot', 'nested_added_before_snapshot',
])
def test_macos_real_dmg_update_and_failure_preserves_original(tmp_path, failure, mac_mover, mac_test_image, monkeypatch):
    monkeypatch.setattr('voxplane.infrastructure.update_installer.MAC_MOVER', mac_mover, raising=False)

    target = tmp_path / "Applications with space's" / 'VoxPlane.app'
    _mac_test_app(target, '1.6.0')
    stage = tmp_path / 'update-test'
    stage.mkdir()
    package = stage / 'VoxPlane-1.7.0-macos-arm64.dmg'
    mac_test_image(failure, package)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    command = prepare_installer(Installation('macos', target), release(package.name), package,
                                '0' * 64 if failure == 'checksum' else digest, pid=2147483647)
    script = Path(command[1])
    helper = script.read_text()
    # Record the recovery choice without asking Launch Services to open a test bundle.
    assert '/usr/bin/open -n "$relaunch"' in helper
    helper = helper.replace('/usr/bin/open -n "$relaunch"', 'printf "%s" "$relaunch" > "$stage/relaunch"')
    replacement = 'mkdir "$target"; printf keep > "$target/user-file"'
    old_exe = target / 'Contents/MacOS/VoxPlane'
    old_info = (target / 'Contents/Info.plist').read_bytes()
    additions = {
        'root_added_before_snapshot': '.DS_Store',
        'nested_added_before_snapshot': 'Contents/MacOS/user-file',
    }
    if failure in additions:
        (target / additions[failure]).write_text('keep')
    if failure == 'old_binary':
        stat = old_exe.stat()
        old_exe.rename(stage / 'original')
        old_exe.write_bytes(b'X' * stat.st_size)
        os.utime(old_exe, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    elif failure == 'rollback_binary':
        helper = helper.replace('\nmoved=1\n', '\nmoved=1\n' + replacement +
                                '\nmv "$backup/Contents/MacOS/VoxPlane" "$stage/original"\n'
                                'printf keep > "$backup/Contents/MacOS/VoxPlane"\nexit 1\n')
    elif failure in {'backup_added', 'backup_rewritten'}:
        edit = ('printf keep > "$backup/user-file"' if failure == 'backup_added' else
                'printf X | /bin/dd of="$backup/Contents/Info.plist" bs=1 count=1 conv=notrunc 2>/dev/null')
        helper = helper.replace('\ninstalled=1\n', '\ninstalled=1\n' + edit + '\n')
    if failure == 'rewritten_package':
        stat = package.stat()
        package.write_bytes(b'X' * stat.st_size)
        os.utime(package, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    if failure == 'timeout':
        helper = helper.replace('health_timeout=60', 'health_timeout=3')
    elif failure == 'replace':
        helper = helper.replace('"$stage/move-bundle" "$fresh" "$target" "$fresh_id"', 'false # inject rename failure')
    elif failure in {'late_backup', 'late_target', 'late_restore', 'late_failed'}:
        # Create a directory *after* all shell checks, immediately before the rename.
        source, dest = {
            'late_backup': ('target', 'backup'), 'late_target': ('fresh', 'target'),
            'late_restore': ('backup', 'target'), 'late_failed': ('target', 'fresh'),
        }[failure]
        move = f'"$stage/move-bundle" "${source}" "${dest}"'
        assert helper.count(move) == 1
        take = f'mkdir "${dest}"; printf keep > "${dest}/user-file"; '
        helper = helper.replace(move, take + move)
        if failure in {'late_restore', 'late_failed'}:
            helper = helper.replace('\ninstalled=1\n', '\ninstalled=1\nexit 1\n')
    elif failure == 'late_package':
        helper = helper.replace('\nnewpid=$!\n', '\nnewpid=$!\nprintf keep > "$package"\nexit 1\n')
    elif failure == 'late_fresh':
        helper = helper.replace('\nmoved=1\n', '\nmoved=1\nprintf keep > "$fresh/user-file"\nexit 1\n')
    elif failure == 'before_backup':
        target.rename(stage / 'original')
        target.mkdir()
        (target / 'user-file').write_text('keep')
    elif failure == 'after_backup':
        helper = helper.replace('\nmoved=1\n', '\nmoved=1\n' + replacement + '\n')
    elif failure == 'added_file':
        helper = helper.replace('\ninstalled=1\n', '\ninstalled=1\nprintf keep > "$target/user-file"\nexit 1\n')
    elif failure == 'before_rollback':
        helper = helper.replace('\ninstalled=1\n', '\ninstalled=1\nmv "$target" "$stage/displaced"\n'
                                + replacement + '\nexit 1\n')
    elif failure in {'backup_taken', 'fresh_taken'}:
        slot = failure.split('_')[0]
        occupied = f'mkdir "${slot}"; printf keep > "${slot}/user-file"\n'
        helper = helper.replace('\nexited=1\n', '\nexited=1\n' + occupied)
    script.write_text(helper)
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    log = result.stdout + result.stderr
    preserve_after_success = failure in additions or failure in {'backup_added', 'backup_rewritten'}
    failed = bool(failure) and not preserve_after_success
    assert result.returncode == int(failed), log
    assert (stage / 'result').read_text() == ('failed' if failed else 'success'), log
    relaunched = stage / 'relaunch'
    if failure == 'late_package':
        assert package.read_text() == 'keep'
    elif failure == 'checksum':
        assert hashlib.sha256(package.read_bytes()).hexdigest() == digest
    elif failure == 'rewritten_package':
        assert package.read_bytes() == b'X' * stat.st_size
    else:
        assert not package.exists()
    if failure in {'old_binary', 'rollback_binary'}:
        assert not relaunched.exists() and (stage / 'original').exists()
        if failure == 'old_binary':
            assert old_exe.read_bytes() == b'X' * (stage / 'original').stat().st_size
            assert not list(target.parent.glob('.voxplane-backup-*'))
        else:
            retained, = target.parent.glob('.voxplane-backup-*')
            assert (retained / 'Contents/MacOS/VoxPlane').read_text() == 'keep'
            assert (target / 'user-file').read_text() == 'keep'
        return
    if preserve_after_success:
        assert not relaunched.exists()
        assert plistlib.loads((target / 'Contents/Info.plist').read_bytes())['CFBundleShortVersionString'] == '1.7.0'
        retained, = target.parent.glob('.voxplane-backup-*')
        if failure in additions:
            assert (retained / additions[failure]).read_text() == 'keep'
        elif failure == 'backup_added':
            assert (retained / 'user-file').read_text() == 'keep'
        else:
            assert (retained / 'Contents/Info.plist').read_bytes() == b'X' + old_info[1:]
        return
    if failure == 'late_failed':
        occupied, = target.parent.glob('.voxplane-update-*')
        assert sorted(p.name for p in occupied.iterdir()) == ['user-file']
        assert (occupied / 'user-file').read_text() == 'keep'
        original, = target.parent.glob('.voxplane-backup-*')
        assert Path(relaunched.read_text()).samefile(original)
        assert plistlib.loads((original / 'Contents/Info.plist').read_bytes())['CFBundleShortVersionString'] == '1.6.0'
        return
    if failure in {'before_backup', 'after_backup', 'before_rollback', 'late_target', 'late_restore'}:
        assert sorted(p.name for p in target.iterdir()) == ['user-file']
        assert (target / 'user-file').read_text() == 'keep'
        if failure == 'before_backup':
            assert not relaunched.exists()
            assert not list(target.parent.glob('.voxplane-backup-*'))
            original = stage / 'original'
        else:
            original, = target.parent.glob('.voxplane-backup-*')
            assert Path(relaunched.read_text()).samefile(original)
        assert plistlib.loads((original / 'Contents/Info.plist').read_bytes())['CFBundleShortVersionString'] == '1.6.0'
        return
    if failure:
        assert Path(relaunched.read_text()).samefile(target)
    else:
        assert not relaunched.exists()
    metadata = plistlib.loads((target / 'Contents/Info.plist').read_bytes())
    assert metadata['CFBundleShortVersionString'] == ('1.6.0' if failure else '1.7.0'), log
    if failure == 'added_file':
        saved, = target.parent.glob('.voxplane-update-*.app')
        assert (saved / 'user-file').read_text() == 'keep'
        assert not (target / 'user-file').exists()
    if failure == 'late_fresh':
        saved, = target.parent.glob('.voxplane-update-*.app')
        assert (saved / 'user-file').read_text() == 'keep'
    if failure in {'backup_taken', 'fresh_taken', 'late_backup'}:
        prefix = 'backup' if failure != 'fresh_taken' else 'update'
        occupied, = target.parent.glob(f'.voxplane-{prefix}-*')
        assert sorted(p.name for p in occupied.iterdir()) == ['user-file']
        assert (occupied / 'user-file').read_text() == 'keep'
    else:
        assert not list(target.parent.glob('.voxplane-backup-*'))


def windows_ready_app(stage, target):
    source = r'''using System; using System.IO; using System.Text.RegularExpressions;
class ReadyApp { static int Main(string[] args) {
    if (args.Length != 2 || args[0] != "--voxplane-update-check") return 1;
    string json = File.ReadAllText(args[1]);
    string token = Regex.Match(json, "[a-f0-9]{32}").Value;
    // Match the real client's QSaveFile commit before the installer reads the token.
    string ready = Path.Combine(Path.GetDirectoryName(args[1]), "ready");
    File.WriteAllText(ready + ".tmp", token);
    File.Move(ready + ".tmp", ready);
    System.Threading.Thread.Sleep(5000); return 0;
}}'''
    script = stage / 'ready-app.ps1'
    script.write_text("Add-Type -TypeDefinition @'\n" + source + "\n'@ -OutputAssembly '" +
                      str(target).replace("'", "''") + "' -OutputType ConsoleApplication\n", encoding='utf-8-sig')
    shell = str(Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe')
    subprocess.run([shell, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
                   check=True, capture_output=True)


def test_windows_portable_stage_uses_the_running_path_and_rejects_self_replacement(tmp_path):
    from base64 import b64decode
    target = tmp_path / 'VoxPlane-1.5.0-windows-x64-portable.exe'
    target.write_bytes(b'current')
    app = Installation('windows_portable', target)
    with pytest.raises(OSError):
        prepare_installer(app, release(target.name), target, '0' * 64)
    assert not (tmp_path / 'health.json').exists()
    stage = tmp_path / 'stage'
    stage.mkdir()
    package = stage / 'VoxPlane-1.7.0-windows-x64-portable.exe'
    package.write_bytes(b'next')
    other = tmp_path / 'unrelated.exe'
    other.write_bytes(b'unrelated')
    with pytest.raises(OSError):
        prepare_installer(Installation('windows_portable', other), release(package.name), package, '1' * 64)
    assert other.read_bytes() == b'unrelated' and not (stage / 'health.json').exists()
    command = prepare_installer(app, release(package.name), package, '1' * 64)
    health = json.loads((stage / 'health.json').read_bytes())
    script = Path(command[-1]).read_text(encoding='utf-8-sig')
    config = json.loads(b64decode(script.split("'")[1]))
    assert health['executable'] == config['target'] == config['executable'] == str(target)
    assert health['version'] == '1.7.0' and config['package'] == str(package)
    assert config['target_digest'] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert config['target_size'] == target.stat().st_size
    assert config['target_mtime'] == str(target.stat().st_mtime_ns // 100)


def test_windows_portable_paths_survive_the_helpers_working_directory(tmp_path, monkeypatch):
    from base64 import b64decode
    monkeypatch.chdir(tmp_path)
    target = Path("Área's [测试]") / 'VoxPlane-2.14.0-windows-x64-portable.exe'
    package = Path('updates') / 'VoxPlane-2.15.0-windows-x64-portable.exe'
    for path, data in [(target, b'original'), (package, b'package'), (package.parent / target, b'unrelated')]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    app = Installation('windows_portable', target)
    command = prepare_installer(app, release(package.name, '2.15.0'), package, '0' * 64)
    # launch_installer starts in the log folder, which can also contain a same-named copy.
    monkeypatch.chdir(package.parent)
    script = Path(command[-1])
    assert script.is_absolute() and script.parent == Path.cwd()
    config = json.loads(b64decode(script.read_text(encoding='utf-8-sig').split("'")[1]))
    assert all(Path(config[key]).is_absolute() for key in ('stage', 'package', 'target', 'fresh', 'backup'))
    assert Path(config['target']).samefile(tmp_path / target)
    assert Path(config['package']).samefile(tmp_path / package)
    assert config['target'] == json.loads(Path('health.json').read_bytes())['executable']
    assert target.read_bytes() == b'unrelated'


@pytest.mark.skipif(sys.platform != 'win32', reason='Native Windows PowerShell replacement')
@pytest.mark.parametrize('wrong_digest', [False, True])
@pytest.mark.parametrize('name', ['VoxPlane.exe', 'VoxPlane-1.5.0-windows-x64-portable.exe'])
def test_windows_portable_update_and_recovery(tmp_path, wrong_digest, name):
    target = tmp_path / 'Portable with spaces' / name
    target.parent.mkdir()
    # where.exe exits harmlessly without arguments and is present on supported Windows.
    executable = Path(os.environ['SystemRoot']) / 'System32/where.exe'
    shutil.copy2(executable, target)
    original = target.read_bytes()
    stage = tmp_path / 'update-test'
    stage.mkdir()
    package = stage / 'VoxPlane-1.7.0-windows-x64-portable.exe'
    sibling = target.with_name(package.name)
    sibling.write_bytes(b'another copy')
    windows_ready_app(stage, package)
    # An overlay differentiates new/old files while preserving a runnable PE.
    with package.open('ab') as stream: stream.write(b'new version')
    new = package.read_bytes()
    digest = hashlib.sha256(new).hexdigest()
    command = prepare_installer(Installation('windows_portable', target), release(package.name), package,
                                '0' * 64 if wrong_digest else digest, pid=2147483647)
    log = stage / 'helper.log'
    with launch_installer(command, log) as helper:
        assert helper.wait(timeout=60) == (1 if wrong_digest else 0), log.read_text(errors='replace')
    assert target.read_bytes() == (original if wrong_digest else new)
    assert sibling.read_bytes() == b'another copy'
    assert (stage / 'result').read_text().strip() == ('failed' if wrong_digest else 'success')


@pytest.mark.skipif(sys.platform != 'win32', reason='Native Windows PowerShell rollback')
@pytest.mark.parametrize('when', [
    'normal', 'before_backup', 'after_backup', 'before_rollback', 'same_content', 'matching_stat',
    'replaced_backup', 'replaced_package', 'replaced_fresh',
])
def test_windows_portable_rollback_never_overwrites_a_replacement(tmp_path, when):
    target = tmp_path / 'Portable copy' / 'VoxPlane-1.6.0-windows-x64-portable.exe'
    target.parent.mkdir()
    native = Path(os.environ['SystemRoot']) / 'System32/where.exe'
    shutil.copy2(native, target)
    stage = tmp_path / 'stage'
    stage.mkdir()
    package = stage / 'VoxPlane-1.7.0-windows-x64-portable.exe'
    package.write_bytes(b'candidate')
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    command = prepare_installer(Installation('windows_portable', target), release(package.name),
                                package, digest, pid=2147483647)
    script = Path(command[-1])
    source = script.read_text(encoding='utf-8-sig')
    # Interrupt only the generated helper in this temporary test directory.
    move = '[System.IO.File]::Move($c.fresh, $c.target)'
    start = '$executable = $c.target'
    other = "[System.IO.File]::WriteAllText($c.target, 'other')"
    assert move in source and source.count(start) == 1
    if when == 'before_backup':
        target.write_bytes(b'other')
    elif when == 'matching_stat':
        stamp = target.stat()
        target.write_bytes(b'!' * stamp.st_size)
        os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    elif when == 'replaced_package':
        source = source.replace(start, other.replace('$c.target', '$c.package') + '\n        ' + start)
    elif when == 'replaced_backup':
        source = source.replace(start, other.replace('$c.target', '$c.backup') + '\n        ' + start)
    elif when == 'replaced_fresh':
        source = source.replace(move, other.replace('$c.target', '$c.fresh') + "\n        throw 'Interrupted'")
    elif when == 'after_backup':
        source = source.replace(move, other + '\n        ' + move, 1)
    elif when == 'before_rollback':
        source = source.replace(start, other + '\n        ' + start)
    elif when == 'same_content':
        stamp = '[System.IO.File]::SetLastWriteTimeUtc($c.target, $candidateTime.AddDays(-1))'
        source = source.replace(start, stamp + '\n        ' + start)
    script.write_text(source.replace(start, "throw 'Simulated startup failure'"), encoding='utf-8-sig')
    log = stage / 'helper.log'
    with launch_installer(command, log) as helper:
        assert helper.wait(timeout=60) == 1, log.read_text(errors='replace')
    assert (stage / 'result').read_text().strip() == 'failed'
    expected = {'normal': native.read_bytes(), 'same_content': b'candidate',
                'matching_stat': b'!' * native.stat().st_size, 'replaced_backup': b'candidate',
                'replaced_package': native.read_bytes(), 'replaced_fresh': native.read_bytes()}
    assert target.read_bytes() == expected.get(when, b'other')
    if when == 'replaced_package':
        assert package.read_bytes() == b'other'
    if when == 'replaced_backup':
        backup, = target.parent.glob('.voxplane-backup-*.exe')
        assert backup.read_bytes() == b'other'
        return
    if when == 'replaced_fresh':
        fresh, = target.parent.glob('.voxplane-update-*.exe')
        assert fresh.read_bytes() == b'other'
        return
    backups = list(target.parent.glob('.voxplane-backup-*.exe'))
    assert [p.read_bytes() for p in backups] == ([native.read_bytes()] if when in (
        'after_backup', 'before_rollback', 'same_content') else [])
    assert not list(target.parent.glob('.voxplane-update-*.exe'))


@pytest.mark.skipif(sys.platform != 'win32', reason='Native Windows installer handoff and rollback')
@pytest.mark.parametrize('failure', [
    '', 'setup', 'before_backup', 'before_rollback', 'added_file', 'backup_taken', 'matching_stat',
    'backup_file', 'backup_folder', 'rollback_file', 'rollback_edit',
])
def test_windows_installer_exit_code_and_backup_restore(tmp_path, failure):
    setup_fails = failure not in {'', 'backup_file', 'backup_folder'}
    changed_backup = failure in {'backup_file', 'backup_folder', 'rollback_file', 'rollback_edit'}
    target = tmp_path / "Installed app's directory"
    target.mkdir()
    native = Path(os.environ['SystemRoot']) / 'System32/where.exe'
    shutil.copy2(native, target / 'VoxPlane.exe')
    (target / 'version.txt').write_text('old')
    stage = tmp_path / 'update-test'
    stage.mkdir()
    package = stage / 'setup.exe'
    ready_app = stage / 'ready-app.exe'
    windows_ready_app(stage, ready_app)
    # Compile a tiny stand-in that accepts Inno's /DIR argument, changes one
    # application file, then returns success/failure. Production still runs Inno.
    source = '''using System; using System.IO; class Setup {
        static int Main(string[] args) {
            string dir = Array.Find(args, a => a.StartsWith("/DIR=")).Substring(5).Trim('"');
            File.WriteAllText(Path.Combine(dir, "version.txt"), "new");
            File.Copy(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "ready-app.exe"), Path.Combine(dir, "VoxPlane.exe"), true);
            return EXITCODE;
        }
    }'''.replace('EXITCODE', '1' if setup_fails else '0')
    build = stage / 'compile.ps1'
    build.write_text("Add-Type -TypeDefinition @'\n" + source + "\n'@ -OutputAssembly '" + str(package).replace("'", "''")
                     + "' -OutputType ConsoleApplication\n", encoding='utf-8-sig')
    shell = str(Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe')
    subprocess.run([shell, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(build)], check=True, capture_output=True)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    command = prepare_installer(Installation('windows_installer', target), release(package.name), package, digest, pid=2147483647)
    script = Path(command[-1])
    helper = script.read_text(encoding='utf-8-sig')
    check_exit = 'if ($setup.ExitCode -ne 0)'
    before_backup = 'Copy-Item -LiteralPath $c.target -Destination $c.backup'
    assert check_exit in helper and before_backup in helper
    if failure == 'matching_stat':
        executable = target / 'VoxPlane.exe'
        stat = executable.stat()
        executable.write_bytes(b'!' * stat.st_size)
        os.utime(executable, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    elif failure == 'before_backup':
        target.rename(stage / 'original')
        target.mkdir()
        (target / 'user-file').write_text('keep')
    elif changed_backup:
        # Alter only the completed backup, after setup returns but before success or rollback.
        edit = "[IO.File]::WriteAllText((Join-Path $c.backup 'user-file'), 'keep')"
        if failure == 'backup_folder':
            edit = "[void][IO.Directory]::CreateDirectory((Join-Path $c.backup 'user-folder'))"
        elif failure == 'rollback_edit':
            edit = '''$file = Join-Path $c.backup 'version.txt'
        $stamp = [IO.File]::GetLastWriteTimeUtc($file)
        [IO.File]::WriteAllText($file, 'alt')
        [IO.File]::SetLastWriteTimeUtc($file, $stamp)'''
        helper = helper.replace(check_exit, edit + '\n        ' + check_exit)
        # Record an attempted restart even if the old process would immediately exit.
        restart = 'Start-Process -FilePath $old -ErrorAction SilentlyContinue'
        assert helper.count(restart) == 1
        helper = helper.replace(restart, "[IO.File]::WriteAllText((Join-Path $c.stage 'reopened'), $old)")
    elif failure in {'added_file', 'before_rollback'}:
        replace = '''[System.IO.Directory]::Move($c.target, (Join-Path $c.stage 'displaced'))
        [void][System.IO.Directory]::CreateDirectory($c.target)
        ''' if failure == 'before_rollback' else ''
        add = "[IO.File]::WriteAllText((Join-Path $c.target 'user-file'), 'keep')"
        helper = helper.replace(check_exit, replace + add + '\n        ' + check_exit)
    elif failure == 'backup_taken':
        intercept = '''[void][System.IO.Directory]::CreateDirectory($c.backup)
        [IO.File]::WriteAllText((Join-Path $c.backup 'user-file'), 'keep')
        '''
        helper = helper.replace("if (-not (Test-UpdateContent $payload", intercept + "if (-not (Test-UpdateContent $payload")
    script.write_text(helper, encoding='utf-8-sig')
    log = stage / 'helper.log'
    with launch_installer(command, log) as helper:
        assert helper.wait(timeout=60) == (1 if setup_fails else 0), log.read_text(errors='replace')
    assert (stage / 'result').read_text().strip() == ('failed' if setup_fails else 'success')
    backups = list(target.parent.glob('.voxplane-backup-*'))
    failed = list(target.parent.glob('.voxplane-failed-*'))
    if changed_backup:
        backup, = backups
        assert not failed and not (stage / 'reopened').exists()
        assert (target / 'version.txt').read_text() == 'new'
        assert (target / 'VoxPlane.exe').read_bytes() == ready_app.read_bytes()
        assert (backup / 'VoxPlane.exe').read_bytes() == native.read_bytes()
        assert (backup / 'version.txt').read_text() == ('alt' if failure == 'rollback_edit' else 'old')
        if failure == 'backup_folder':
            assert (backup / 'user-folder').is_dir()
        elif failure != 'rollback_edit':
            assert (backup / 'user-file').read_text() == 'keep'
        return
    if failure == 'matching_stat':
        assert not backups and not failed
        assert (target / 'VoxPlane.exe').read_bytes() == b'!' * native.stat().st_size
        assert (target / 'version.txt').read_text() == 'old'
        return
    if failure in {'before_backup', 'before_rollback'}:
        assert sorted(p.name for p in target.iterdir()) == ['user-file']
        assert (target / 'user-file').read_text() == 'keep'
        if failure == 'before_backup':
            assert not backups
            original = stage / 'original'
        else:
            original, = backups
        assert (original / 'version.txt').read_text() == 'old'
        assert (original / 'VoxPlane.exe').read_bytes() == native.read_bytes()
        return
    if failure == 'backup_taken':
        backup, = backups
        assert sorted(p.name for p in backup.iterdir()) == ['user-file']
        assert (backup / 'user-file').read_text() == 'keep'
    else:
        assert not backups
    if failure == 'added_file':
        saved, = failed
        assert (saved / 'user-file').read_text() == 'keep'
    elif not failure:
        assert not failed
    assert not list(target.glob('.voxplane-owner-*'))
    assert (target / 'version.txt').read_text() == ('old' if failure else 'new')
    assert (target / 'VoxPlane.exe').read_bytes() == (native.read_bytes() if failure else ready_app.read_bytes())
