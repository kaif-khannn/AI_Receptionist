"""Optional DNS override for networks whose DNS server refuses some hostnames.

Set DEV_RESOLVE in backend/.env, e.g. ``DEV_RESOLVE=neon.tech=35.177.159.226``
(comma-separated ``domain=ip`` pairs; the domain matches itself and its subdomains).
Only the scripts in this folder apply it; the app itself never does. TLS still uses the
real hostname, so certificates are verified as normal. Find the IP with:
``Resolve-DnsName c-2.eu-west-2.aws.neon.tech -Type A -Server 1.1.1.1``
"""

import os
import socket
from pathlib import Path
from typing import Any


def _from_env_file() -> str | None:
    env = Path(__file__).resolve().parent.parent / ".env"
    if not env.exists():
        return None
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("DEV_RESOLVE="):
            return line.split("=", 1)[1].strip() or None
    return None


def apply() -> None:
    raw = os.environ.get("DEV_RESOLVE") or _from_env_file()
    if not raw:
        return
    overrides: dict[str, str] = {}
    for pair in raw.split(","):
        domain, _, ip = pair.strip().partition("=")
        if domain and ip:
            overrides[domain.lower()] = ip
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(host, str):
            name = host.lower()
            for domain, ip in overrides.items():
                if name == domain or name.endswith("." + domain):
                    host = ip
                    break
        return real(host, *args, **kwargs)

    socket.getaddrinfo = getaddrinfo
    os.environ["DEV_RESOLVE"] = raw  # inherited by child processes started by scripts


apply()
