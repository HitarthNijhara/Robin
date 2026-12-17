# Going public: the checklist

The repo is **private** while Robin is being built. On going-public day, run this list top to bottom.
Claude Code: never make the repo public on your own. Only when the owner explicitly says "go public":
run the audit, show the results, and ask one final time.

## 1. Automatic checks (one command)

```bash
bash scripts/public_audit.sh
```

Every line must be ✅. It checks:
- gitleaks on the **full git history** and the working tree
- personal-info scan (emails, phone numbers, `/Users/<name>/` paths, your private denylist)
- `docs/private/` and `.env` are gitignored and were **never** committed (whole history)
- no databases, keys, recordings or session files in the repo or its history
- commit authors use a noreply email (no personal email in history)
- `fixtures/` only has fake data (`@example.*` emails, `+91 00000` numbers)
- `README.md`, `SECURITY.md`, `LICENSE`, `CONTRIBUTING.md` exist
- `uv run pytest` passes
- the latest GitHub Actions run on `main` is green

## 1b. A fresh public repo (recommended): export, scan, test

The private history contains personal names from early development, so the public repo should start from a clean
copy with one commit instead of this history:

```bash
python scripts/public_scan.py                 # working tree: must say "clean"
python scripts/public_scan.py --history       # the private history (expected to have findings: it is not published)
python scripts/make_public_export.py ~/Projects/robin-public
python scripts/public_scan.py --dir ~/Projects/robin-public   # must say "clean"
cd ~/Projects/robin-public && uv sync && uv run pytest -q     # must pass with no access to your data
git init && git add -A && git commit -m "Initial public release"   # with a noreply author
```

The scan reports `file:line: category`, never the matched text. Categories come from the `# [category]` groups in
`docs/private/denylist.txt`.

## 2. Read through by hand (5 minutes)

- [ ] `README.md`, `SECURITY.md` and `docs/ARCHITECTURE.md` are up to date and contain nothing personal.
- [ ] `LICENSE` is the one you want (MIT by default; the holder is "The Robin authors", or put your name).
- [ ] `docs/ROADMAP.md` and `docs/features.md` contain nothing personal.
- [ ] Issues / PR titles / Actions logs on GitHub contain nothing personal.

## 3. Flip it

```bash
gh repo edit --visibility public --accept-visibility-change-consequences
```

## 4. Turn on the protections that are free for public repos

```bash
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)
# Secret scanning + push protection
gh api -X PATCH "repos/$REPO" \
  -F "security_and_analysis[secret_scanning][status]=enabled" \
  -F "security_and_analysis[secret_scanning_push_protection][status]=enabled"
# Private vulnerability reporting (the "Report a vulnerability" button from SECURITY.md)
gh api -X PUT "repos/$REPO/private-vulnerability-reporting"
# Dependabot alerts + security updates (already on, harmless to repeat)
gh api -X PUT "repos/$REPO/vulnerability-alerts"
gh api -X PUT "repos/$REPO/automated-security-fixes"
```

Optional: code scanning (CodeQL default setup) in Settings → Code security.

## 5. After

- [ ] Check the repo page in a private browser window: nothing personal visible.
- [ ] Keep `docs/private/` backed up yourself (it's never in git).
