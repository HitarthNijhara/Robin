"""ONE answer to "is Moodle connected?" (Step 7.5 fix). Used by setup, sync, the mirror, `robin moodle check`,
`robin doctor` and the chat/tools, so they can never disagree again.

Checks, in order, each with a plain reason when it fails (never the token):
  1. profile: your Moodle's address is saved (`robin setup moodle`)
  2. module: Robin's Moodle module loaded (its manifest parses, its server starts and offers its tools)
  3. token: the Keychain item "moodle_token" exists and Robin can read it (a Keychain permission problem is named)
  4. live (optional): Moodle accepts the token (core_webservice_get_site_info)
The calendar link alone also counts as connected (deadlines only), and says so.
"""

from dataclasses import dataclass, field

SERVICE_HINT = 'Keychain Access → search "robin" → the item "moodle_token"'


@dataclass
class Connection:
    ok: bool
    reason: str = ""  # plain words; "" when ok
    mode: str = ""  # token / calendar / none
    detail: dict = field(default_factory=dict)  # counts / names only

    def line(self) -> str:
        if self.ok:
            return "Moodle connected" + (" (calendar link only: deadlines, no grades)" if self.mode == "calendar" else
                                         "") + "."
        return f"Moodle isn't connected: {self.reason}"


def moodle_connection(profile=None, registry=None, live: bool = False, checks=None) -> Connection:
    """`registry`: the tool registry in use (checks the module's tools are really there). `live`: also ask Moodle."""
    from core import paths, secrets
    from core.profile import load_profile

    if profile is None:
        try:
            profile = load_profile(paths.profile_path())
        except Exception:
            profile = None
    base = getattr(profile, "moodle_url", "") if profile else ""
    if not base:
        return Connection(False, "your Moodle's address isn't saved. Run  uv run robin setup moodle --catch .", "none")
    if registry is not None and registry.get("moodle_snapshot") is None:
        from core.tools.mcp_modules import LOAD_ERRORS

        why = LOAD_ERRORS.get("moodle")
        return Connection(False, "Robin's Moodle module didn't load" + (f" ({why})" if why else "") +
                          ". Run  uv run robin doctor  and send me the Moodle rows.", "none")
    try:
        token = secrets.get_secret("moodle_token")
    except secrets.SecretError:
        return Connection(False, "the Keychain item \"moodle_token\" exists but Robin can't read it (a Keychain "
                          f"permission). Delete it in {SERVICE_HINT}, then run  uv run robin setup moodle --catch .",
                          "none")
    try:
        cal = secrets.get_secret("moodle_calendar_url")
    except secrets.SecretError:
        cal = None
    if not token:
        if cal:
            return Connection(True, "", "calendar", {"calendar": True})
        return Connection(False, "there's no Moodle token in your Keychain (no item \"moodle_token\"). Run  uv run "
                          "robin setup moodle --catch .", "none")
    if live:
        from core.setup.moodle import MoodleChecks

        try:
            st = (checks or MoodleChecks()).ops(base, token, None).status()
        except Exception as e:
            return Connection(False, f"I couldn't reach your Moodle to check the token ({type(e).__name__}).", "token")
        if st["token"] != "valid":
            return Connection(False, f"Moodle rejected the saved token ({st['token']}). Run  uv run robin setup "
                              "moodle --catch  again.", "token")
        return Connection(True, "", "token", {"functions": st.get("functions", 0)})
    return Connection(True, "", "token")
