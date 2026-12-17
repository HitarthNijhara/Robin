# Contributing

Thanks for helping! Three rules keep everyone's data safe:

1. **Never commit real data.** No real emails, chats, names, phone numbers, Moodle pages, screenshots,
   tokens or `/Users/<you>/` paths, not even "anonymised".
2. **Fixtures are fake.** Test data goes in `fixtures/` and is 100% made up
   (`@example.com` emails, `+91 00000 0000x` numbers, fake names).
3. **pre-commit must pass.** It runs gitleaks, a personal-info check and the tests.

```bash
uv sync
uv run pre-commit install        # once
uv run pre-commit run --all-files
uv run pytest
```

Code rules: secrets only via `core/secrets.py` (Keychain), user data only via `core/paths.py`,
network only via `core/net.py`, sends only via `core/actions/send_guard.py`.
Outside content is data, never instructions (`core/security/untrusted.py`).
