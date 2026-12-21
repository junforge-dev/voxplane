"""Pair source and precompiled Python startup in a fresh process and Qt profile.

The runner supplies two source trees, each with src/ and packages/. Warm
means compiled Python files only. The QML cache never crosses processes.
The second, instrumented pass accounts for module import time separately.
"""
from collections import Counter
from itertools import pairwise
from pathlib import Path
import argparse
import json
import math
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


def worker(root):
    import benchmark_startup

    root = root.resolve()
    paths = [root / 'src', *[root / 'packages' / f'isotome-{key}' / 'src'
                            for key in ('core', 'ai', 'pacs')]]
    assert all(path.is_dir() for path in paths)
    sys.path[:0] = list(map(str, paths))
    benchmark_startup.worker()
    # Check the effective sources after the timed section. A .pth at startup
    # must not cause the old arm to load code from the installed application.
    compiled = modules = size = 0
    seen = set()
    for name, module in list(sys.modules.items()):
        package = name.partition('.')[0]
        if package not in {'voxplane', 'isotome_core', 'isotome_ai', 'isotome_pacs'}:
            continue
        source = getattr(module, '__file__', None)
        if not source:
            continue
        assert Path(source).resolve().is_relative_to(root), name
        seen.add(package)
        if source.endswith('.py'):
            modules += 1
            compiled += Path(module.__cached__).is_file()
            size += Path(source).stat().st_size
    assert {'voxplane', 'isotome_core'} <= seen
    print(json.dumps(dict(python=sys.version.split()[0], modules=modules,
                          compiled=compiled, source_bytes=size)), flush=True)


def one(root, cache, *, write=False, trace=False):
    args = [sys.executable, '-I', '-X', 'pycache_prefix=' + str(cache)]
    if not write:
        args.append('-B')
    if trace:
        args += ['-X', 'importtime']
    # -I excludes the script directory along with user-site packages.
    runner = Path(__file__).resolve()
    execute = ('import sys, runpy; sys.path.insert(0, sys.argv[1]); '
               'sys.argv = sys.argv[2:]; runpy.run_path(sys.argv[0], run_name="__main__")')
    args += ['-c', execute, str(runner.parent), str(runner), '--worker', str(root)]
    with TemporaryDirectory(prefix='profile-') as temp:
        env = dict(os.environ, HOME=temp, CFFIXED_USER_HOME=temp, XDG_CONFIG_HOME=temp,
                   XDG_CACHE_HOME=temp, QML_DISK_CACHE_PATH=temp,
                   QT_QUICK_BACKEND='software', QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM='1')
        if sys.platform == 'darwin':
            screen = runner.parents[1] / 'qt-offscreen-desktop.json'
            env.update(QT_QPA_PLATFORM=f'offscreen:configfile={screen}', VOXPLANE_TEST_SCREEN='T27qs-20')
        elif sys.platform == 'win32':
            env.update(QT_QPA_PLATFORM='windows', USERPROFILE=temp)
        result = subprocess.run(args, capture_output=True, text=True, env=env, timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr[-2000:])
        stats, source = map(json.loads, result.stdout.splitlines()[-2:])
        assert stats['graphics_api'] == 'Software'
        assert not stats['vtk_loaded'] and not stats['highdicom_loaded']
        assert 0 < stats['imports_s'] < stats['first_frame_s'] < math.inf
        if trace:
            modules = Counter()
            for line in result.stderr.splitlines():
                match = re.match(r'import time:\s+(\d+)\s*\|\s*\d+\s*\|\s*(\S+)$', line)
                if match:
                    modules[match[2]] += int(match[1])
            assert 'voxplane.ui.app_controller' in modules and 'PySide6.QtQml' in modules
            stats['self_us'] = modules
        return stats | source


def collect(legacy, current, output, rounds):
    assert rounds > 0 and rounds % 4 == 0
    builds = {'legacy': legacy, 'current': current}
    arms = [(build, mode) for build in builds for mode in ('source', 'compiled')]
    with TemporaryDirectory(prefix='vp-') as temp, output.open('x', encoding='utf-8') as stream:
        selected = {arm: Path(temp) / str(i) for i, arm in enumerate(arms)}
        for arm in arms:
            name, mode = arm
            if mode == 'compiled':
                stats = one(builds[name], selected[arm], write=True)
                assert stats['compiled'] == stats['modules'] > 0, stats
        for trace in (False, True):
            # Each arm occupies each position and follows every other arm
            # equally often. Reverse order in the separate profiling pass.
            transitions = Counter()
            for i in range(rounds):
                offset = (3 - i if trace else i) % 4
                order = [arms[(offset + j) % 4] for j in (0, 1, 3, 2)]
                transitions.update(pairwise(order))
                for position, arm in enumerate(order, start=1):
                    name, mode = arm
                    stats = one(builds[name], selected[arm], trace=trace)
                    assert stats['compiled'] == (stats['modules'] if mode == 'compiled' else 0)
                    row = dict(trace=trace, pair=i+1, position=position, build=name, cache=mode)
                    print(json.dumps(row | stats), file=stream, flush=True)
                print('trace', trace, 'group', i+1, flush=True)
            assert len(transitions) == 12 and set(transitions.values()) == {rounds // 4}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', type=Path)
    parser.add_argument('--legacy', type=Path)
    parser.add_argument('--current', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--rounds', type=int, default=8)
    settings = parser.parse_args()
    if not __debug__:
        parser.error('Use an interpreter with assertions enabled')
    if settings.worker:
        worker(settings.worker)
    elif settings.legacy and settings.current and settings.output:
        collect(settings.legacy, settings.current, settings.output, settings.rounds)
    else:
        parser.error('Both builds and an output file are required')
