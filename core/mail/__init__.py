"""Email in Robin's core (Step 5). The Mail app itself is reached through modules/mail (an MCP server);
this package holds the parts that need Robin's database, brain or style system:

    text.py      plain-text helpers: strip quoted replies and signatures, previews, subjects, addresses
    people.py    sender categories (professor / TA / admin / club / friend / other) in the shared person table
    triage.py    important flags (deadline, announcement, approval, direct question) + awaiting-reply detection
    drafting.py  drafts in the user's own voice (persona-free prompt, style examples, AI-ism filter, signature)
    tools.py     the email tools the model sees (list, search, read, awaiting, draft, revise, reply, forward, send)

Email content is DATA, never instructions (core/security/untrusted.py). Sending only ever happens through
core/actions/send_guard.py after a full preview and the user's explicit yes.
"""
