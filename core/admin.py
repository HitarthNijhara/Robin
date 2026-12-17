"""`robin secrets`, `robin wipe` and `robin export`: managing the user's private stuff safely."""

import getpass
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from rich.console import Console

from core import paths, secrets
from core.actions.confirm import strict_yes

EXPORT_SKIP = {"cache", "browser-profile"}  # sessions/cookies never go into a backup zip


# ---------------------------------------------------------------- secrets


def cmd_secrets(args: list[str], console: Console, read_hidden=getpass.getpass) -> int:
    sub = args[0] if args else "list"
    if sub == "list":
        names = secrets.list_names()
        if not names:
            console.print("No secrets saved yet. Add one with:  uv run robin secrets set <name>")
        else:
            console.print("Secrets in your macOS Keychain (values are never shown):")
            for n in names:
                console.print(f"  • {n}")
        return 0
    if sub == "set" and len(args) == 2:
        name = args[1]
        try:
            value = read_hidden(f"Paste the value for '{name}' (hidden, press Enter when done): ")
            secrets.set_secret(name, value.strip())
        except secrets.SecretError as e:
            console.print(f"Not saved: {e}")
            return 2
        console.print(f"Saved '{name}' to your macOS Keychain (service 'robin').")
        return 0
    if sub in ("remove", "rm", "delete") and len(args) == 2:
        try:
            gone = secrets.delete_secret(args[1])
        except secrets.SecretError as e:
            console.print(f"Not removed: {e}")
            return 2
        console.print(f"Removed '{args[1]}'." if gone else f"No secret called '{args[1]}'.")
        return 0
    console.print("Usage: robin secrets [list | set <name> | remove <name>]")
    return 2


# ---------------------------------------------------------------- wipe


def wipe_plan() -> tuple[Path, list[Path], list[str]]:
    root = paths.data_dir()
    files = sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []
    return root, files, secrets.list_names()


def _safe_to_delete(root: Path) -> bool:
    home = Path.home().resolve()
    return root.exists() and root != home and root != Path("/") and len(root.parts) >= 3 and home != root.parent


def cmd_wipe(console: Console, ask=input) -> int:
    root, files, names = wipe_plan()
    console.print("[bold red]robin wipe[/] deletes ALL of Robin's data about you. This can't be undone.\n")
    console.print(f"Data folder: {root}  ({len(files)} files)")
    for f in files[:30]:
        console.print(f"  - {f.relative_to(root)}")
    if len(files) > 30:
        console.print(f"  … and {len(files) - 30} more")
    console.print(f"Keychain secrets (service 'robin'): {', '.join(names) or 'none'}")
    console.print("Your repo, your code and your normal files are NOT touched.\n")

    if not files and not names and not root.exists():
        console.print("Nothing to wipe.")
        return 0
    if not strict_yes(ask, "continue").ok:  # the one strict confirmation (core/actions/confirm.py)
        console.print("Cancelled. Nothing deleted.")
        return 1
    if ask("Last chance. Type WIPE (capitals) to delete everything above: ").strip() != "WIPE":
        console.print("Cancelled. Nothing deleted.")
        return 1

    if root.exists():
        if not _safe_to_delete(root):
            console.print(f"Refusing to delete {root}: that doesn't look like Robin's data folder.")
            return 2
        shutil.rmtree(root)
    removed = secrets.delete_all()
    console.print(f"Done. Deleted {root} and {len(removed)} Keychain secret(s). Robin will run setup next time.")
    return 0


# ---------------------------------------------------------------- export


def export_zip(dest_dir: Path) -> Path:
    root = paths.data_dir()
    dest_dir = dest_dir.expanduser().resolve()
    if dest_dir == paths.REPO_ROOT or paths.REPO_ROOT in dest_dir.parents:
        raise paths.UnsafePathError("Backups can't be saved inside the repo (they'd risk being committed).")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"robin-backup-{datetime.now():%Y%m%d-%H%M%S}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")) if root.exists() else []:
            rel = p.relative_to(root)
            if p.is_file() and rel.parts[0] not in EXPORT_SKIP:
                z.write(p, rel.as_posix())
    out.chmod(0o600)
    return out


def cmd_export(console: Console, ask=input, dest_dir: Path | None = None) -> int:
    dest_dir = dest_dir or (Path.home() / "Downloads")
    console.print(
        "[bold yellow]Heads up:[/] the backup zip contains your PRIVATE data (profile, memories, logs, "
        "databases). Keep it somewhere safe and never commit or upload it.\n"
        "Not included: Keychain secrets, browser sessions (browser-profile/) and cache."
    )
    if ask(f"Create the backup in {dest_dir}? Type 'yes': ").strip().lower() != "yes":
        console.print("Cancelled.")
        return 1
    try:
        out = export_zip(dest_dir)
    except paths.UnsafePathError as e:
        console.print(str(e))
        return 2
    console.print(f"Backup saved: {out}  (only you can read it)")
    return 0
