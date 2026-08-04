# Architecture

## Layering

```
                 ┌──────────────────────────────┐
                 │        kobramusic.ui           │  Textual app, views, widgets
                 └──────────────┬───────────────┘
                                │ subscribes only
                 ┌──────────────▼───────────────┐
                 │       kobramusic.events        │  typed async event bus
                 └──────────────▲───────────────┘
                                │ publishes only
   ┌────────────┬───────────────┴─────────┬──────────────┬─────────────┐
   │  player    │  library / playlist     │  youtube     │  downloads  │
   │  queue     │  search / lyrics        │  artwork     │  plugins    │
   └────────────┴───────────────┬─────────┴──────────────┴─────────────┘
                 ┌──────────────▼───────────────┐
                 │  database · cache · config   │
                 └──────────────┬───────────────┘
                 ┌──────────────▼───────────────┐
                 │  models · utils · constants  │
                 └──────────────────────────────┘
```

Dependencies point **downward only**. `utils` may not import a service;
`player` may not import `ui`. That single rule is what makes `--headless`,
`--backend null` and the test suite possible.

## Composition root

`kobramusic/services.py` builds every long-lived object exactly once and injects
dependencies explicitly. There is no service locator and no module-level
singleton state. A full application is three lines in a test:

```python
services = await Services.create(paths=make_paths(tmp_path))
services.queue.set_tracks(tracks)
await services.player.play()
```

## Event bus

`kobramusic/events/bus.py` implements type-keyed publish/subscribe:

- **MRO dispatch** — subscribing to `Event` receives everything; subscribing to
  `PlaybackStateChanged` receives only that.
- **Sync and async handlers** — sync handlers run inline (a reactive assignment
  in a widget); coroutine handlers are scheduled on the bound loop.
- **Weak references** for bound methods, so destroyed widgets unsubscribe
  automatically.
- **Isolation** — a raising handler is logged and never reaches the publisher.
- **`publish_threadsafe()`** lets libmpv callback threads and yt-dlp progress
  hooks emit events without touching the loop directly.

## Concurrency

Two rules govern everything asynchronous:

1. **Nothing blocking runs on the event loop.** `utils.async_utils.run_blocking`
   is the single sanctioned bridge to synchronous libraries (yt-dlp, mutagen,
   sqlite3), dispatching to named thread pools (`io`, `network`, `metadata`,
   `download`, `database`) so a library scan cannot starve a metadata lookup.
2. **Every task is owned.** Background work goes through a `TaskRegistry`, which
   logs failures and cancels everything on shutdown. Named tasks are
   singletons: spawning `"library-scan"` twice cancels the first.

Cooperative cancellation crosses the thread boundary via `CancellationToken`,
which worker code polls between units of work.

## Persistence

SQLite with WAL journaling, accessed through repositories that translate rows
into domain models — no SQL escapes `kobramusic.database`. All writes are
serialised onto a single-worker pool, which removes the need for
application-level locking. Migrations are forward-only `(version, statements)`
pairs applied in one transaction each and tracked by `PRAGMA user_version`.
Full-text search uses FTS5 with triggers keeping the index in sync.

## Playback

`PlaybackEngine` is the only component that touches an `AudioBackend`. It owns
position tracking, scrobble thresholds, preloading and error recovery, and
reports everything as events. Two backends ship:

- `MpvBackend` — libmpv via python-mpv (gapless, streaming, seeking, speed, EQ).
- `NullBackend` — a wall-clock simulation used in CI and as a graceful fallback
  when libmpv is missing, so the app stays explorable instead of refusing to
  launch.

Remote tracks store their canonical page URL; a fresh signed stream URL is
resolved immediately before loading, so a queued track never fails because its
URL expired while waiting.

## Queue

Shuffle is a **permutation**, not a reordering: the visible list never jumps
under the cursor, and turning shuffle off restores the original order.
Structural changes are captured as snapshots for undo/redo (50 levels).

## UI

The Textual app subscribes to events and mirrors them into reactive attributes.
It polls nothing except a 0.25 s status tick and the visualiser frame timer.
Themes are exposed through `App.get_css_variables()`, so switching a theme is
one `refresh_css()` call and no widget needs to know it happened.

## Errors

Every deliberate failure derives from `KobramusicError` and carries a `message`
plus an optional `hint` describing how to fix it. The UI renders the hint in a
dimmer style beneath the message, turning failures into actionable feedback
rather than tracebacks.

## Adding a feature

1. Model it in `kobramusic/models/` if it has state worth naming.
2. Add repository methods if it must persist.
3. Put behaviour in a service under its own package.
4. Define events in `kobramusic/events/types.py`.
5. Wire it up in `services.py`.
6. Consume it in the UI.
7. Test the service — not the widget.
