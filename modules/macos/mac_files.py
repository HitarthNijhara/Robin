"""Files: Spotlight search (`mdfind`) limited to your home folders, open, reveal in Finder, move/rename.

Never deletes anything. Never looks inside ~/Library or hidden folders (.ssh, .config…), or Robin's own data.
Move/rename is "dangerous" (preview + yes) and never overwrites an existing file.
"""

import shutil
from datetime import datetime
from pathlib import Path

from mac_errors import OpsError
from mac_system import Runner, run_command

KINDS = {
    "pdf": (".pdf",), "doc": (".doc", ".docx", ".pages", ".rtf", ".txt", ".md"),
    "word": (".doc", ".docx"), "document": (".doc", ".docx", ".pages", ".pdf", ".rtf", ".txt", ".md"),
    "image": (".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp"), "photo": (".png", ".jpg", ".jpeg", ".heic"),
    "screenshot": (".png",), "slides": (".ppt", ".pptx", ".key"), "presentation": (".ppt", ".pptx", ".key"),
    "spreadsheet": (".xls", ".xlsx", ".numbers", ".csv"), "excel": (".xls", ".xlsx"),
    "video": (".mp4", ".mov", ".m4v"), "audio": (".mp3", ".m4a", ".wav"), "zip": (".zip",),
    "code": (".py", ".js", ".ts", ".c", ".cpp", ".java", ".ipynb"), "notebook": (".ipynb",),
}
_FILLER = {"my", "the", "a", "an", "file", "files", "find", "where", "is", "search", "for", "called", "named", "latest"}


class FileOps:
    def __init__(self, run: Runner = run_command, home: Path | None = None):
        self.run = run
        self.home = (home or Path.home()).resolve()

    def allowed(self, path: str | Path) -> Path:
        """The resolved path if Robin may touch it: inside home, not in ~/Library, not hidden. Else OpsError."""
        p = Path(str(path).replace("~", str(self.home), 1) if str(path).startswith("~") else path).resolve()
        if p == self.home or self.home not in p.parents:
            raise OpsError("I only work with files inside your home folder")
        rel = p.relative_to(self.home).parts
        if rel[0] == "Library" or any(part.startswith(".") for part in rel):
            raise OpsError("I don't touch ~/Library or hidden folders")
        return p

    def _show(self, p: Path) -> str:
        return "~/" + str(p.relative_to(self.home))

    def search(self, query: str, kind: str = "", limit: int = 10) -> dict:
        words = [w for w in query.lower().replace(".", " ").split() if w not in _FILLER]
        exts: tuple[str, ...] = ()
        for w in list(words):
            if w in KINDS and (kind == "" or kind == w):
                exts = KINDS[w]
                words.remove(w)
        if kind and kind.lower() in KINDS:
            exts = KINDS[kind.lower()]
        if not words and not exts:
            raise OpsError("what should I look for?")
        term = max(words, key=len) if words else ""
        args = ["mdfind", "-onlyin", str(self.home)]
        args += ["-name", term] if term else [f"kMDItemFSName == '*{exts[0]}'c"]
        found = []
        for line in self.run(args, timeout=15).splitlines():
            try:
                p = self.allowed(line.strip())
            except OpsError:
                continue  # ~/Library, hidden folders, outside home: never shown
            name = p.name.lower()
            if exts and p.suffix.lower() not in exts:
                continue
            if not all(w in name for w in words):
                continue
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            found.append((mtime, p))
        found.sort(reverse=True)
        return {"count": len(found), "files": [
            {"name": p.name, "path": self._show(p), "modified": datetime.fromtimestamp(t).strftime("%d %b %Y")}
            for t, p in found[:limit]]}

    def open(self, path: str) -> dict:
        p = self.allowed(path)
        if not p.exists():
            raise OpsError("that file isn't there any more")
        self.run(["open", str(p)])
        return {"status": "ok", "opened": self._show(p)}

    def reveal(self, path: str) -> dict:
        p = self.allowed(path)
        if not p.exists():
            raise OpsError("that file isn't there any more")
        self.run(["open", "-R", str(p)])
        return {"status": "ok", "revealed": self._show(p)}

    def _target(self, src: Path, destination: str) -> Path:
        dest = destination.strip()
        if "/" not in dest and not dest.startswith("~"):
            target = src.parent / dest  # plain new name → rename in place
        else:
            target = self.allowed(dest) if dest.startswith(("~", "/")) else self.allowed(self.home / dest)
            if target.is_dir():
                target = target / src.name
        target = self.allowed(target)
        if target.exists():
            raise OpsError(f"there's already a file at {self._show(target)}; I never overwrite")
        if not target.parent.is_dir():
            raise OpsError(f"the folder {self._show(target.parent)} doesn't exist")
        return target

    def describe_move(self, path: str, destination: str) -> str:
        try:
            src = self.allowed(path)
            return f"Move {self._show(src)} → {self._show(self._target(src, destination))} (nothing is deleted)"
        except OpsError as e:
            return f"Can't move it: {e}"

    def move(self, path: str, destination: str) -> dict:
        src = self.allowed(path)
        if not src.exists():
            raise OpsError("that file isn't there any more")
        target = self._target(src, destination)
        shutil.move(str(src), str(target))  # a move/rename, never a delete
        return {"status": "moved", "from": self._show(src), "to": self._show(target)}
