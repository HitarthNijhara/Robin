#!/usr/bin/env bash
# Automatic checks before making the repo public. Prints ✅ / ❌ per check. Changes nothing.
# Usage: bash scripts/public_audit.sh
set -u
cd "$(dirname "$0")/.." || exit 1

fails=0
ok()   { echo "✅ $1"; }
bad()  { echo "❌ $1"; fails=$((fails + 1)); }
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else bad "$name"; fi; }

echo "Robin public audit"
echo "------------------"

check "gitleaks: full git history" gitleaks git . --no-banner --redact
check "gitleaks: working tree" gitleaks dir . --no-banner --redact
check "personal info scan (emails, phones, /Users/<name>/, denylist)" uv run --frozen python scripts/check_personal_info.py

check "docs/private/ is gitignored" git check-ignore -q docs/private/x.md
check ".env is gitignored" git check-ignore -q .env

if [ -z "$(git log --all --format=%H -- 'docs/private/*' '.env' 'docs/contextrobin.md')" ]; then
  ok "docs/private, .env and contextrobin.md never appear in git history"
else
  bad "docs/private, .env or contextrobin.md appear in git history (needs a history rewrite)"
fi

if git log --all --name-only --format= | grep -Eiq '\.(db|sqlite3?|pem|key|p12|wav|mp3|mp4|m4a)$|(^|/)(storage_state.*\.json|cookies[^/]*|ChatStorage[^/]*)$'; then
  bad "user-data / key / session files found in git history"
else
  ok "no databases, keys, recordings or session files in git history"
fi

if git log --all --format='%ae%n%ce' | sort -u | grep -vq 'users.noreply.github.com$'; then
  bad "some commits use a non-noreply email: $(git log --all --format='%ae' | sort -u | grep -v noreply | sed 's/^\(...\).*@/\1…@/' | tr '\n' ' ')"
else
  ok "all commit emails are GitHub noreply addresses"
fi

if grep -rhoE '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' fixtures 2>/dev/null | grep -viqE '@([a-z0-9-]+\.)*example(\.[a-z]+)?$'; then
  bad "fixtures/ contains non-example email addresses"
else
  ok "fixtures/ emails are all @example.*"
fi

for f in README.md SECURITY.md LICENSE CONTRIBUTING.md; do
  check "$f exists" test -s "$f"
done

check "tests pass (uv run pytest)" uv run --frozen pytest -q

if command -v gh >/dev/null 2>&1; then
  concl=$(gh run list --branch main --limit 1 --json conclusion -q '.[0].conclusion' 2>/dev/null)
  if [ "$concl" = "success" ]; then ok "latest CI run on main is green"; else bad "latest CI run on main is not green (${concl:-none})"; fi
  vis=$(gh repo view --json visibility -q .visibility 2>/dev/null)
  echo "ℹ️  repo visibility right now: ${vis:-unknown}"
fi

echo "------------------"
if [ "$fails" -eq 0 ]; then
  echo "All checks passed. Next: the manual list in docs/GOING_PUBLIC.md, then flip visibility."
else
  echo "$fails check(s) failed. Fix them before going public."
fi
exit "$fails"
