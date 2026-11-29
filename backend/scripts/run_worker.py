"""Run the worker with the optional DEV_RESOLVE override (see _devnet.py)."""

import asyncio
import contextlib

from scripts import _devnet  # noqa: F401  (applies the DNS override)


def main() -> None:
    from app.worker.__main__ import main as worker_main

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(worker_main())


if __name__ == "__main__":
    main()
