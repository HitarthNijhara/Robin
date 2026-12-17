"""Module manifests: every MCP module in modules/<name>/ ships a manifest.toml saying what it
reads, what it writes, which hosts it talks to, and which tools it offers.
The core refuses any tool call or host that isn't in the module's manifest.

Example modules/moodle/manifest.toml:

    name = "moodle"
    description = "Courses, assignments, grades and attendance from the user's Moodle"
    reads = ["courses", "assignments", "grades", "attendance"]
    writes = []
    hosts = ["{moodle_host}"]          # placeholders are filled from the user's setup
    secrets = ["moodle_token"]

    [[tools]]
    name = "moodle_assignments"
    kind = "read"
"""

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class ManifestViolation(Exception):
    pass


class ToolSpec(BaseModel):
    name: str
    # Action level (core/tools/base.py). external_write/dangerous → always through send_guard. "write" = external_write.
    kind: Literal["read", "local", "private_write", "external_write", "write", "dangerous"]
    group: str = ""  # tool group for selection (calendar, reminders, apps, system, files…)
    tags: list[str] = Field(default_factory=list)  # keywords for tool selection
    hidden: bool = False  # Robin may run it (e.g. undo), the model never sees it
    sandboxed: bool = False  # the module keeps dev writes inside its sandbox (e.g. "Robin Test" calendar)
    preview_tool: str = ""  # a read tool that describes the target, shown in the yes/no preview
    # Results come from outside (emails, chats, pages): treated as untrusted, may taint later actions.
    outside_content: bool = False
    # For the preview box of write/dangerous tools: which argument is the recipient / the content.
    recipient_arg: str = ""
    body_arg: str = ""
    subject_arg: str = ""
    channel: str = ""


class Manifest(BaseModel):
    name: str
    description: str = ""
    enabled: bool = True  # the template ships disabled so Robin never offers its demo tools
    reads: list[str] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    hosts: list[str] = Field(default_factory=list)
    secrets: list[str] = Field(default_factory=list)
    tools: list[ToolSpec] = Field(default_factory=list)
    server: str = "server.py"  # the MCP server script inside the module folder

    def tool(self, name: str) -> ToolSpec | None:
        return next((t for t in self.tools if t.name == name), None)

    def resolved_hosts(self, setup_values: dict[str, str]) -> list[str]:
        out = []
        for h in self.hosts:
            try:
                h = h.format(**setup_values)
            except KeyError:
                continue  # not configured in setup yet → not allowed
            out.append(h.lower())
        return out


def load_manifest(path: Path) -> Manifest:
    with open(path, "rb") as f:
        return Manifest.model_validate(tomllib.load(f))


def check_tool_call(manifest: Manifest, tool_name: str) -> ToolSpec:
    for t in manifest.tools:
        if t.name == tool_name:
            return t
    raise ManifestViolation(f"module '{manifest.name}' has no tool '{tool_name}' in its manifest")


def check_host(manifest: Manifest, host: str, setup_values: dict[str, str]) -> None:
    if host.lower() not in manifest.resolved_hosts(setup_values):
        raise ManifestViolation(f"module '{manifest.name}' isn't allowed to talk to {host}")


def check_secret(manifest: Manifest, secret_name: str) -> None:
    if secret_name not in manifest.secrets:
        raise ManifestViolation(f"module '{manifest.name}' didn't declare the secret '{secret_name}'")
