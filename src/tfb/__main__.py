"""Allow running Tiny File Browser via `python3 -m tfb`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
