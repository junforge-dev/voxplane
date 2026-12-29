"""Detached installers. They wait for the app to exit before touching its files.

Only local, generated scripts run; release notes and downloaded scripts never run.
The package is checked again in the helper to cover the exit/install interval.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import uuid

from voxplane.core.app_updates import Installation, Release, windows_installation


def prepare_installer(installation: Installation, release: Release, package: Path,
                      digest: str, *, pid: int | None = None) -> list[str]:
    target = installation.target
    if target is None or not target.exists() or target.is_symlink():
        raise OSError("Application installation is unavailable")
    if installation.kind == "windows_portable":
        # The helper runs from the log directory, not necessarily this process's cwd.
        if package.is_symlink() or not package.is_file():
            raise OSError("Invalid portable update package")
        target = target.resolve(strict=True)
        package = package.resolve(strict=True)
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
    if installation.kind == "windows_portable":
        if windows_installation(target).kind != installation.kind or target.samefile(package):
            raise OSError("Invalid portable application or update path")
        old = target.stat()
        # Compare 100 ns Windows timestamps without passing a large number through JSON.
        values.update(target_size=old.st_size, target_mtime=str(old.st_mtime_ns // 100))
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
            return subprocess.Popen(command, stdout=output, stderr=output, **kwargs)
    finally:
        if restore_dll:
            restore_dll()


def restart_current_application():
    """Last-resort recovery when the helper itself could not be launched."""
    import logging
    try:
        executable = Path(sys.executable).resolve()
        if sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", "-n", str(executable.parent.parent.parent)],
                             start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif sys.platform == "win32":
            subprocess.Popen([str(executable)], env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
                             close_fds=True, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    except OSError:
        logging.getLogger(__name__).exception("Could not reopen original application")


MAC_SCRIPT = r'''
set -eu
mount="$stage/mount"
moved=0
installed=0
exited=0
newpid=""
finish() {
    code=$?
    trap - EXIT
    if [ -d "$mount" ]; then /usr/bin/hdiutil detach "$mount" -quiet || true; fi
    if [ "$code" -ne 0 ]; then
        if [ -n "$newpid" ] && kill -0 "$newpid" 2>/dev/null; then
            kill "$newpid" 2>/dev/null || true
            sleep 1
            kill -9 "$newpid" 2>/dev/null || true
            wait "$newpid" 2>/dev/null || true
        fi
        relaunch="$target"
        if [ "$moved" -eq 1 ] && [ -d "$backup" ]; then
            if [ "$installed" -eq 1 ]; then /bin/rm -rf "$target" || true; fi
            if ! /bin/mv "$backup" "$target"; then relaunch="$backup"; fi
        fi
        /bin/rm -rf "$fresh" || true
        /bin/rm -f "$package" || true
        printf 'failed' > "$stage/result"
        if [ "$exited" -eq 1 ]; then /usr/bin/open -n "$relaunch" || true; fi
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
actual=$(/usr/bin/shasum -a 256 "$package")
[ "${actual%% *}" = "$digest" ]
/bin/mkdir "$mount"
/usr/bin/hdiutil attach "$package" -readonly -nobrowse -noautoopen -mountpoint "$mount" -quiet
source="$mount/VoxPlane.app"
[ -d "$source" ] && [ ! -L "$source" ]
[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$source/Contents/Info.plist")" = 'com.junliu.voxplane' ]
[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$source/Contents/Info.plist")" = "$version" ]
/usr/bin/codesign --verify --deep --strict "$source"
# Copy and verify on the destination filesystem before the two renames.
/usr/bin/ditto "$source" "$fresh"
/usr/bin/codesign --verify --deep --strict "$fresh"
/bin/mv "$target" "$backup"
moved=1
/bin/mv "$fresh" "$target"
installed=1
/usr/bin/hdiutil detach "$mount" -quiet
/bin/rm -f "$package"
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
printf 'success' > "$stage/result"
trap - EXIT
/bin/rm -rf "$backup" || true
'''


WINDOWS_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$backedUp = $false
$changed = $false
$freshOwned = $false
$exited = $false
$newProcess = $null
$result = Join-Path $c.stage 'result'
function Test-OriginalPortable([string]$path) {
    $file = [System.IO.FileInfo]::new($path)
    $epoch = [DateTime]::new(1970, 1, 1)
    return ($file.Exists -and $file.Length -eq $c.target_size -and
        [string]($file.LastWriteTimeUtc.Ticks - $epoch.Ticks) -eq $c.target_mtime)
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
    if ((Get-UpdateDigest $payload) -ne $c.digest) {
        throw 'Package checksum mismatch.'
    }
    if ($c.kind -eq 'windows_installer') {
        # Keep a full application backup before Inno updates its managed runtime.
        Copy-Item -LiteralPath $c.target -Destination $c.backup -Recurse
        $backedUp = $true
        $args = @('/SILENT', '/SP-', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOCLOSEAPPLICATIONS', '/NORESTARTAPPLICATIONS',
            ('/DIR="' + $c.target + '"'), ('/LOG="' + (Join-Path $c.stage 'setup.log') + '"'))
        $changed = $true
        $setup = Start-Process -FilePath $c.package -ArgumentList $args -PassThru -Wait
        if ($setup.ExitCode -ne 0) { throw ('Installer failed: ' + $setup.ExitCode) }
        $executable = Join-Path $c.target 'VoxPlane.exe'
    } else {
        # File.Move fails if the destination is already occupied, including by a directory.
        # A one-file bootloader may outlive its Python child briefly.
        for ($retry = 0; ; $retry++) {
            if (-not (Test-OriginalPortable $c.target)) { throw 'Portable application changed.' }
            try { [System.IO.File]::Move($c.target, $c.backup); break }
            catch { if ($retry -ge 30) { throw }; Start-Sleep -Seconds 1 }
        }
        $backedUp = $true
        if (-not (Test-OriginalPortable $c.backup)) { throw 'Portable application changed.' }
        $candidateTime = [System.IO.File]::GetLastWriteTimeUtc($c.fresh)
        [System.IO.File]::Move($c.fresh, $c.target)
        $freshOwned = $false
        $changed = $true
        $executable = $c.target
    }
    Remove-Item -LiteralPath $c.package -Force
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
    Set-Content -LiteralPath $result -Value 'success' -Encoding ASCII
    Remove-Item -LiteralPath $c.backup -Recurse:($c.kind -eq 'windows_installer') -Force -ErrorAction SilentlyContinue
} catch {
    $_ | Out-String | Write-Output
    if ($newProcess -and -not $newProcess.HasExited) {
        & "$env:SystemRoot/System32/taskkill.exe" /PID $newProcess.Id /T /F 2>&1 | Out-Null
        $null = $newProcess.WaitForExit(10000)
    }
    $restored = $true
    if ($backedUp) {
        try {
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
                if (Test-Path -LiteralPath $c.target) { Remove-Item -LiteralPath $c.target -Recurse -Force }
                Move-Item -LiteralPath $c.backup -Destination $c.target
            }
        } catch { $restored = $false; $_ | Out-String | Write-Output }
    }
    if ($freshOwned) { Remove-Item -LiteralPath $c.fresh -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $c.package -Force -ErrorAction SilentlyContinue
    Set-Content -LiteralPath $result -Value 'failed' -Encoding ASCII
    $old = if ($c.kind -eq 'windows_installer') { Join-Path $c.target 'VoxPlane.exe' } else { $c.target }
    if (-not $restored) {
        $old = if ($c.kind -eq 'windows_installer') { Join-Path $c.backup 'VoxPlane.exe' } else { $c.backup }
    }
    if ($exited -and ($c.kind -ne 'windows_portable' -or (Test-OriginalPortable $old))) {
        Start-Process -FilePath $old -ErrorAction SilentlyContinue
    }
    exit 1
}
'''
