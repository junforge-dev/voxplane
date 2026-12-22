"""Start one desktop task or report a local scheduling failure."""
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TypeVar

from voxplane.i18n import message


_T = TypeVar("_T")


def submit_job(pool: ThreadPoolExecutor, work: Callable[[], _T],
               done: Callable[[Future[_T]], None] | None = None) -> Future[_T] | None:
    """Notify the controller on both paths. Only an accepted job may run.

    ThreadPoolExecutor can queue work before Thread.start raises. Queue a
    receiver with no reference to the operation. Otherwise starting the
    next task can also write a file the user was told had failed.
    """
    ticket = Future()

    def run():
        action = ticket.result()
        if action is not None:
            return action()

    future = failure = None
    try:
        future = pool.submit(run)
    except (RuntimeError, OSError, MemoryError) as error:
        failure = MemoryError() if isinstance(error, MemoryError) else RuntimeError(message("errors.workerStart"))
    finally:
        ticket.set_result(work if future is not None else None)

    if done is not None:
        if failure is not None:
            rejected = Future()
            rejected.set_exception(failure)
            done(rejected)
        else:
            future.add_done_callback(done)
    return future
