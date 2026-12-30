"""Runs independent scenarios on several cores without fighting over them."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from typing import TypeVar

In = TypeVar("In")
Out = TypeVar("Out")


def run_all(work: Callable[[In], Out], items: Sequence[In]) -> list[Out]:
    """Like map, in order, on all cores but two. One numeric thread per worker."""
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    workers = max(1, (os.cpu_count() or 2) - 2)
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(work, items, chunksize=4))
