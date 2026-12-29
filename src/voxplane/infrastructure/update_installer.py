"""Detached installers. They wait for the app to exit before touching its files.

Only local, generated scripts run; release notes and downloaded scripts never run.
The package is checked again in the helper to cover the exit/install interval.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import uuid

from voxplane.core.app_updates import Installation, Release, windows_installation


MAC_MOVER = Path(sys.executable).resolve().parent.parent / "Helpers/move-bundle"


def prepare_installer(installation: Installation, release: Release, package: Path,
                      digest: str, *, pid: int | None = None) -> list[str]:
    installation.require_current()
    target = installation.target
    if target is None or not target.exists() or target.is_symlink():
        raise OSError("Application installation is unavailable")
    # The helper runs from the log directory. It must not move its own staging files.
    if package.is_symlink() or not package.is_file():
        raise OSError("Invalid update package")
    target = target.resolve(strict=True)
    package = package.resolve(strict=True)
    if installation.kind in {"macos", "windows_installer"}:
        if not target.is_dir() or package.is_relative_to(target):
            raise OSError("Invalid application or update path")
    # Do not prompt for administrator credentials or install elsewhere silently.
    if not os.access(target.parent, os.W_OK):
        raise PermissionError("Application folder is not writable")
    stage = package.parent
    token = uuid.uuid4().hex
    suffix = {"macos": ".app", "windows_portable": ".exe"}.get(installation.kind, "")
    backup = target.with_name(f".voxplane-backup-{token}{suffix}")
    fresh = target.with_name(f".voxplane-update-{token}" + (".app" if installation.kind == "macos" else ".exe"))
    executable = (target / "Contents/MacOS/VoxPlane" if installation.kind == "macos" else
                  target / "VoxPlane.exe" if installation.kind == "windows_installer" else target)
    values = dict(target=str(target), package=str(package), digest=digest, token=token,
                  executable=str(executable), health_timeout=60,
                  version=release.version, pid=pid if pid is not None else os.getpid(),
                  stage=str(stage), backup=str(backup), fresh=str(fresh), kind=installation.kind)
    if installation.kind == "macos":
        old = target.stat()
        binary = executable.stat()
        seconds, nanos = divmod(binary.st_ctime_ns, 1_000_000_000)
        dir_seconds, dir_nanos = divmod(old.st_ctime_ns, 1_000_000_000)
        payload = package.stat()
        values.update(target_id=f"{old.st_dev}:{old.st_ino}",
                      target_ctime=f"{dir_seconds}.{dir_nanos:09d}",
                      binary_id=f"{binary.st_dev}:{binary.st_ino}:{binary.st_size}:{seconds}.{nanos:09d}",
                      package_id=f"{payload.st_dev}:{payload.st_ino}:{payload.st_size}:{int(payload.st_mtime)}")
        # The original installation itself will be renamed. Keep its signed
        # helper available through either rollback path.
        mover = stage / "move-bundle"
        with mover.open("xb") as handle:
            handle.write(MAC_MOVER.read_bytes())
        mover.chmod(0o700)
    if installation.kind == "windows_portable":
        if windows_installation(target).kind != installation.kind or target.samefile(package):
            raise OSError("Invalid portable application or update path")
    if installation.kind in {"windows_installer", "windows_portable"}:
        if executable.is_symlink() or not executable.is_file():
            raise OSError("Invalid Windows executable")
        # Fingerprint the running copy only at handoff. Another file can have
        # the same size and restored modification time after the app exits.
        with executable.open("rb") as current:
            old = os.fstat(current.fileno())
            values["target_digest"] = hashlib.file_digest(current, "sha256").hexdigest()
        # Compare 100 ns Windows timestamps without passing a large number through JSON.
        values.update(target_size=old.st_size, target_mtime=str(old.st_mtime_ns // 100))
        if installation.kind == "windows_installer":
            values["failed"] = str(target.with_name(f".voxplane-failed-{token}"))
    installation.require_current()
    (stage / "health.json").write_text(json.dumps(dict(token=token, version=release.version,
        executable=str(executable))), encoding="utf-8")
    if installation.kind == "macos":
        script = stage / "install.sh"
        assignments = "\n".join(f"{key}={shlex.quote(str(value))}" for key, value in values.items())
        script.write_text("#!/bin/sh\n" + assignments + "\n" + MAC_SCRIPT, encoding="utf-8")
        script.chmod(0o700)
        return ["/bin/sh", str(script)]
    if installation.kind in {"windows_installer", "windows_portable"}:
        script = stage / "install.ps1"
        encoded = base64.b64encode(json.dumps(values, ensure_ascii=False).encode("utf-8")).decode("ascii")
        preamble = "$c = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + encoded + "')) | ConvertFrom-Json\n"
        script.write_text(preamble + WINDOWS_SCRIPT, encoding="utf-8-sig")
        shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        return [str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    raise ValueError("Unsupported installation")


def launch_installer(command: list[str], log: Path):
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        environment["PATH"] = os.pathsep.join(entry for entry in environment.get("PATH", "").split(os.pathsep)
                                              if entry and not Path(entry).is_relative_to(bundle))
    kwargs = {"stdin": subprocess.DEVNULL, "close_fds": True, "cwd": str(log.parent), "env": environment}
    restore_dll = None
    if os.name == "nt":
        # Windows PowerShell can exit before running its script with DETACHED_PROCESS.
        # A hidden console lets the helper run independently after the GUI exits.
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        # System PowerShell must not inherit PyInstaller's private DLL directory.
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetDllDirectoryW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p]
        kernel.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
        previous = ctypes.create_unicode_buffer(32768)
        kernel.GetDllDirectoryW(len(previous), previous)
        kernel.SetDllDirectoryW(None)
        restore_dll = lambda: kernel.SetDllDirectoryW(previous.value or None)
    else:
        kwargs["start_new_session"] = True
    # Explicitly close our copy of the log descriptor after the child inherits it.
    try:
        with log.open("ab") as output:
            try:
                return subprocess.Popen(command, stdout=output, stderr=output, **kwargs)
            except OSError as error:
                output.write(f"Update helper did not start (errno {error.errno}).\n".encode("ascii"))
                raise
    finally:
        if restore_dll:
            restore_dll()


MAC_SCRIPT = r'''
set -eu
mount="$stage/mount"
mounted=0
moved=0
installed=0
exited=0
newpid=""
fresh_id=""
old_tree=""
identity() {
    [ -d "$1" ] && [ ! -L "$1" ] && /usr/bin/stat -f '%d:%i' "$1"
}
matches() {
    [ -n "$2" ] && [ "$(identity "$1")" = "$2" ]
}
original() {
    matches "$1" "$target_id" && [ ! -L "$1/Contents" ] && [ ! -L "$1/Contents/MacOS" ] &&
        [ -f "$1/Contents/MacOS/VoxPlane" ] && [ ! -L "$1/Contents/MacOS/VoxPlane" ] &&
        [ "$(/usr/bin/stat -f '%d:%i:%z:%.9Fc' "$1/Contents/MacOS/VoxPlane")" = "$binary_id" ]
}
tree_digest() (
    # Relative names, physical links and file contents only. Do not follow app symlinks.
    set -o pipefail
    LC_ALL=C /usr/sbin/mtree -cPn -k type,size,link,sha256digest -p "$1" | /usr/bin/shasum -a 256
)
unchanged() {
    [ -n "$old_tree" ] && original "$1" && /usr/bin/codesign --verify --deep --strict "$1" &&
        current=$(tree_digest "$1") &&
        [ "$current" = "$old_tree" ] && original "$1"
}
vacant() {
    [ ! -e "$1" ] && [ ! -L "$1" ]
}
remove_package() {
    if [ -n "$package_id" ] && [ -f "$package" ] && [ ! -L "$package" ] &&
        [ "$(/usr/bin/stat -f '%d:%i:%z:%m' "$package")" = "$package_id" ]; then
        # A file can be rewritten in place without changing its length or timestamp.
        check=$(/usr/bin/shasum -a 256 < "$package") || return 1
        if [ "${check%% *}" = "$digest" ]; then /bin/rm -f "$package"; fi
        package_id=""
    fi
}
finish() {
    code=$?
    trap - EXIT
    if [ "$mounted" -eq 1 ]; then /usr/bin/hdiutil detach "$mount" -quiet || true; fi
    if [ "$code" -ne 0 ]; then
        if [ -n "$newpid" ] && kill -0 "$newpid" 2>/dev/null; then
            kill "$newpid" 2>/dev/null || true
            sleep 1
            kill -9 "$newpid" 2>/dev/null || true
            wait "$newpid" 2>/dev/null || true
        fi
        # A second install may have occupied either path while startup was pending.
        # Preserve the failed install (including any files added after the swap).
        relaunch=""
        if [ "$moved" -eq 1 ] && original "$backup"; then
            if [ "$installed" -eq 1 ] && matches "$target" "$fresh_id" && vacant "$fresh"; then
                "$stage/move-bundle" "$target" "$fresh" "$fresh_id" || true
            fi
            if vacant "$target"; then "$stage/move-bundle" "$backup" "$target" "$target_id" || true; fi
            if original "$backup"; then relaunch="$backup"; fi
        fi
        if original "$target"; then relaunch="$target"; fi
        # A failed copy can contain later additions. Leave it for inspection.
        remove_package || true
        printf 'failed' > "$stage/result"
        if [ "$exited" -eq 1 ] && [ -n "$relaunch" ] && unchanged "$relaunch"; then
            /usr/bin/open -n "$relaunch" || true
        fi
    fi
    exit "$code"
}
trap finish EXIT
# A timeout must leave the still-running application untouched.
attempt=0
while kill -0 "$pid" 2>/dev/null; do
    attempt=$((attempt + 1))
    [ "$attempt" -lt 120 ] || exit 1
    sleep 1
done
exited=1
original "$target"
# Keep full bundle I/O out of prepare_installer. Never delete or open an unverified backup.
old_tree=$(tree_digest "$target")
# A rename changes the directory ctime. Check it before the first move only.
[ "$(/usr/bin/stat -f '%.9Fc' "$target")" = "$target_ctime" ] || old_tree=""
actual=$(/usr/bin/shasum -a 256 < "$package")
[ "${actual%% *}" = "$digest" ]
/bin/mkdir "$mount"
/usr/bin/hdiutil attach "$package" -readonly -nobrowse -noautoopen -mountpoint "$mount" -quiet
mounted=1
source="$mount/VoxPlane.app"
[ -d "$source" ] && [ ! -L "$source" ]
[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$source/Contents/Info.plist")" = 'com.junliu.voxplane' ]
[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$source/Contents/Info.plist")" = "$version" ]
/usr/bin/codesign --verify --deep --strict "$source"
# Copy and verify on the destination filesystem before the two renames.
/bin/mkdir "$fresh"
fresh_id=$(identity "$fresh")
/usr/bin/ditto "$source" "$fresh"
/usr/bin/codesign --verify --deep --strict "$fresh"
original "$target"
vacant "$backup"
"$stage/move-bundle" "$target" "$backup" "$target_id"
original "$backup"
moved=1
matches "$fresh" "$fresh_id"
vacant "$target"
"$stage/move-bundle" "$fresh" "$target" "$fresh_id"
matches "$target" "$fresh_id"
installed=1
/usr/bin/hdiutil detach "$mount" -quiet
mounted=0
remove_package
matches "$target" "$fresh_id"
"$executable" --voxplane-update-check "$stage/health.json" >> "$stage/startup.log" 2>&1 &
newpid=$!
attempt=0
while :; do
    kill -0 "$newpid" 2>/dev/null || exit 1
    if [ -f "$stage/ready" ] && [ "$(cat "$stage/ready")" = "$token" ]; then break; fi
    attempt=$((attempt + 1))
    [ "$attempt" -lt "$health_timeout" ] || exit 1
    sleep 1
done
matches "$target" "$fresh_id"
printf 'success' > "$stage/result"
trap - EXIT
if unchanged "$backup"; then /bin/rm -rf "$backup" || true; fi
'''


WINDOWS_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$backedUp = $false
$changed = $false
$freshOwned = $false
$packagePending = $true
$marked = $false
$receipt = '.voxplane-owner-' + $c.token
$exited = $false
$newProcess = $null
$result = Join-Path $c.stage 'result'
function Test-OriginalFile([string]$path) {
    $file = [System.IO.FileInfo]::new($path)
    $epoch = [DateTime]::new(1970, 1, 1)
    return ($file.Exists -and $file.Length -eq $c.target_size -and
        [string]($file.LastWriteTimeUtc.Ticks - $epoch.Ticks) -eq $c.target_mtime -and
        (Test-UpdateContent $path $c.target_digest))
}
function Test-InstallDirectory([string]$path) {
    $folder = [System.IO.DirectoryInfo]::new($path)
    return ($folder.Exists -and -not ($folder.Attributes -band [System.IO.FileAttributes]::ReparsePoint))
}
function Test-Receipt([string]$path) {
    return ((Test-InstallDirectory $path) -and [System.IO.File]::Exists((Join-Path $path $receipt)))
}
function Remove-Receipt([string]$path) {
    if (Test-Receipt $path) {
        Remove-Item -LiteralPath (Join-Path $path $receipt) -Force -ErrorAction SilentlyContinue
    }
}
function Get-UpdateDigest([string]$path) {
    # Do not depend on PowerShell module discovery inherited from another shell.
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = $null
    try {
        $stream = [System.IO.File]::OpenRead($path)
        return [System.BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally {
        if ($null -ne $stream) { $stream.Dispose() }
        $sha.Dispose()
    }
}
function Test-UpdateContent([string]$path, [string]$digest) {
    try {
        $file = [System.IO.FileInfo]::new($path)
        return ($file.Exists -and -not ($file.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -and
            (Get-UpdateDigest $path) -eq $digest)
    } catch { return $false }
}
$originalTree = $null
function Get-InstallFiles([string]$path) {
    # Include empty folders and file content. Never follow a link out of an install.
    $tree = [System.Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
    $pending = [System.Collections.Generic.Stack[System.IO.DirectoryInfo]]::new()
    $root = [System.IO.DirectoryInfo]::new($path)
    $pending.Push($root)
    while ($pending.Count) {
        $dir = $pending.Pop()
        if ($dir.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw 'Linked directory.' }
        foreach ($item in $dir.GetFileSystemInfos()) {
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw 'Linked file.' }
            $key = $item.FullName.Substring($root.FullName.Length + 1)
            if ($item -is [System.IO.DirectoryInfo]) {
                $tree.Add($key, 'directory')
                $pending.Push($item)
            } else {
                $tree.Add($key, (Get-UpdateDigest $item.FullName))
            }
        }
    }
    return ,$tree
}
function Test-OriginalTree([string]$path) {
    try {
        if ($null -eq $originalTree -or -not (Test-Receipt $path)) { return $false }
        $actual = Get-InstallFiles $path
        if ($actual.get_Count() -ne $originalTree.get_Count()) { return $false }
        foreach ($key in $originalTree.get_Keys()) {
            if (-not $actual.ContainsKey($key) -or $actual[$key] -ne $originalTree[$key]) { return $false }
        }
        return $true
    } catch { return $false }
}
function Test-Backup {
    if ($c.kind -eq 'windows_portable') { return (Test-OriginalFile $c.backup) }
    return ((Test-OriginalTree $c.backup) -and (Test-OriginalFile (Join-Path $c.backup 'VoxPlane.exe')))
}
function Clear-Backup {
    # Installation has succeeded. Cleanup failure must never trigger rollback.
    try {
        if (-not (Test-Backup)) { return }
        if ($c.kind -eq 'windows_portable') {
            [System.IO.File]::Delete($c.backup)
            return
        }
        # A file added after verification must survive even inside a subfolder.
        [string[]]$names = $originalTree.get_Keys()
        [Array]::Sort($names, [StringComparer]::Ordinal)
        [Array]::Reverse($names)
        foreach ($key in $names) {
            $item = Join-Path $c.backup $key
            if ($originalTree[$key] -eq 'directory') {
                [System.IO.Directory]::Delete($item, $false)
            } else {
                [System.IO.File]::Delete($item)
            }
        }
        [System.IO.Directory]::Delete($c.backup, $false)
    } catch { Write-Output 'Update succeeded. Could not finish removing the old installation.' }
}
try {
    $owner = Get-Process -Id $c.pid -ErrorAction SilentlyContinue
    if ($owner -and -not $owner.WaitForExit(120000)) { throw 'Application did not exit.' }
    $exited = $true
    $payload = $c.package
    if ($c.kind -eq 'windows_portable') {
        [System.IO.File]::Copy($c.package, $c.fresh)
        $freshOwned = $true
        $payload = $c.fresh
    }
    if (-not (Test-UpdateContent $payload $c.digest)) {
        throw 'Package checksum mismatch.'
    }
    if ($c.kind -eq 'windows_installer') {
        # Keep a full application backup before Inno updates its managed runtime.
        if (-not (Test-InstallDirectory $c.target) -or -not (Test-OriginalFile $c.executable) -or
            (Test-Path -LiteralPath $c.backup)) { throw 'Installation or backup path changed.' }
        # Inno updates in place. The unique file must survive in both copies.
        [System.IO.File]::Open((Join-Path $c.target $receipt), [System.IO.FileMode]::CreateNew).Dispose()
        $marked = $true
        $originalTree = Get-InstallFiles $c.target
        Copy-Item -LiteralPath $c.target -Destination $c.backup -Recurse -Force
        if (-not (Test-Backup) -or -not (Test-Receipt $c.target) -or
            -not (Test-OriginalFile $c.executable)) { throw 'Could not verify application backup.' }
        $backedUp = $true
        $args = @('/SILENT', '/SP-', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOCLOSEAPPLICATIONS', '/NORESTARTAPPLICATIONS',
            ('/DIR="' + $c.target + '"'), ('/LOG="' + (Join-Path $c.stage 'setup.log') + '"'))
        $changed = $true
        $setup = Start-Process -FilePath $c.package -ArgumentList $args -PassThru -Wait
        if ($setup.ExitCode -ne 0) { throw ('Installer failed: ' + $setup.ExitCode) }
        if (-not (Test-Receipt $c.target)) { throw 'Installation path changed.' }
        $executable = Join-Path $c.target 'VoxPlane.exe'
    } else {
        # File.Move fails if the destination is already occupied, including by a directory.
        # A one-file bootloader may outlive its Python child briefly.
        for ($retry = 0; ; $retry++) {
            if (-not (Test-OriginalFile $c.target)) { throw 'Portable application changed.' }
            try { [System.IO.File]::Move($c.target, $c.backup); break }
            catch { if ($retry -ge 30) { throw }; Start-Sleep -Seconds 1 }
        }
        $backedUp = $true
        if (-not (Test-OriginalFile $c.backup)) { throw 'Portable application changed.' }
        $candidateTime = [System.IO.File]::GetLastWriteTimeUtc($c.fresh)
        [System.IO.File]::Move($c.fresh, $c.target)
        $freshOwned = $false
        $changed = $true
        $executable = $c.target
    }
    if (Test-UpdateContent $c.package $c.digest) { Remove-Item -LiteralPath $c.package -Force }
    $packagePending = $false
    if (-not $marked -and -not (Test-UpdateContent $c.target $c.digest)) {
        throw 'Portable application changed before startup.'
    }
    $health = Join-Path $c.stage 'health.json'
    $newProcess = Start-Process -FilePath $executable -WorkingDirectory (Split-Path -Parent $executable) `
        -ArgumentList @('--voxplane-update-check', ('"' + $health + '"')) -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds($c.health_timeout)
    $ready = Join-Path $c.stage 'ready'
    while ($true) {
        $newProcess.Refresh()
        if ($newProcess.HasExited) { throw 'New application exited before confirming startup.' }
        if ((Test-Path -LiteralPath $ready) -and (Get-Content -LiteralPath $ready -Raw) -eq $c.token) { break }
        if ([DateTime]::UtcNow -ge $deadline) { throw 'New application did not confirm startup.' }
        Start-Sleep -Milliseconds 250
    }
    if ($marked -and -not (Test-Receipt $c.target)) { throw 'Installation path changed.' }
    if (-not $marked -and ([System.IO.File]::GetLastWriteTimeUtc($c.target) -ne $candidateTime -or
        -not (Test-UpdateContent $c.target $c.digest))) { throw 'Portable application changed during startup.' }
    Set-Content -LiteralPath $result -Value 'success' -Encoding ASCII
    if ($marked) { Remove-Receipt $c.target }
    Clear-Backup
} catch {
    $_ | Out-String | Write-Output
    if ($newProcess -and -not $newProcess.HasExited) {
        & "$env:SystemRoot/System32/taskkill.exe" /PID $newProcess.Id /T /F 2>&1 | Out-Null
        $null = $newProcess.WaitForExit(10000)
    }
    $restored = $true
    if ($backedUp) {
        try {
            if (-not (Test-Backup)) { throw 'Application backup changed.' }
            if ($c.kind -eq 'windows_portable') {
                # Claim the failed file before checking its contents. Never delete a new
                # occupant of the original path, even when the second rename failed.
                if ($changed -and [System.IO.File]::Exists($c.target)) {
                    [System.IO.File]::Move($c.target, $c.fresh)
                    try {
                        $freshOwned = ([System.IO.File]::GetLastWriteTimeUtc($c.fresh) -eq $candidateTime -and
                            (Get-UpdateDigest $c.fresh) -eq $c.digest)
                    } finally {
                        if (-not $freshOwned) { [System.IO.File]::Move($c.fresh, $c.target) }
                    }
                }
                [System.IO.File]::Move($c.backup, $c.target)
            } elseif ($changed) {
                if (Test-Path -LiteralPath $c.target) {
                    if (-not (Test-Receipt $c.target)) { throw 'Installation path occupied.' }
                    # Keep files added while setup was running. Directory.Move never
                    # merges into an occupied destination, even when it is empty.
                    [System.IO.Directory]::Move($c.target, $c.failed)
                    if (-not (Test-Receipt $c.failed)) {
                        [System.IO.Directory]::Move($c.failed, $c.target)
                        throw 'Installation directory changed.'
                    }
                    Remove-Receipt $c.failed
                }
                [System.IO.Directory]::Move($c.backup, $c.target)
            }
        } catch { $restored = $false; $_ | Out-String | Write-Output }
    }
    if ($freshOwned -and (Test-UpdateContent $c.fresh $c.digest)) {
        Remove-Item -LiteralPath $c.fresh -Force -ErrorAction SilentlyContinue
    }
    if ($packagePending -and (Test-UpdateContent $c.package $c.digest)) {
        Remove-Item -LiteralPath $c.package -Force -ErrorAction SilentlyContinue
    }
    Set-Content -LiteralPath $result -Value 'failed' -Encoding ASCII
    $old = if ($c.kind -eq 'windows_installer') { Join-Path $c.target 'VoxPlane.exe' } else { $c.target }
    if (-not $restored) {
        $old = if ($c.kind -eq 'windows_installer') { Join-Path $c.backup 'VoxPlane.exe' } else { $c.backup }
    }
    $canReopen = $exited -and (Test-OriginalFile $old)
    if ($marked) {
        $folder = Split-Path -Parent $old
        $canReopen = $canReopen -and (Test-OriginalTree $folder)
        if ($restored -or $canReopen) { Remove-Receipt $folder }
    }
    if ($canReopen) {
        Start-Process -FilePath $old -ErrorAction SilentlyContinue
    }
    exit 1
}
'''
