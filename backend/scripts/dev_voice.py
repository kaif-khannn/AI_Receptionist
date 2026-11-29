"""One command for a live voice test from this PC:

    python -m scripts.dev_voice --number "020 7946 0958"

1. Starts a Cloudflare quick tunnel (free, no account) to http://localhost:8000.
2. Starts the API with PUBLIC_BASE_URL set to the tunnel's https address.
3. Starts the worker (owner emails go to backend/.mail/ by default).
4. Updates the business's saved Vapi assistant to point at that address.
Then open the Vapi dashboard and click "Talk to Assistant". Ctrl+C stops everything.

The tunnel address changes every run; step 4 keeps Vapi in step automatically.
"""

import argparse
import asyncio
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

from app.core.config import Settings
from app.core.uk import normalise_uk_phone
from scripts import _devnet  # noqa: F401  (optional DNS override, inherited by the API)
from scripts.vapi_sync import sync

PORT = 8000
_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _start_tunnel() -> tuple[subprocess.Popen[str], str]:
    # PATH only updates in terminals opened after install, so also try the default path.
    exe = shutil.which("cloudflared") or next(
        (
            p
            for p in (
                r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
                r"C:\Program Files\cloudflared\cloudflared.exe",
            )
            if os.path.exists(p)
        ),
        None,
    )
    if exe is None:
        sys.exit("cloudflared isn't installed. See docs/11_CLIENT_SETUP.md (step: tunnel).")
    proc = subprocess.Popen(  # noqa: S603 (fixed arguments)
        [exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{PORT}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stderr is not None
    found: list[str] = []

    def drain() -> None:
        for line in proc.stderr:  # type: ignore[union-attr]
            if not found and (match := _URL.search(line)):
                found.append(match.group(0))

    threading.Thread(target=drain, daemon=True).start()
    deadline = time.monotonic() + 45
    while not found:
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.terminate()
            sys.exit("The Cloudflare tunnel didn't start. Check your internet connection.")
        time.sleep(0.2)
    return proc, found[0]


def _wait_ready() -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{PORT}/health/ready", timeout=3
            ) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(1)
    sys.exit("The API didn't become ready. Check its output above (database settings?).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Live voice test via a Cloudflare tunnel")
    parser.add_argument("--number", required=True, help="The business number (UK)")
    args = parser.parse_args()
    number = normalise_uk_phone(args.number)

    tunnel, url = _start_tunnel()
    print(f"Tunnel: {url}")
    env = {**os.environ, "PUBLIC_BASE_URL": url, "PORT": str(PORT)}
    api = subprocess.Popen([sys.executable, "-m", "scripts.run_api"], env=env)
    # Owner emails for test calls land in backend/.mail/ (EMAIL_BACKEND=console).
    worker = subprocess.Popen([sys.executable, "-m", "scripts.run_worker"], env=env)
    try:
        _wait_ready()
        settings = Settings(public_base_url=url)  # .env plus this run's tunnel URL
        assistant_id = asyncio.run(sync(number, settings))
        print(
            "\nReady. Test in your browser (needs VAPI_PUBLIC_KEY in .env):\n"
            f"  http://localhost:{PORT}/dev/voice-test?assistant={assistant_id}\n"
            "Or: Vapi dashboard → Assistants → "
            f"{assistant_id} → 'Talk to Assistant'.\nCtrl+C to stop."
        )
        api.wait()
    except KeyboardInterrupt:
        pass
    finally:
        worker.terminate()
        api.terminate()
        tunnel.terminate()


if __name__ == "__main__":
    main()
