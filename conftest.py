"""Safety fixtures for EVERY test (tests/ and modules/*/): a fake Keychain and a temp data folder.

Tests never touch the real macOS Keychain or ~/Library/Application Support/Robin.
"""

import os
import sys
import tempfile

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from core.config import get_settings

# Any module server started during tests (e.g. modules/macos) uses fakes: never the real calendar, apps or files.
_FAKE_DIR = tempfile.mkdtemp(prefix="robin-macos-fake-")
os.environ["ROBIN_MACOS_FAKE"] = os.path.join(_FAKE_DIR, "state.json")
os.environ["ROBIN_MACOS_HOME"] = os.path.join(_FAKE_DIR, "home")
os.makedirs(os.environ["ROBIN_MACOS_HOME"], exist_ok=True)
# ...and the Mail module server uses the FAKE mailbox (fixtures/mail): never the real Mail app or real email.
os.environ["ROBIN_MAIL_FAKE"] = os.path.join(_FAKE_DIR, "mail_state.json")
# ...and Mail's data folder (the index + .emlx files) is an EMPTY fake one: tests never open the real ~/Library/Mail.
os.environ["ROBIN_MAIL_DIR"] = os.path.join(_FAKE_DIR, "no-real-mail")
# WhatsApp (Step 6): a FAKE database (built by tests that need it) and a FAKE sender. The real database is never read:
# ROBIN_WA_DB always points into this temp folder, and sends are only recorded in a JSON file.
os.environ["ROBIN_WA_DB"] = os.path.join(_FAKE_DIR, "wa", "fake-chats.sqlite")
os.environ["ROBIN_WA_FAKE"] = os.path.join(_FAKE_DIR, "wa", "sent.json")
# Moodle: always the FAKE server (fixtures/moodle); tests never reach a real Moodle.
os.environ["ROBIN_MOODLE_FAKE"] = "1"
# Skills: no real macOS notifications from tests.
os.environ["ROBIN_NO_NOTIFY"] = "1"


def pytest_collection_modifyitems(config, items):
    """Tests marked @pytest.mark.mac (pyobjc, AppleScript…) only run on macOS, not on Linux CI."""
    if sys.platform != "darwin":
        skip = pytest.mark.skip(reason="macOS-only test")
        for item in items:
            if "mac" in item.keywords:
                item.add_marker(skip)


class MemoryKeyring(KeyringBackend):
    """Fake Keychain for tests, so tests NEVER touch the real macOS Keychain."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self.store:
            raise PasswordDeleteError("not found")
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def fake_keychain():
    original = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(original)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own Robin data folder. The real one is never touched."""
    home = tmp_path / "RobinHome"
    monkeypatch.setenv("ROBIN_HOME", str(home))
    get_settings.cache_clear()
    yield home
    get_settings.cache_clear()




@pytest.fixture(autouse=True)
def keyword_embeddings(monkeypatch):
    """Tests never call the real embedding model: memory uses the no-model keyword embedder."""
    import core.cli
    import memory.embed
    from memory.embed import KeywordEmbedder

    fake = lambda *a, **k: (KeywordEmbedder(), "")  # noqa: E731
    monkeypatch.setattr(memory.embed, "make_embedder", fake)
    monkeypatch.setattr(core.cli, "make_embedder", fake)


class _NoRealMac:
    """Stands in for core.setup.mac.MacChecks in every test: tests must never show a macOS permission dialog
    or read the real calendars. Status looks "unavailable"; anything that would ask macOS fails the test."""

    def status(self, kind):
        return "unavailable"

    def _blocked(self, *a, **k):
        raise AssertionError("a test tried to reach real macOS permissions/calendars: use a fake")

    request = automation = calendars = _blocked

    def screen_recording(self, ask=False):
        if ask:
            self._blocked()
        return False

    def focus_shortcuts(self):
        return []


@pytest.fixture(autouse=True)
def no_real_mac_permissions(monkeypatch):
    import core.setup.mac

    monkeypatch.setattr(core.setup.mac, "MacChecks", _NoRealMac)


class _NoRealMail:
    """Stands in for core.setup.mail.MailChecks in every test: tests never reach the Mail app or real email."""

    def automation(self):
        return "unavailable"

    def full_disk_access(self):
        return "unavailable"

    def _blocked(self, *a, **k):
        raise AssertionError("a test tried to reach the real Mail app: use the fake mailbox")

    status = sent_reader = _blocked


@pytest.fixture(autouse=True)
def no_real_mail(monkeypatch):
    import core.setup.mail

    monkeypatch.setattr(core.setup.mail, "MailChecks", _NoRealMail)


class _NoRealWhatsApp:
    """Stands in for core.setup.whatsapp.WaChecks in every test: the real WhatsApp database is never read."""

    def access(self):
        return "missing", {"problem": "fake: no real WhatsApp in tests"}

    def accessibility(self):
        return False

    def contacts(self):
        return "unavailable"

    def ask_contacts(self):
        return False

    def sent(self, *a, **k):
        raise AssertionError("a test tried to read real WhatsApp messages: use the fake database")


@pytest.fixture(autouse=True)
def no_real_whatsapp(monkeypatch):
    import core.setup.whatsapp
    import core.whatsapp.contacts

    monkeypatch.setattr(core.setup.whatsapp, "WaChecks", _NoRealWhatsApp)
    # macOS Contacts: never the real address book in tests (a test sets its own fake list)
    monkeypatch.setattr(core.whatsapp.contacts, "load_contacts", lambda refresh=False: [])

    def no_dialog():
        raise AssertionError("a test tried to ask macOS for Contacts access")

    monkeypatch.setattr(core.whatsapp.contacts, "request", no_dialog)


@pytest.fixture(autouse=True, scope="session")
def never_the_real_data_folder():
    """Fail loudly if anything during the test session writes into the real Robin data folder."""
    from core.paths import DEFAULT_DATA_DIR

    def snapshot():
        if not DEFAULT_DATA_DIR.exists():
            return {}
        return {str(p): p.stat().st_mtime for p in DEFAULT_DATA_DIR.rglob("*") if p.is_file()}

    def running() -> str:
        from core.instance import LOCK_NAME, held_by

        pid = held_by(DEFAULT_DATA_DIR / LOCK_NAME)  # read-only: creates and writes nothing
        return "" if pid is None else f"a real Robin is running (pid {pid or 'unknown'}), close it"

    why = running()
    if why:  # it writes its own database while tests run: the guard below would fail a random test
        pytest.exit(why + " before running the tests", returncode=3)
    before = snapshot()
    yield
    changed = [p for p, m in snapshot().items() if before.get(p) != m]
    why = running()
    assert not changed, (why + ": it wrote to its own data folder during the tests" if why else
                         f"tests touched the real data folder: {len(changed)} file(s)")
