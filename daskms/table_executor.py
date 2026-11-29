# -*- coding: utf-8 -*-

import logging
import os
from pathlib import Path
from threading import Lock
import weakref

import concurrent.futures as cf

from daskms.utils import table_path_split

log = logging.getLogger(__name__)

_executor_cache = weakref.WeakValueDictionary()
_executor_lock = Lock()


STANDARD_EXECUTOR = "__standard_executor__"


class ExecutorMetaClass(type):
    """https://en.wikipedia.org/wiki/Multiton_pattern"""

    def __call__(cls, key=STANDARD_EXECUTOR):
        try:
            return _executor_cache[key]
        except KeyError:
            pass

        with _executor_lock:
            try:
                return _executor_cache[key]
            except KeyError:
                instance = type.__call__(cls, key)
                _executor_cache[key] = instance
                return instance


class Executor(object, metaclass=ExecutorMetaClass):
    def __init__(self, key=STANDARD_EXECUTOR):
        # I/O threads for this table.  Every getcol and putcol of the table
        # runs here (reads.py's getter_wrapper, writes.py's putter_wrapper),
        # so a single thread serialises a whole run's I/O: dask's worker
        # threads all park in Future.result() behind it, and a large MS is
        # read at one thread's rate whatever --workers says (measured 0.37
        # GB/s cold against a 7 GB/s disk; tmolteno/dask-ms#2).
        #
        # DASKMS_IO_THREADS raises it -- read at construction, not import, so
        # a caller may set it before the first table opens.  Default 1 keeps
        # the historical behaviour; 4 measured 2.0x end-to-end on a 534 GB
        # flag-and-average pass with bit-identical output, and memory scales
        # with the chunks in flight, so the caller sizes it against its
        # budget rather than its core count.
        nthreads = 1
        try:
            nthreads = max(1, int(os.environ.get("DASKMS_IO_THREADS", "1")))
        except ValueError:
            log.warning(
                "DASKMS_IO_THREADS=%r is not an integer; using 1",
                os.environ.get("DASKMS_IO_THREADS"),
            )
        self.impl = impl = cf.ThreadPoolExecutor(nthreads)
        self.key = key

        # Register a finaliser shutting down the
        # ThreadPoolExecutor on garbage collection
        weakref.finalize(self, impl.shutdown, wait=True)

    def __reduce__(self):
        return (Executor, (self.key,))

    def __repr__(self):
        return f"Executor({self.key})"

    __str__ = __repr__


def executor_key(table_name):
    """
    Product an executor key from table_name
    """

    # Remove any path separators
    root, table_name, subtable = table_path_split(table_name)
    return str(Path(root, table_name))
