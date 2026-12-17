"""Network allowlist: Robin only talks to localhost (Ollama) + services the user connected in setup.

Every outgoing HTTP request from Robin goes through a client made here. Anything else is blocked
and logged. No telemetry, no analytics, no phone-home. Ever.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

import httpx

from core.logs import get_logger

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})

log = get_logger("robin.net")


class NetworkBlocked(Exception):
    pass


def host_of(url: str) -> str:
    return (urlsplit(url if "://" in url else f"http://{url}").hostname or "").lower()


def is_allowed(url: str, connected_hosts: Iterable[str] = ()) -> bool:
    host = host_of(url)
    allowed = LOCAL_HOSTS | {h.lower() for h in connected_hosts}
    return host in allowed


def check_url(url: str, connected_hosts: Iterable[str] = ()) -> None:
    if not is_allowed(url, connected_hosts):
        host = host_of(url)
        log.warning("BLOCKED network request to %s (not localhost, not a connected service)", host)
        raise NetworkBlocked(
            f"Robin blocked a connection to {host}: it's not a service you connected in setup."
        )


def request_guard(connected_hosts: Iterable[str] = ()):
    hosts = tuple(connected_hosts)

    def hook(request: httpx.Request) -> None:
        check_url(str(request.url), hosts)

    return hook


def guarded_client(connected_hosts: Iterable[str] = (), **kwargs) -> httpx.Client:
    """An httpx client that refuses hosts outside the allowlist. Use this for every HTTP call."""
    hooks = kwargs.pop("event_hooks", {}) or {}
    hooks.setdefault("request", []).insert(0, request_guard(connected_hosts))
    return httpx.Client(event_hooks=hooks, **kwargs)


def unix_listener(path, timeout: float):
    """A LOCAL Unix-domain socket (AF_UNIX: never the network), created 0600 so only this user can connect. Used for
    the Moodle catcher hand-off (core/setup/moodle_catch.py)."""
    import os
    import socket

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        path.unlink()
    old = os.umask(0o177)
    try:
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    srv.listen(2)
    srv.settimeout(timeout)
    return srv
