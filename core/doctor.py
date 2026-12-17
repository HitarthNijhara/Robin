"""`robin doctor`: one screen that says whether Robin is private, local and healthy. ✅ / ⚠️ / ❌ per check."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

from core import paths
from core.config import ENV_FILE, Settings
from core.privacy import LOOPBACK, PrivacyViolation, check_brain_settings, forbidden_packages, is_cloud_model
from core.security.envcheck import secret_keys_in_env

OK, WARN, BAD = "✅", "⚠️ ", "❌"

REQUIRED_DENY = [
    "Read(~/Library/Application Support/Robin/**)", "Read(./.env)",
    # WhatsApp's real data (Step 6: narrowed by the user so the repo's own modules/whatsapp folder stays readable)
    "Read(~/Library/Group Containers/*WhatsApp*/**)", "Read(~/Library/Containers/*WhatsApp*/**)",
    "Read(~/Library/Application Support/WhatsApp/**)", "Read(**/ChatStorage*)",
    "Read(~/Library/Group Containers/**)", "Read(~/Library/Messages/**)", "Read(~/Library/Mail/**)",
    "Read(~/Library/Keychains/**)", "Bash(security find-generic-password*)",
]


def listen_addresses(port: int) -> list[str] | None:
    """Addresses a local server listens on (e.g. ['127.0.0.1']), [] if nothing listens, None if unknown."""
    try:
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"], capture_output=True, text=True,
                             timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    addrs = []
    for line in out.splitlines()[1:]:
        m = re.search(r"TCP (\S+):\d+ \(LISTEN\)", line)
        if m:
            addrs.append(m.group(1).strip("[]"))
    return sorted(set(addrs))


def _local_only(addrs: list[str]) -> bool:
    return all(a in LOOPBACK for a in addrs)


def check_listener(name: str, port: int, required: bool) -> tuple[str, str, str]:
    addrs = listen_addresses(port)
    if addrs is None:
        return (WARN, name, "couldn't check (lsof unavailable)")
    if not addrs:
        return ((BAD if required else WARN), name, f"not running on port {port}")
    if _local_only(addrs):
        return (OK, name, f"listening on {', '.join(addrs)}:{port} only")
    return (BAD, name, f"listening on {', '.join(addrs)} (reachable from other devices!) → set OLLAMA_HOST=127.0.0.1")


def check_ollama_env() -> tuple[str, str, str]:
    values = {"this shell": os.environ.get("OLLAMA_HOST", "")}
    try:
        values["launchctl"] = subprocess.run(["launchctl", "getenv", "OLLAMA_HOST"], capture_output=True,
                                             text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    bad = {k: v for k, v in values.items() if v and v.split(":")[0].strip("[]") not in LOOPBACK | {"http://127.0.0.1", "http://localhost"}}
    if bad:
        return (BAD, "OLLAMA_HOST setting", f"set to a non-local address: {bad}")
    return (OK, "OLLAMA_HOST setting", "not exposed (unset or localhost)")


def check_data_folder() -> tuple[str, str, str]:
    root = paths.data_dir()
    if not root.exists():
        return (WARN, "data folder", f"{root} doesn't exist yet (created on first run)")
    loose = [p for p in [root, *root.rglob("*")] if not p.is_symlink() and not paths.is_private(p)]
    if loose:
        names = ", ".join(str(p.relative_to(root)) or "." for p in loose[:3])
        return (BAD, "data folder", f"{len(loose)} item(s) readable by others ({names}) → run `uv run robin` once to fix")
    return (OK, "data folder", f"{root} is private (folders 700, files 600)")


def check_deny_rules() -> tuple[str, str, str]:
    f = paths.REPO_ROOT / ".claude" / "settings.json"
    try:
        deny = json.loads(f.read_text()).get("permissions", {}).get("deny", [])
    except (OSError, json.JSONDecodeError):
        return (BAD, "Claude Code deny rules", ".claude/settings.json missing or broken")
    missing = [r for r in REQUIRED_DENY if r not in deny]
    if missing:
        return (BAD, "Claude Code deny rules", f"missing: {', '.join(missing)}")
    return (OK, "Claude Code deny rules", f"{len(deny)} rules: Robin data, .env, WhatsApp, Mail, Messages, Keychain blocked")


def ollama_models(settings: Settings) -> list[tuple[str, float]] | None:
    try:
        import ollama

        listing = ollama.Client(host=settings.ollama_host, timeout=5).list()
        return [(m.model, (m.size or 0) / 1e9) for m in listing.models]
    except Exception:
        return None


def mac_permission_rows(checks=None) -> list[tuple[str, str, str]]:
    """Calendars / Reminders / Screen Recording / Focus shortcuts. Status only: never shows a macOS dialog."""
    from core.setup.mac import SETTINGS, MacChecks, host_app

    checks = checks or MacChecks()
    if sys.platform != "darwin" or checks.status("event") == "unavailable":
        return [(WARN, "Mac permissions", "macOS only")]
    app = host_app()
    rows = []
    for kind, label in (("event", "Calendars"), ("reminder", "Reminders")):
        st = checks.status(kind)
        rows.append((OK, label, f"granted to {app}") if st == "granted" else
                    (WARN, label, f"{st.replace('_', ' ')} → run  uv run robin setup mac  ({SETTINGS} → {label})"))
    rows.append((OK, "Screen Recording", f"granted to {app} (screenshots)") if checks.screen_recording() else
                (WARN, "Screen Recording", f"off: screenshots won't work ({SETTINGS} → Screen & System Audio Recording)"))
    missing = checks.focus_shortcuts()
    rows.append((OK, "Focus shortcuts", "Robin Focus On / Off found") if not missing else
                (WARN, "Focus shortcuts", f"missing {', '.join(missing)} (see modules/macos/README.md)"))
    rows.append((OK, "dev sandbox", "dry run: calendar/reminder writes only go to \"Robin Test\""))
    return rows


def mail_rows(checks=None) -> list[tuple[str, str, str]]:
    """Step 5: Automation → Mail (status only, never a dialog), mail access (counts only), own address, style."""
    from core.profile import load_profile
    from core.setup.mac import SETTINGS, host_app
    from core.setup.mail import MailChecks
    from memory.style import profile as style

    checks = checks or MailChecks()
    app = host_app()
    rows = []
    st = checks.automation()
    if st == "granted":
        rows.append((OK, "Mail permission", f"Automation → Mail allowed for {app}"))
        try:
            s = checks.status()
            rows.append((OK, "mail access", f"{len(s.get('accounts') or [])} account(s), {s.get('recent', 0)} email(s) "
                                            "this week" + (", Spotlight search on" if s.get("spotlight") else "")))
        except Exception as e:
            rows.append((WARN, "mail access", f"couldn't read Mail: {str(e)[:80]}"))
    elif st == "not_running":
        rows.append((WARN, "Mail permission", "Mail isn't open: open it, then run  uv run robin doctor  again"))
    elif st == "unavailable":
        rows.append((WARN, "Mail permission", "macOS only"))
    else:
        rows.append((WARN, "Mail permission", f"{st.replace('_', ' ')} → run  uv run robin setup mail  "
                                              f"({SETTINGS} → Automation → {app} → Mail)"))
    from core.security import split
    from core.setup.mail import fda_line

    fda = checks.full_disk_access()
    line = fda_line(fda, app)
    rows.append((OK if fda == "granted" else WARN, "mail index (Full Disk Access)", line[2:].strip()))
    verdict, why = split.check(fda)
    rows.append(({"ok": OK, "warn": WARN, "bad": BAD}[verdict], "security split", why))
    try:
        profile = load_profile(paths.profile_path())
    except Exception:
        profile = None
    mine = (profile.mail_addresses if profile else []) or []
    rows.append((OK, "your email address", f"{len(mine)} saved (test-sends only go to the first)") if mine else
                (WARN, "your email address", "not set → uv run robin setup mail"))
    prof = style.load()
    rows.append((OK, "style profile", f"built from {prof.sample_count} {prof.source or 'samples'}"
                 + (f", {len(prof.rules)} rule(s)" if prof.rules else "")) if prof and not prof.empty else
                (WARN, "style profile", "not built yet → uv run robin setup style (drafts stay short and plain)"))
    return rows


def check_apple_on_device(settings: Settings) -> tuple[str, str, str]:
    """The helper's source never uses Private Cloud Compute, and (if it runs) it reports the on-device model."""
    from core.brains.apple import HELPER_SOURCE, AppleBrain

    try:
        if HELPER_SOURCE.exists():
            from core.privacy import check_apple_source

            check_apple_source(HELPER_SOURCE.read_text(encoding="utf-8"))
        h = AppleBrain(settings)._health()
        if h is None:
            return (WARN, "Apple model", "helper not running (Robin starts it when needed); source: on-device only")
        from core.privacy import check_apple_health

        check_apple_health(h)
        return (OK, "Apple model", f"{h.get('variant') or 'on-device'} · on-device only, never Private Cloud Compute"
                f" · context {h.get('context_size')} tokens")
    except PrivacyViolation as e:
        return (BAD, "Apple model", str(e))


def run(console: Console, settings: Settings) -> int:
    rows: list[tuple[str, str, str]] = []

    try:
        check_brain_settings(settings.brain, settings.model, settings.ollama_host, settings.apple_model,
                             settings.hybrid)
        rows.append((OK, "brain", f"{settings.brain}" + (f" · {settings.model}" if settings.brain == "ollama" else
                                                       " · Apple on-device") + " (local only)"
                     + (" · hybrid: Apple on-device for short jobs" if settings.hybrid else "")))
    except PrivacyViolation as e:
        rows.append((BAD, "brain", str(e)))

    rows.append(check_listener("Ollama server", 11434, required=settings.brain == "ollama"))
    rows.append(check_ollama_env())
    if settings.brain == "apple" or settings.hybrid:
        rows.append(check_listener("Apple helper", settings.apple_port, required=settings.brain == "apple"))
        rows.append(check_apple_on_device(settings))
    else:
        apple = check_listener("Apple helper", settings.apple_port, required=False)
        # parked (Step 3: 43% in the benchmark): off unless ROBIN_BRAIN=apple; if it IS running it must be local
        rows.append(apple if apple[0] == BAD else (OK, "Apple helper", "parked (off); only used with ROBIN_BRAIN=apple"))

    bad_pkgs = forbidden_packages()
    if bad_pkgs["cloud_llm"]:
        rows.append((BAD, "no cloud AI", f"cloud AI SDKs installed: {', '.join(bad_pkgs['cloud_llm'])}"))
    else:
        rows.append((OK, "no cloud AI", "no hosted-LLM SDKs installed; brains are only Ollama (local) and Apple (on-device)"))
    if bad_pkgs["telemetry"]:
        rows.append((BAD, "no telemetry", f"analytics/telemetry SDKs installed: {', '.join(bad_pkgs['telemetry'])}"))
    else:
        rows.append((OK, "no telemetry", "no analytics/telemetry SDKs; opt-out env vars set at start"))

    rows.append(check_data_folder())
    rows.append(check_deny_rules())

    secret_env = secret_keys_in_env(ENV_FILE)
    rows.append((BAD, ".env", f"secret-looking keys: {', '.join(secret_env)}") if secret_env
                else (OK, ".env", "only non-secret settings"))
    rows.append((OK, "dry run", "ON: nothing is ever really sent") if settings.dry_run
                else (WARN, "dry run", "OFF: confirmed sends really happen"))

    models = ollama_models(settings)
    if models is None:
        rows.append((WARN, "Ollama models", "couldn't list (is Ollama running?)"))
    else:
        cloud = [m for m, _ in models if is_cloud_model(m)]
        total = sum(gb for _, gb in models)
        desc = ", ".join(f"{m} ({gb:.1f} GB)" for m, gb in models) or "none"
        rows.append(((BAD if cloud else OK), "Ollama models", f"{desc} · total {total:.1f} GB"
                     + (f" · CLOUD MODELS (remove!): {', '.join(cloud)}" if cloud else "")))

    rows += mac_permission_rows()
    rows += mail_rows()
    from core.setup.whatsapp import doctor_rows as whatsapp_rows

    rows += whatsapp_rows()
    from core.setup.moodle import doctor_rows as moodle_rows

    rows += moodle_rows()
    from core.notify import doctor_row as notify_row

    rows.append(notify_row())

    # memory embeddings: a small LOCAL model (never a cloud one)
    if models is not None:
        names = {m for m, _ in models}
        emb = settings.embed_model
        if is_cloud_model(emb):
            rows.append((BAD, "memory search", f"{emb} is a cloud model: memories must stay on this Mac"))
        elif emb in names or f"{emb}:latest" in names:
            rows.append((OK, "memory search", f"local embeddings ({emb}); memories stay in the data folder"))
        else:
            rows.append((WARN, "memory search", f"keyword mode: run  ollama pull {emb}  for better recall"))

    t = Table(title="robin doctor", title_justify="left", show_header=False, box=None, padding=(0, 1))
    for mark, name, detail in rows:
        t.add_row(mark, name, detail)
    console.print(t)
    fails = sum(1 for r in rows if r[0] == BAD)
    console.print(f"\n{fails} problem(s)." if fails else "\nAll private and local.")
    return min(fails, 1)
