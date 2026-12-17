"""Secrets live in the macOS Keychain (service "robin"). The ONLY way Robin reads or stores secrets.

Never put secrets in the repo, in .env, in prompts, in logs or in error messages.

    from core import secrets
    secrets.set_secret("moodle_token", value)
    token = secrets.get_secret("moodle_token")
"""

import json
import re

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from core.security.redact import remember_secret_value

SERVICE = "robin"
_INDEX = "__robin_secret_names__"  # Keychain can't list items, so we keep the NAMES (never values) here.
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


class SecretError(Exception):
    pass


def _check_name(name: str) -> str:
    if not NAME_RE.match(name) or name == _INDEX:
        raise SecretError("secret names are lowercase letters, numbers and _, e.g. moodle_token")
    return name


def _names() -> list[str]:
    raw = keyring.get_password(SERVICE, _INDEX)
    if not raw:
        return []
    try:
        return sorted(set(json.loads(raw)))
    except (json.JSONDecodeError, TypeError):
        return []


def _save_names(names: list[str]) -> None:
    if names:
        keyring.set_password(SERVICE, _INDEX, json.dumps(sorted(set(names))))
    else:
        try:
            keyring.delete_password(SERVICE, _INDEX)
        except PasswordDeleteError:
            pass


def set_secret(name: str, value: str) -> None:
    _check_name(name)
    if not value:
        raise SecretError("empty secret, nothing saved")
    try:
        keyring.set_password(SERVICE, name, value)
        _save_names([*_names(), name])
    except KeyringError as e:
        raise SecretError(f"couldn't save to the Keychain: {type(e).__name__}") from None
    remember_secret_value(value)


def get_secret(name: str) -> str | None:
    _check_name(name)
    try:
        value = keyring.get_password(SERVICE, name)
    except KeyringError as e:
        raise SecretError(f"couldn't read the Keychain: {type(e).__name__}") from None
    if value:
        remember_secret_value(value)  # so it gets redacted anywhere it might show up
    return value


def delete_secret(name: str) -> bool:
    _check_name(name)
    try:
        keyring.delete_password(SERVICE, name)
        deleted = True
    except PasswordDeleteError:
        deleted = False
    _save_names([n for n in _names() if n != name])
    return deleted


def list_names() -> list[str]:
    """Names only. There is no function that lists values."""
    return _names()


def delete_all() -> list[str]:
    names = list_names()
    for n in names:
        delete_secret(n)
    _save_names([])
    return names
