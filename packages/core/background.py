"""Work that goes on after the answer has been sent, such as asking AI.

A normal server just runs it in a thread. A hosted function is stopped soon after its answer, so its caller opens
`collected()` around a request and waits for what that request began.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterator, List, Sequence

_here = threading.local()
after_each: List[Callable[[], None]] = []  # run in the thread itself when its work ends, such as handing back a connection


def start(job: Callable[..., Any], args: Sequence[Any] = (), name: str = "") -> threading.Thread:
    def run() -> None:
        try:
            with collected() as more:
                job(*args)
            wait(more)
        finally:
            for tidy in after_each:
                tidy()

    thread = threading.Thread(target=run, name=name or None, daemon=True)
    began = getattr(_here, "began", None)
    if began is not None:
        began.append(thread)
    thread.start()
    return thread


@contextmanager
def collected() -> Iterator[List[threading.Thread]]:
    """The threads that this thread starts inside the block."""
    before, began = getattr(_here, "began", None), []
    _here.began = began
    try:
        yield began
    finally:
        _here.began = before


def wait(threads: List[threading.Thread]) -> None:
    for thread in threads:
        thread.join()
