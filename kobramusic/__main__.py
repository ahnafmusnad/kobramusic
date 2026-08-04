"""Allow ``python -m kobramusic``."""

from __future__ import annotations

from kobramusic.main import main

if __name__ == "__main__":
    raise SystemExit(main())
