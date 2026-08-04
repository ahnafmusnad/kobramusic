"""The event bus implementation.

Design notes
------------
* **Type-keyed dispatch.**  Subscribers register against an event *class*;
  dispatch walks the MRO so subscribing to :class:`Event` yields everything.
* **Sync and async handlers.**  Synchronous handlers run inline (they must be
  fast — typically a reactive assignment in a Textual widget); coroutine
  handlers are scheduled on the loop the bus was created on.
* **Isolation.**  A failing handler is logged and never prevents the remaining
  handlers from running, nor propagates back into the publisher.
* **Thread safety.**  :meth:`EventBus.publish_threadsafe` lets libmpv's callback
  threads emit events without touching the loop directly.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import weakref
from collections import defaultdict, deque
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, TypeVar

from kobramusic.events.types import Event
from kobramusic.utils.logging import get_logger

_log = get_logger("events.bus")

E = TypeVar("E", bound=Event)

Handler = Callable[[Any], None] | Callable[[Any], Coroutine[Any, Any, None]]


@dataclass(slots=True)
class Subscription:
    """Handle returned by :meth:`EventBus.subscribe`.

    Keeping the handle alive is optional: the bus stores weak references to
    bound methods so widgets that get removed from the DOM unsubscribe
    automatically.
    """

    event_type: type[Event]
    handler_id: int
    _bus: weakref.ReferenceType[EventBus]
    active: bool = True

    def unsubscribe(self) -> None:
        if not self.active:
            return
        bus = self._bus()
        if bus is not None:
            bus._remove(self.event_type, self.handler_id)
        self.active = False

    def __enter__(self) -> Subscription:
        return self

    def __exit__(self, *exc: object) -> None:
        self.unsubscribe()


@dataclass(slots=True)
class _Registration:
    handler_id: int
    callback: Callable[..., Any] | None
    weak_ref: weakref.WeakMethod[Any] | None
    is_async: bool
    once: bool
    priority: int
    predicate: Callable[[Any], bool] | None

    def resolve(self) -> Callable[..., Any] | None:
        if self.weak_ref is not None:
            return self.weak_ref()
        return self.callback


class EventBus:
    """Asynchronous publish/subscribe hub."""

    def __init__(self, *, history_size: int = 200, name: str = "bus") -> None:
        self._handlers: dict[type[Event], list[_Registration]] = defaultdict(list)
        self._next_id = 1
        self._lock = threading.RLock()
        self._history: deque[Event] = deque(maxlen=history_size)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._name = name
        self._pending: set[asyncio.Task[Any]] = set()
        self._paused = False
        self._muted_types: set[type[Event]] = set()
        self._published_count = 0

    # ------------------------------------------------------------- lifecycle --
    def bind_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        """Remember the loop used for ``publish_threadsafe`` and async handlers."""
        self._loop = loop or asyncio.get_event_loop()

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        return self._loop

    @property
    def published_count(self) -> int:
        return self._published_count

    # ----------------------------------------------------------- subscription --
    def subscribe(
        self,
        event_type: type[E],
        handler: Callable[[E], Any],
        *,
        once: bool = False,
        priority: int = 0,
        weak: bool = True,
        predicate: Callable[[E], bool] | None = None,
    ) -> Subscription:
        """Register ``handler`` for ``event_type`` and its subclasses.

        Parameters
        ----------
        once:
            Automatically unsubscribe after the first delivery.
        priority:
            Higher values run first.  Used sparingly — mostly so the queue
            manager reacts to ``PlaybackFinished`` before the UI does.
        weak:
            Store a weak reference for bound methods so that destroyed widgets
            do not keep the bus alive.  Lambdas and closures are always stored
            strongly because a weak reference would die immediately.
        predicate:
            Optional filter evaluated before invoking the handler.
        """
        is_async = inspect.iscoroutinefunction(handler)
        weak_ref: weakref.WeakMethod[Any] | None = None
        strong: Callable[..., Any] | None = handler

        if weak and inspect.ismethod(handler):
            weak_ref = weakref.WeakMethod(handler)
            strong = None

        with self._lock:
            handler_id = self._next_id
            self._next_id += 1
            registration = _Registration(
                handler_id=handler_id,
                callback=strong,
                weak_ref=weak_ref,
                is_async=is_async,
                once=once,
                priority=priority,
                predicate=predicate,  # type: ignore[arg-type]
            )
            bucket = self._handlers[event_type]
            bucket.append(registration)
            bucket.sort(key=lambda reg: -reg.priority)

        return Subscription(
            event_type=event_type, handler_id=handler_id, _bus=weakref.ref(self)
        )

    def subscribe_many(
        self,
        event_types: tuple[type[Event], ...],
        handler: Callable[[Any], Any],
        **kwargs: Any,
    ) -> list[Subscription]:
        return [self.subscribe(event_type, handler, **kwargs) for event_type in event_types]

    def _remove(self, event_type: type[Event], handler_id: int) -> None:
        with self._lock:
            bucket = self._handlers.get(event_type)
            if not bucket:
                return
            self._handlers[event_type] = [r for r in bucket if r.handler_id != handler_id]
            if not self._handlers[event_type]:
                self._handlers.pop(event_type, None)

    def unsubscribe_all(self, event_type: type[Event] | None = None) -> None:
        with self._lock:
            if event_type is None:
                self._handlers.clear()
            else:
                self._handlers.pop(event_type, None)

    def handler_count(self, event_type: type[Event] | None = None) -> int:
        with self._lock:
            if event_type is not None:
                return len(self._handlers.get(event_type, ()))
            return sum(len(bucket) for bucket in self._handlers.values())

    # -------------------------------------------------------------- publishing --
    def publish(self, event: Event) -> None:
        """Deliver ``event`` to all matching handlers.

        Safe to call from the event loop thread.  Synchronous handlers execute
        immediately; coroutine handlers are scheduled as tasks.
        """
        if self._paused or type(event) in self._muted_types:
            return

        self._history.append(event)
        self._published_count += 1

        for registration, event_type in self._matching(type(event)):
            callback = registration.resolve()
            if callback is None:  # weak referent collected
                self._remove(event_type, registration.handler_id)
                continue
            if registration.predicate is not None:
                try:
                    if not registration.predicate(event):
                        continue
                except Exception:
                    _log.exception("Event predicate failed for %s", event.name)
                    continue
            if registration.once:
                self._remove(event_type, registration.handler_id)
            self._invoke(callback, registration.is_async, event)

    def _matching(self, event_class: type[Event]) -> list[tuple[_Registration, type[Event]]]:
        matches: list[tuple[_Registration, type[Event]]] = []
        with self._lock:
            for klass in event_class.__mro__:
                if not (isinstance(klass, type) and issubclass(klass, Event)):
                    continue
                bucket = self._handlers.get(klass)  # type: ignore[arg-type]
                if bucket:
                    matches.extend((registration, klass) for registration in bucket)
        matches.sort(key=lambda pair: -pair[0].priority)
        return matches

    def _invoke(self, callback: Callable[..., Any], is_async: bool, event: Event) -> None:
        if is_async:
            loop = self._loop or _current_loop()
            if loop is None or loop.is_closed():
                _log.warning("Dropping async handler for %s: no running loop", event.name)
                return
            coro = callback(event)
            if loop.is_running():
                task = loop.create_task(coro)
            else:  # pragma: no cover - only during shutdown races
                task = asyncio.ensure_future(coro, loop=loop)
            self._pending.add(task)
            task.add_done_callback(self._on_task_done)
            return
        try:
            callback(event)
        except Exception:
            _log.exception("Handler for %s raised", event.name)

    def _on_task_done(self, task: asyncio.Task[Any]) -> None:
        self._pending.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            _log.error("Async event handler failed: %s", error, exc_info=error)

    def publish_threadsafe(self, event: Event) -> None:
        """Publish from a non-loop thread (libmpv callbacks, download workers)."""
        loop = self._loop
        if loop is None or loop.is_closed():
            _log.debug("publish_threadsafe dropped %s: no loop bound", event.name)
            return
        try:
            loop.call_soon_threadsafe(self.publish, event)
        except RuntimeError:  # loop shutting down
            _log.debug("publish_threadsafe dropped %s: loop closing", event.name)

    async def publish_and_wait(self, event: Event) -> None:
        """Publish and await completion of all async handlers.

        Only used during shutdown, where ordering matters (persist queue before
        closing the database).
        """
        before = set(self._pending)
        self.publish(event)
        new_tasks = self._pending - before
        if new_tasks:
            await asyncio.gather(*new_tasks, return_exceptions=True)

    async def wait_for(
        self,
        event_type: type[E],
        *,
        timeout: float | None = None,
        predicate: Callable[[E], bool] | None = None,
    ) -> E:
        """Await the next matching event (used in tests and startup sequencing)."""
        loop = self._loop or asyncio.get_running_loop()
        future: asyncio.Future[E] = loop.create_future()

        def _on_event(event: E) -> None:
            if not future.done():
                future.set_result(event)

        subscription = self.subscribe(
            event_type, _on_event, once=True, weak=False, predicate=predicate
        )
        try:
            if timeout is not None:
                async with asyncio.timeout(timeout):
                    return await future
            return await future
        finally:
            subscription.unsubscribe()

    # ------------------------------------------------------------- utilities --
    def pause(self) -> None:
        """Temporarily suppress delivery (used while restoring a session)."""
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def mute(self, *event_types: type[Event]) -> None:
        self._muted_types.update(event_types)

    def unmute(self, *event_types: type[Event]) -> None:
        self._muted_types.difference_update(event_types)

    def history(self, event_type: type[Event] | None = None, limit: int = 50) -> list[Event]:
        items = list(self._history)
        if event_type is not None:
            items = [e for e in items if isinstance(e, event_type)]
        return items[-limit:]

    def clear_history(self) -> None:
        self._history.clear()

    async def drain(self, timeout: float = 3.0) -> None:
        """Wait for in-flight async handlers to finish."""
        if not self._pending:
            return
        pending = list(self._pending)
        try:
            async with asyncio.timeout(timeout):
                await asyncio.gather(*pending, return_exceptions=True)
        except TimeoutError:
            _log.warning("Timed out draining %d event handlers", len(pending))

    async def close(self) -> None:
        self._paused = True
        for task in list(self._pending):
            if not task.done():
                task.cancel()
        await self.drain(timeout=1.0)
        self._pending.clear()
        self.unsubscribe_all()
        self.clear_history()

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (
            f"<EventBus {self._name} handlers={self.handler_count()} "
            f"published={self._published_count}>"
        )


def _current_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None
