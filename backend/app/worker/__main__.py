"""The background worker: ``python -m app.worker``.

Sends owner notifications from the outbox and runs scheduled jobs. Calls never wait on
it: if it is down, events queue up and are sent when it comes back (docs/02).
"""

import asyncio
import signal

import structlog

from app.core.config import get_settings
from app.core.db import Database
from app.core.logging import configure_logging
from app.notify.email import make_sender
from app.worker.outbox import run_once
from app.worker.scheduled import run_due_jobs

log = structlog.get_logger("worker")


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    db = Database(settings)
    await db.assert_rls_enforced()
    sender = make_sender(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows: Ctrl+C raises KeyboardInterrupt instead
            pass
    log.info("worker_started", email_backend=sender.name)
    try:
        while not stop.is_set():
            try:
                busy = await run_once(db, sender, settings.worker_max_attempts)
                await run_due_jobs(db, sender)
            except Exception:
                log.exception("worker_loop_error")  # e.g. database briefly unreachable
                busy = 0
            if not busy:
                try:
                    await asyncio.wait_for(stop.wait(), settings.worker_poll_interval_s)
                except TimeoutError:
                    pass
    finally:
        await db.dispose()
        log.info("worker_stopped")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
