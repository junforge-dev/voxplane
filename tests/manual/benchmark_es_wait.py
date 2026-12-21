"""Isolated ES import diagnostic. Only sample the synthetic test process."""
from pathlib import Path
import sys
from threading import Event, Thread, get_ident
from time import perf_counter


def observe_main_thread():
    ui = get_ident()
    done = Event()
    samples = []

    def collect():
        while not done.wait(.008):
            frame = sys._current_frames()[ui]
            moment = perf_counter()
            stack = []
            while frame is not None:
                module = frame.f_globals.get("__name__", "")
                if module.startswith(("voxplane.", "isotome_", "benchmark_")):
                    code = frame.f_code
                    stack.append(f"{Path(code.co_filename).name}:{code.co_name}:{frame.f_lineno}")
                    if len(stack) >= 6:
                        break
                frame = frame.f_back
            del frame
            samples.append((moment, stack))

    watcher = Thread(target=collect, daemon=True)
    watcher.start()

    def finish(start, end, ticks):
        done.set()
        watcher.join(timeout=1)
        assert not watcher.is_alive()
        ms = lambda when: round(1000 * (when - start), 3)
        return dict(ticks=[ms(t) for t in ticks if start <= t < end] + [ms(end)],
                    samples=[(ms(t), chain) for t, chain in samples if start <= t < end])
    return finish
