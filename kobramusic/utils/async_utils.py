"""Async plumbing: executors, retries, debouncing and task lifetime management.

Two rules drive this module:

1. **Nothing blocking runs on the event loop.**  ``run_blocking`` is the single
   sanctioned bridge to synchronous libraries (yt-dlp, mutagen, sqlite3).
2. **Every task is owned.**  Fire-and-forget ``asyncio.create_task`` calls are
   a leading cause of silent failures, so tasks are registered in a
   :class:`TaskRegistry` that logs exceptions and cancels everything on
   shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import random
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, ParamSpec, TypeVar

from kobramusic.constants import (
    DEFAULT_NETWORK_TIMEOUT,
    DEFAULT_RETRY_ATTEMPTS,
    DEFAULT_RETRY_BASE_DELAY,
)
from kobramusic.errors import OperationCancelled, TimeoutErrorT
from kobramusic.utils.logging import get_logger

T = TypeVar("T")
P = ParamSpec("P")

_log = get_logger("utils.async")


# --------------------------------------------------------------------------- #
# Executors
# --------------------------------------------------------------------------- #
class ExecutorPool:
    """Named thread pools with lazy creation and orderly shutdown.

    Separate pools keep a long-running library scan from starving quick
    metadata look-ups, and let us cap concurrency per workload type.
    """

    def __init__(self) -> None:
        self._pools: dict[str, ThreadPoolExecutor] = {}
        self._defaults: dict[str, int] = {
            "io": 8,
            "network": 6,
            "metadata": 4,
            "download": 3,
            "cpu": 2,
        }
        self._closed = False

    def get(self, name: str = "io", *, max_workers: int | None = None) -> ThreadPoolExecutor:
        if self._closed:
            # A pool may be re-opened after shutdown (e.g. the test-suite runs
            # several independent `Services` lifecycles in one process); lazily
            # restart it rather than failing the caller.
            self._closed = False
        pool = self._pools.get(name)
        if pool is None:
            workers = max_workers or self._defaults.get(name, 4)
            pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"kobramusic-{name}")
            self._pools[name] = pool
            _log.debug("Created executor '%s' with %d workers", name, workers)
        return pool

    def configure(self, name: str, max_workers: int) -> None:
        """Set the worker count for a pool that has not been created yet."""
        self._defaults[name] = max(1, max_workers)

    def shutdown(self, *, wait: bool = False, cancel_futures: bool = True) -> None:
        """Close every pool.  A subsequent :meth:`get` re-opens a fresh pool."""
        self._closed = True
        for name, pool in self._pools.items():
            _log.debug("Shutting down executor '%s'", name)
            pool.shutdown(wait=wait, cancel_futures=cancel_futures)
        self._pools.clear()


#: Process-wide pool.  Injected explicitly wherever practical; the module-level
#: instance exists so utility functions have a sensible default.
_executor_pool = ExecutorPool()


def executor_pool() -> ExecutorPool:
    return _executor_pool


async def run_blocking(
    func: Callable[..., T],
    /,
    *args: Any,
    pool: str = "io",
    cancellable: bool = True,
    **kwargs: Any,
) -> T:
    """Execute a blocking callable in a worker thread.

    ``cancellable`` only controls whether the *await* is cancellable — the
    underlying thread cannot be killed, so long-running callables should poll a
    :class:`CancellationToken` themselves.
    """
    loop = asyncio.get_running_loop()
    call = functools.partial(func, *args, **kwargs)
    future = loop.run_in_executor(_executor_pool.get(pool), call)
    if cancellable:
        return await future
    return await asyncio.shield(future)


def blocking(pool: str = "io") -> Callable[[Callable[P, T]], Callable[P, Awaitable[T]]]:
    """Decorator turning a synchronous function into a coroutine function."""

    def decorator(func: Callable[P, T]) -> Callable[P, Awaitable[T]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
            return await run_blocking(func, *args, pool=pool, **kwargs)

        return wrapper

    return decorator


# --------------------------------------------------------------------------- #
# Cancellation
# --------------------------------------------------------------------------- #
class CancellationToken:
    """Cooperative cancellation flag readable from worker threads.

    ``asyncio`` cancellation does not reach code running inside a thread pool,
    so blocking workers (yt-dlp progress hooks, directory walks) check
    :meth:`cancelled` between units of work and raise via :meth:`raise_if_cancelled`.
    """

    __slots__ = ("_cancelled", "_reason", "_callbacks")

    def __init__(self) -> None:
        self._cancelled = False
        self._reason: str | None = None
        self._callbacks: list[Callable[[], None]] = []

    def cancel(self, reason: str | None = None) -> None:
        if self._cancelled:
            return
        self._cancelled = True
        self._reason = reason
        for callback in list(self._callbacks):
            with contextlib.suppress(Exception):
                callback()
        self._callbacks.clear()

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def reason(self) -> str | None:
        return self._reason

    def on_cancel(self, callback: Callable[[], None]) -> None:
        if self._cancelled:
            with contextlib.suppress(Exception):
                callback()
            return
        self._callbacks.append(callback)

    def raise_if_cancelled(self) -> None:
        if self._cancelled:
            raise OperationCancelled(self._reason or "Operation cancelled")

    def reset(self) -> None:
        self._cancelled = False
        self._reason = None
        self._callbacks.clear()


# --------------------------------------------------------------------------- #
# Timeouts and retries
# --------------------------------------------------------------------------- #
async def with_timeout(
    awaitable: Awaitable[T],
    timeout: float = DEFAULT_NETWORK_TIMEOUT,
    *,
    message: str | None = None,
) -> T:
    """Await ``awaitable`` and convert timeouts into :class:`TimeoutErrorT`."""
    try:
        async with asyncio.timeout(timeout):
            return await awaitable
    except TimeoutError as exc:
        raise TimeoutErrorT(
            message or f"Timed out after {timeout:.0f}s",
            hint="Check your network connection or increase the timeout in the config.",
            cause=exc,
        ) from exc


async def with_retry(
    factory: Callable[[], Awaitable[T]],
    *,
    attempts: int = DEFAULT_RETRY_ATTEMPTS,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
    max_delay: float = 12.0,
    retry_on: tuple[type[BaseException], ...] = (OSError, TimeoutErrorT),
    on_retry: Callable[[int, BaseException, float], None] | None = None,
    jitter: bool = True,
) -> T:
    """Retry ``factory()`` with exponential backoff and full jitter.

    ``factory`` is a *callable returning a fresh awaitable* because awaitables
    cannot be re-awaited after failing.
    """
    attempt = 0
    last_error: BaseException | None = None
    while attempt < attempts:
        attempt += 1
        try:
            return await factory()
        except asyncio.CancelledError:
            raise
        except retry_on as exc:
            last_error = exc
            if attempt >= attempts:
                break
            delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
            if jitter:
                delay = random.uniform(delay * 0.5, delay)
            _log.debug(
                "Retry %d/%d after %.2fs due to %s", attempt, attempts, delay, exc.__class__.__name__
            )
            if on_retry is not None:
                with contextlib.suppress(Exception):
                    on_retry(attempt, exc, delay)
            await asyncio.sleep(delay)
    assert last_error is not None
    raise last_error


# --------------------------------------------------------------------------- #
# Debouncing / throttling
# --------------------------------------------------------------------------- #
class Debouncer:
    """Collapse rapid calls into a single deferred execution.

    Used by the search box: every keystroke calls :meth:`trigger`, but the
    expensive query only runs once the user pauses for ``delay`` seconds.  The
    previously scheduled call is cancelled, never queued.
    """

    def __init__(
        self,
        delay: float,
        callback: Callable[..., Coroutine[Any, Any, Any]],
        *,
        name: str = "debounce",
    ) -> None:
        self._delay = delay
        self._callback = callback
        self._task: asyncio.Task[Any] | None = None
        self._name = name

    @property
    def pending(self) -> bool:
        return self._task is not None and not self._task.done()

    def trigger(self, *args: Any, **kwargs: Any) -> None:
        self.cancel()
        self._task = asyncio.create_task(self._run(*args, **kwargs), name=self._name)

    async def _run(self, *args: Any, **kwargs: Any) -> None:
        try:
            await asyncio.sleep(self._delay)
            await self._callback(*args, **kwargs)
        except asyncio.CancelledError:
            raise
        except Exception:
            _log.exception("Debounced callback '%s' failed", self._name)

    async def flush(self, *args: Any, **kwargs: Any) -> None:
        """Cancel any pending run and execute immediately."""
        self.cancel()
        await self._callback(*args, **kwargs)

    def cancel(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None


class Throttle:
    """Rate-limit a callable to at most one execution per ``interval``."""

    def __init__(self, interval: float) -> None:
        self._interval = interval
        self._last = 0.0

    def ready(self) -> bool:
        now = time.monotonic()
        if now - self._last >= self._interval:
            self._last = now
            return True
        return False

    def reset(self) -> None:
        self._last = 0.0


class AsyncRateLimiter:
    """Token-bucket limiter protecting providers from bursts of requests."""

    def __init__(self, rate: float, burst: int = 1) -> None:
        self._rate = max(rate, 0.001)
        self._capacity = max(burst, 1)
        self._tokens = float(self._capacity)
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self._updated
                self._updated = now
                self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                await asyncio.sleep((1 - self._tokens) / self._rate)


# --------------------------------------------------------------------------- #
# Task ownership
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class _TrackedTask:
    task: asyncio.Task[Any]
    name: str
    created: float


class TaskRegistry:
    """Owns background tasks, logs their failures and cancels them on shutdown.

    Named tasks are *singletons*: spawning ``"library-scan"`` twice cancels the
    first one, which is exactly the semantics services want for
    restartable jobs.
    """

    def __init__(self, name: str = "registry") -> None:
        self._name = name
        self._tasks: dict[str, _TrackedTask] = {}
        self._anonymous: set[asyncio.Task[Any]] = set()
        self._closed = False

    def spawn(
        self,
        coro: Coroutine[Any, Any, Any],
        *,
        name: str | None = None,
        replace: bool = True,
    ) -> asyncio.Task[Any]:
        if self._closed:
            coro.close()
            raise RuntimeError(f"TaskRegistry '{self._name}' is closed")

        if name and replace:
            self.cancel(name)

        task = asyncio.create_task(coro, name=name or f"{self._name}-anon")
        if name:
            self._tasks[name] = _TrackedTask(task=task, name=name, created=time.monotonic())
        else:
            self._anonymous.add(task)
        task.add_done_callback(functools.partial(self._on_done, name))
        return task

    def _on_done(self, name: str | None, task: asyncio.Task[Any]) -> None:
        if name:
            tracked = self._tasks.get(name)
            if tracked is not None and tracked.task is task:
                self._tasks.pop(name, None)
        else:
            self._anonymous.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            _log.error(
                "Background task '%s' failed: %s",
                name or task.get_name(),
                error,
                exc_info=error,
            )

    def cancel(self, name: str) -> bool:
        tracked = self._tasks.pop(name, None)
        if tracked is None:
            return False
        if not tracked.task.done():
            tracked.task.cancel()
        return True

    def is_running(self, name: str) -> bool:
        tracked = self._tasks.get(name)
        return tracked is not None and not tracked.task.done()

    def running_names(self) -> tuple[str, ...]:
        return tuple(n for n, t in self._tasks.items() if not t.task.done())

    def __len__(self) -> int:
        return len(self._tasks) + len(self._anonymous)

    async def shutdown(self, timeout: float = 5.0) -> None:
        """Cancel every task and wait (briefly) for them to unwind."""
        self._closed = True
        pending = [t.task for t in self._tasks.values()] + list(self._anonymous)
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(timeout):
                    await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()
        self._anonymous.clear()


# --------------------------------------------------------------------------- #
# Concurrency helpers
# --------------------------------------------------------------------------- #
async def gather_limited(
    factories: Sequence[Callable[[], Awaitable[T]]],
    *,
    limit: int = 8,
    return_exceptions: bool = True,
) -> list[T | BaseException]:
    """Run awaitable factories with a bounded concurrency level."""
    semaphore = asyncio.Semaphore(max(1, limit))

    async def _runner(factory: Callable[[], Awaitable[T]]) -> T:
        async with semaphore:
            return await factory()

    return await asyncio.gather(
        *(_runner(factory) for factory in factories), return_exceptions=return_exceptions
    )


async def first_completed(awaitables: Iterable[Awaitable[T]]) -> T:
    """Return the first successful result, cancelling the rest."""
    tasks = [asyncio.ensure_future(a) for a in awaitables]
    if not tasks:
        raise ValueError("first_completed() requires at least one awaitable")
    try:
        while tasks:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task.cancelled():
                    continue
                if task.exception() is None:
                    return task.result()
            tasks = list(pending)
        raise RuntimeError("All candidates failed")
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()


@contextlib.asynccontextmanager
async def suppress_cancellation() -> Any:
    """Context manager that swallows ``CancelledError`` during teardown."""
    try:
        yield
    except asyncio.CancelledError:
        _log.debug("Cancellation suppressed during teardown")


async def sleep_until(deadline: float) -> None:
    """Sleep until ``deadline`` (a ``time.monotonic()`` value)."""
    remaining = deadline - time.monotonic()
    if remaining > 0:
        await asyncio.sleep(remaining)
