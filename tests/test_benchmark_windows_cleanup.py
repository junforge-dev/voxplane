"""Verify that an experimental attribute releaser owns just the handles it receives."""
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("defer", [False, True])
def test_one_close_per_descriptor_and_drain_on_failure(monkeypatch, defer):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / 'manual'))
    from benchmark_windows_cleanup import schedule_closes

    thread = get_ident()
    original = SimpleNamespace(name='nt', O_RDONLY=0)
    module = SimpleNamespace(os=original)
    held, release = Event(), Event()
    closed = []

    def close(fd):
        if defer and fd == 10:
            held.set()
            assert release.wait(2)
        closed.append((fd, get_ident()))

    original.close = close
    with pytest.raises(ValueError, match="abandoned test"):
        with schedule_closes(module, defer) as results:
            assert module.os.name == 'nt' and module.os.O_RDONLY == 0
            module.os.close(10)
            if defer:
                assert held.wait(2)
                assert not closed
                release.set()
            for fd in range(11, 80):
                module.os.close(fd)
            raise ValueError("abandoned test")
    assert module.os is original
    assert [fd for fd, _ in closed] == list(range(10, 80))
    assert all((worker != thread) == defer for _, worker in closed)
    assert len(results) == len(closed)
    assert all(r['close_ms'] >= 0 and r['queued_ms'] >= 0 for r in results)
    assert not any('fd' in r for r in results)


def test_cleanup_error_surfaces_after_other_descriptors_close(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / 'manual'))
    from benchmark_windows_cleanup import schedule_closes

    closed = []

    def close(fd):
        closed.append(fd)
        if fd == 4:
            raise OSError('close failed')

    original = SimpleNamespace(close=close)
    module = SimpleNamespace(os=original)
    with pytest.raises(OSError, match='close failed'):
        with schedule_closes(module, True):
            module.os.close(4)
            module.os.close(6)
    assert closed == [4, 6]
    assert module.os is original


@pytest.mark.parametrize("defer", [False, True])
def test_attribute_probe_preserves_synchronous_check_and_restores_os(monkeypatch, tmp_path, defer):
    import sys
    monkeypatch.syspath_prepend(str(Path(__file__).parent / 'manual'))
    from benchmark_windows_cleanup import schedule_closes
    from benchmark_image_phases import profile_sources
    from isotome_core import source_identity

    closed = []
    api = SimpleNamespace(CreateFile=lambda *a: 14, CloseHandle=closed.append, OPEN_EXISTING=3, NULL=0)
    runtime = SimpleNamespace(open_osfhandle=lambda *_: 17)
    handles = SimpleNamespace(name="nt", fstat=lambda fd: fd + 16, close=closed.append, O_RDONLY=0)
    monkeypatch.setitem(sys.modules, "_winapi", api)
    monkeypatch.setitem(sys.modules, "msvcrt", runtime)
    monkeypatch.setattr(source_identity, "os", handles)
    events = []
    with schedule_closes(source_identity, defer) as results:
        with profile_sources(timeline=events) as snapshot:
            for _ in range(2):
                assert source_identity._windows_path_stat(tmp_path / 'anonymous.dcm') == 33
            calls = snapshot()
    assert closed == [17, 17] and len(results) == 2
    assert source_identity.os is handles
    for name in ["attribute_stat", "attribute_open", "attribute_adopt", "attribute_fstat", "attribute_close"]:
        assert calls[name]['calls'] == 2
    assert len(events) == 10
