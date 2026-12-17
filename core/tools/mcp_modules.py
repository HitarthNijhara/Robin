"""Load integrations from modules/<name>/: each is an MCP server (official `mcp` SDK) + manifest.toml.

The core only exposes tools that are declared in the module's manifest, checks the manifest again on
every call, and decides itself whether a write tool may run (safety gate). A module can never send by
itself: its write tools are only called after the user's yes, and never in dry run.

Each module's server starts once and stays running for the whole Robin session (the connection is
reused), so calls take milliseconds instead of ~1 s.
"""

import asyncio
import atexit
import concurrent.futures
import json
import re
import sys
import threading
from pathlib import Path

import os

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client

from core import paths
from core.actions.send_guard import OutgoingAction
from core.logs import get_logger
from core.security.manifest import Manifest, ManifestViolation, check_tool_call, load_manifest
from core.tools.base import Tool, ToolError

MODULES_DIR = paths.REPO_ROOT / "modules"
log = get_logger("robin.modules")


# Non-secret settings a module server may see (never tokens: modules read secrets from the Keychain themselves).
PASS_THROUGH = ("ROBIN_TIMEZONE", "ROBIN_MACOS_FAKE", "ROBIN_MACOS_HOME", "ROBIN_PROJECTS_DIR", "ROBIN_MAIL_FAKE",
                "ROBIN_MAIL_DIR", "ROBIN_WA_DB", "ROBIN_WA_FAKE", "ROBIN_MOODLE_FAKE")


def module_env() -> dict[str, str]:
    """A minimal environment (the SDK's safe default: HOME, PATH…) + Robin's dry-run flag, data folder and the
    calendar/list chosen in setup. Dry run defaults to ON if anything is unclear."""
    from core.config import get_settings
    from core.profile import load_profile

    env = dict(get_default_environment())
    env["ROBIN_HOME"] = str(paths.data_dir())
    try:
        env["ROBIN_DRY_RUN"] = "1" if get_settings().dry_run else "0"
    except Exception:
        env["ROBIN_DRY_RUN"] = "1"
    try:
        profile = load_profile(paths.profile_path())
    except Exception:
        profile = None
    if profile is not None:
        env["ROBIN_MACOS_CALENDAR"] = getattr(profile, "mac_calendar", "") or ""
        env["ROBIN_MACOS_REMINDERS"] = getattr(profile, "mac_reminder_list", "") or ""
        alert = getattr(profile, "calendar_alert_minutes", 30)
        env["ROBIN_MACOS_ALERT_MINUTES"] = "" if alert is None else str(int(alert))
        # the user's OWN addresses: the only place a test-send may go (Step 5)
        env["ROBIN_MAIL_SELF"] = ",".join(getattr(profile, "mail_addresses", []) or [])
        # the user's OWN WhatsApp number: the only place a WhatsApp test may go (Step 6)
        env["ROBIN_WA_SELF"] = getattr(profile, "whatsapp_number", "") or ""
        # your Moodle's address (Step 7; not a secret: the token and calendar link come from the Keychain)
        env["ROBIN_MOODLE_URL"] = getattr(profile, "moodle_url", "") or ""
    for key in PASS_THROUGH:
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def _server_params(module_dir: Path, manifest: Manifest) -> StdioServerParameters:
    script = (module_dir / manifest.server).resolve()
    if module_dir.resolve() not in script.parents:
        raise ManifestViolation(f"module '{manifest.name}': server must live inside its folder")
    # Only a minimal, safe environment (no secrets from our env).
    return StdioServerParameters(command=sys.executable, args=[str(script)], cwd=str(paths.REPO_ROOT),
                                 env=module_env())


def _errlog():
    """Module servers' stderr goes to Robin's log folder, not the chat screen."""
    return open(paths.logs_dir() / "modules.log", "a", encoding="utf-8")


class ModuleSession:
    """One long-lived connection to a module's MCP server, reused for the whole Robin session.

    The server process starts on first use and stays up; calls from normal (sync) code are passed to a
    small background event loop that owns the connection. If the server dies, the next call restarts it.
    """

    CALL_TIMEOUT = 60

    def __init__(self, name: str, params: StdioServerParameters):
        self.name = name
        self.params = params
        self.connects = 0  # how many times the server was started (tests check reuse)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None

    def _ensure(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive() and self._ready.is_set() and self._error is None:
                return
            self._ready.clear()
            self._error = None
            self._thread = threading.Thread(target=lambda: asyncio.run(self._owner()), daemon=True,
                                            name=f"mcp-{self.name}")
            self._thread.start()
        if not self._ready.wait(timeout=self.CALL_TIMEOUT):
            raise ToolError(f"module {self.name} didn't start in time")
        if self._error is not None:
            raise ToolError(f"module {self.name} failed to start: {self._error}")

    async def _owner(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        try:
            with _errlog() as err:
                async with stdio_client(self.params, errlog=err) as (read, write), ClientSession(read, write) as session:
                    await session.initialize()
                    self.connects += 1
                    self._ready.set()
                    while True:
                        item = await self._queue.get()
                        if item is None:
                            break
                        kind, payload, fut = item
                        try:
                            res = await (session.list_tools() if kind == "list" else session.call_tool(*payload))
                            fut.set_result(res)
                        except Exception as e:  # report to the caller, keep serving
                            fut.set_exception(e)
        except BaseException as e:  # startup failure or the server died
            self._error = e
            self._ready.set()

    def _request(self, kind: str, payload=None):
        self._ensure()
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self._loop.call_soon_threadsafe(self._queue.put_nowait, (kind, payload, fut))
        return fut.result(timeout=self.CALL_TIMEOUT)

    def list_tools(self):
        return self._request("list").tools

    def call_tool(self, name: str, args: dict):
        return self._request("call", (name, args))

    def close(self) -> None:
        if self._thread and self._thread.is_alive() and self._loop and self._queue:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, None)
            self._thread.join(timeout=5)


_SESSIONS: dict[str, ModuleSession] = {}


def session_for(module_dir: Path, manifest: Manifest) -> ModuleSession:
    key = str(module_dir.resolve())
    if key not in _SESSIONS:
        _SESSIONS[key] = ModuleSession(manifest.name, _server_params(module_dir, manifest))
    return _SESSIONS[key]


@atexit.register
def close_all_sessions() -> None:
    for s in list(_SESSIONS.values()):
        s.close()
    _SESSIONS.clear()


def _result_value(result):
    text = "\n".join(getattr(c, "text", "") for c in result.content if getattr(c, "text", None))
    if result.is_error:
        text = re.sub(r"^Error executing tool \w+:?\s*", "", text.strip())  # the module's own plain message
        raise ToolError(text or "the app didn't finish it")
    sc = result.structured_content
    if isinstance(sc, dict) and set(sc) == {"result"}:
        sc = sc["result"]
    if sc is not None:
        return sc
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


def load_module(module_dir: Path, *, force: bool = False) -> list[Tool]:
    """Return the module's tools that are BOTH offered by its server and declared in its manifest."""
    manifest = load_manifest(module_dir / "manifest.toml")
    if not manifest.enabled and not force:
        return []
    session = session_for(module_dir, manifest)
    offered = session.list_tools()

    tools = []
    for t in offered:
        spec = manifest.tool(t.name)
        if spec is None:
            log.warning("module %s offers undeclared tool %s: refused", manifest.name, t.name)
            continue

        def call(args: dict, _name=t.name) -> object:
            check_tool_call(manifest, _name)  # enforced on every call, not just at load
            return _result_value(session.call_tool(_name, args))

        def to_action(args: dict, _spec=spec, _name=t.name) -> OutgoingAction:
            body = str(args.get(_spec.body_arg, "")) if _spec.body_arg else json.dumps(args, ensure_ascii=False)
            if _spec.preview_tool:  # the module describes the real target ("Delete 'Study session' · Wed 5 PM")
                check_tool_call(manifest, _spec.preview_tool)
                try:
                    body = str(_result_value(session.call_tool(_spec.preview_tool, {"tool": _name, "args": args})))
                except Exception as e:  # still show the raw request, never skip the preview
                    log.warning("preview failed for %s: %s", _name, e)
            return OutgoingAction(
                kind="delete" if _spec.kind == "dangerous" else "send",
                channel=_spec.channel or f"{manifest.name} module",
                recipient=str(args.get(_spec.recipient_arg, "-")) if _spec.recipient_arg else "-",
                body=body,
                subject=str(args.get(_spec.subject_arg, "")) if _spec.subject_arg else "",
                sandboxed=_spec.sandboxed,
            )

        tools.append(Tool(
            name=t.name,
            description=t.description or t.name,
            parameters=t.input_schema or {"type": "object", "properties": {}},
            kind=spec.kind,
            func=call,
            source=manifest.name,
            outside_content=spec.outside_content,
            to_action=to_action if spec.kind in ("write", "external_write", "dangerous") else None,
            tags=list(spec.tags),
            group=spec.group or manifest.name,
            hidden=spec.hidden,
            sandboxed=spec.sandboxed,
        ))
    missing = {s.name for s in manifest.tools} - {t.name for t in offered}
    if missing:
        log.warning("module %s declares tools its server doesn't offer: %s", manifest.name, sorted(missing))
    return tools


# module name → why it didn't load (plain words, no secrets): shown by robin doctor / moodle_connection()
LOAD_ERRORS: dict[str, str] = {}


def load_all_modules(modules_dir: Path = MODULES_DIR) -> list[Tool]:
    tools: list[Tool] = []
    for manifest_file in sorted(modules_dir.glob("*/manifest.toml")):
        name = manifest_file.parent.name
        try:
            tools += load_module(manifest_file.parent)
            LOAD_ERRORS.pop(name, None)
        except Exception as e:  # one broken module must not stop Robin (but it's never silent)
            LOAD_ERRORS[name] = f"{type(e).__name__}: {str(e).splitlines()[0][:160] if str(e) else ''}"
            log.warning("module %s failed to load: %s", name, e)
    return tools
