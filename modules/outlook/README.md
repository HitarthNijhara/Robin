# modules/outlook (parked)

Step 5 uses the **Mac Mail app** route instead: see `modules/mail`. The college Microsoft 365 account is added in
System Settings → Internet Accounts → Microsoft Exchange and syncs into Mail, so no app registration or token is needed.

**Parked fallback: Microsoft Graph** (delegated `Mail.Read` / `Mail.ReadWrite` / `Mail.Send`). Only worth trying if the
Mail route ever stops working; college tenants often block third-party app consent. If it's ever built, it must use
`core/net.py` (allowlist: graph.microsoft.com), `core/secrets.py` for the token, and the same email tools and safety
gate as `modules/mail`.
