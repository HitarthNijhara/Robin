"""The real Mail app backend: JavaScript for Automation (JXA) through `osascript`, plus Spotlight for search.

Only used on a Mac with Mail set up and Automation → Mail allowed for the app running Robin. Tests use
mail_fakes.FakeMailBackend (same methods), never this.

Speed notes: every call is one `osascript` process (~0.1–0.2 s) and reads message properties in BULK
(`messages.whose(...).subject()` returns all subjects at once), which is far faster than looping. Mail's own
unified Inbox / Sent are tried first; if Mail refuses (some setups), each account's Inbox/Sent is read instead.
"""

import json
import os
import re
import subprocess
from pathlib import Path

from mail_errors import MailError, MailNotRunning, MailPermission, MailTimeout

PERMISSION_FIX = ("Robin isn't allowed to control Mail yet. Fix: System Settings → Privacy & Security → Automation → "
                  "the app you run Robin in → turn on Mail (or run  uv run robin setup mail).")

_COMMON = r"""
function boxesFor(Mail, which) {
  var re = which === 'sent' ? /^(sent|sent items|sent messages|sent mail|\[gmail\]\/sent mail)$/i : /^inbox$/i;
  var out = [];
  Mail.accounts().forEach(function (acc) {
    try { if (!acc.enabled()) return; } catch (e) {}
    try { acc.mailboxes().forEach(function (mb) { try { if (re.test(mb.name())) out.push(mb); } catch (e) {} }); }
    catch (e) {}
  });
  return out;
}
function unified(Mail, which) { return which === 'sent' ? Mail.sentMailbox : Mail.inbox; }
function eachBox(Mail, which, fn) {
  // the unified box first (one query); per-account boxes if Mail refuses it
  try { return fn(unified(Mail, which)); } catch (e) {
    var out = [];
    boxesFor(Mail, which).forEach(function (b) { try { out = out.concat(fn(b)); } catch (e2) {} });
    return out;
  }
}
function iso(d) { try { return d ? d.toISOString() : ''; } catch (e) { return ''; } }
function grab(box, q, field, wantTo, which) {
  var ms = box.messages.whose(q);
  var ids = ms.id();
  if (!ids || !ids.length) return [];
  var subj = ms.subject(), snd = ms.sender(), dt = ms[field](), rd = ms.readStatus(), rp = ms.wasRepliedTo(),
      fl = ms.flaggedStatus();
  var to = null;
  if (wantTo) { try { to = ms.toRecipients.address(); } catch (e) { to = null; } }
  var out = [];
  for (var i = 0; i < ids.length; i++) {
    out.push({id: ids[i], box: which, subject: subj[i] || '', sender: snd[i] || '', date: iso(dt[i]),
              read: !!rd[i], replied: !!rp[i], flagged: !!fl[i], to: to ? (to[i] || []) : []});
  }
  return out;
}
function findMsg(Mail, id) {
  var found = null;
  ['inbox', 'sent'].forEach(function (w) {
    if (found) return;
    var hit = eachBox(Mail, w, function (b) {
      var ms = b.messages.whose({id: id});
      return ms.id().length ? [{m: ms[0], box: w}] : [];
    });
    if (hit.length) found = hit[0];
  });
  return found;
}
"""

JS_STATUS = _COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var Mail = Application('Mail');
  var accs = Mail.accounts().map(function (x) {
    var o = {name: '', type: '', enabled: true, emails: []};
    try { o.name = x.name(); } catch (e) {}
    try { o.type = String(x.accountType()); } catch (e) {}
    try { o.enabled = x.enabled(); } catch (e) {}
    try { o.emails = x.emailAddresses(); } catch (e) {}
    return o;
  });
  var cutoff = new Date(Date.now() - a.days * 86400000);
  var recent = eachBox(Mail, 'inbox', function (b) {
    var ms = b.messages.whose({dateReceived: {_greaterThan: cutoff}});
    return ms.dateReceived().map(iso);
  });
  recent.sort();
  return JSON.stringify({accounts: accs, recent: recent.length, newest: recent.length ? recent[recent.length - 1] : ''});
}
"""

JS_HEADERS = _COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var Mail = Application('Mail');
  var field = a.box === 'sent' ? 'dateSent' : 'dateReceived';
  var cutoff = new Date(Date.now() - a.days * 86400000);
  var q = {};
  q[field] = {_greaterThan: cutoff};
  if (a.unread) q.readStatus = false;
  if (a.ids && a.ids.length) q = {_or: a.ids.map(function (i) { return {id: i}; })};
  else if (a.text) {
    var t = {_or: [{subject: {_contains: a.text}}, {sender: {_contains: a.text}}]};
    if (a.content) t._or.push({content: {_contains: a.text}});
    var d = {}; d[field] = {_greaterThan: cutoff};
    q = {_and: [d, t]};
  }
  if (a.sender) {
    var base = q; q = {_and: [base, {sender: {_contains: a.sender}}]};
  }
  var out = eachBox(Mail, a.box, function (b) { return grab(b, q, field, a.box === 'sent', a.box); });
  return JSON.stringify(out);
}
"""

JS_CONTENT = _COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var Mail = Application('Mail');
  var q = {_or: a.ids.map(function (i) { return {id: i}; })};
  var out = {};
  eachBox(Mail, a.box, function (b) {
    var ms = b.messages.whose(q);
    var ids = ms.id();
    if (!ids.length) return [];
    var c = ms.content();
    for (var i = 0; i < ids.length; i++) out[String(ids[i])] = (c[i] || '').slice(0, a.max);
    return [];
  });
  return JSON.stringify(out);
}
"""

JS_MESSAGE = _COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var Mail = Application('Mail');
  var f = findMsg(Mail, a.id);
  if (!f) return JSON.stringify(null);
  var m = f.m, o = {id: a.id, box: f.box};
  try { o.subject = m.subject(); } catch (e) { o.subject = ''; }
  try { o.sender = m.sender(); } catch (e) { o.sender = ''; }
  try { o.date = iso(f.box === 'sent' ? m.dateSent() : m.dateReceived()); } catch (e) { o.date = ''; }
  try { o.content = (m.content() || '').slice(0, a.max); } catch (e) { o.content = ''; }
  try { o.to = m.toRecipients.address(); } catch (e) { o.to = []; }
  try { o.cc = m.ccRecipients.address(); } catch (e) { o.cc = []; }
  try { o.attachments = m.mailAttachments.name(); } catch (e) { o.attachments = []; }
  try { o.read = m.readStatus(); o.replied = m.wasRepliedTo(); o.flagged = m.flaggedStatus(); } catch (e) {}
  return JSON.stringify(o);
}
"""

JS_OUTGOING = _COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var Mail = Application('Mail');
  var m = null;
  if (a.outgoing_id) {
    try { m = Mail.outgoingMessages.byId(a.outgoing_id); m.subject(); } catch (e) { m = null; }
  }
  if (m && a.recreate) { try { m.close({saving: 'no'}); } catch (e) {} m = null; }
  if (!m) {
    var orig = null;
    if (a.reply_to || a.forward_of) {
      var f = findMsg(Mail, a.reply_to || a.forward_of);
      if (!f) throw new Error('the original email is no longer in Mail');
      orig = f.m;
    }
    if (a.reply_to) m = Mail.reply(orig, {openingWindow: false, replyToAll: !!a.reply_all});
    else if (a.forward_of) m = Mail.forward(orig, {openingWindow: false});
    else { m = Mail.OutgoingMessage({visible: false}); Mail.outgoingMessages.push(m); }
    if (!a.reply_to) a.to.forEach(function (x) { m.toRecipients.push(Mail.ToRecipient({address: x})); });
    a.cc.forEach(function (x) { m.ccRecipients.push(Mail.CcRecipient({address: x})); });
  }
  m.subject = a.subject;
  m.content = a.body;
  if (a.sender) { try { m.sender = a.sender; } catch (e) {} }
  var id = 0;
  try { id = m.id(); } catch (e) {}
  if (a.action === 'send') {
    var ok = m.send();
    return JSON.stringify({status: ok === false ? 'failed' : 'sent', outgoing_id: id});
  }
  try { m.save(); } catch (e) { Mail.save(m); }
  return JSON.stringify({status: 'saved', outgoing_id: id});
}
"""


DEFAULT_TIMEOUT = 50  # below the MCP call limit (60 s), so the user gets this module's plain message


# ---------------------------------------------------------------- the user's OWN Sent folders (style profile)
# Only mailboxes named like a Sent folder, in accounts whose addresses are the user's own. Never any other folder.
_SENT_COMMON = r"""
var SENT_RE = /^(sent|sent items|sent messages|sent mail)$/i;
function sentBoxes(Mail, emails) {
  var out = [], seen = {};
  Mail.accounts().forEach(function (acc) {
    var name = '', addrs = [];
    try { if (!acc.enabled()) return; } catch (e) {}
    try { name = acc.name(); } catch (e) {}
    try { addrs = acc.emailAddresses().map(function (x) { return String(x).toLowerCase(); }); } catch (e) {}
    if (emails.length && !addrs.some(function (a) { return emails.indexOf(a) >= 0; })) return;
    function walk(mb, path, depth) {
      var n = '';
      try { n = mb.name(); } catch (e) { return; }
      var p = path ? path + '/' + n : n;
      if (SENT_RE.test(n) && !seen[name + '|' + n]) { seen[name + '|' + n] = 1; out.push({account: name, path: p, emails: addrs, box: mb}); }
      if (depth < 1) { try { mb.mailboxes().forEach(function (c) { walk(c, p, depth + 1); }); } catch (e) {} }
    }
    try { acc.mailboxes().forEach(function (mb) { walk(mb, '', 0); }); } catch (e) {}
  });
  return out;
}
function findSent(Mail, account, path) {
  var hit = sentBoxes(Mail, []).filter(function (b) { return b.account === account && b.path === path; });
  if (!hit.length) throw new Error('that Sent folder is gone');
  return hit[0].box;
}
function iso(d) { try { return d ? d.toISOString() : ''; } catch (e) { return ''; } }
"""

JS_SENT_BOXES = _SENT_COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  return JSON.stringify(sentBoxes(Application('Mail'), a.emails).map(function (b) {
    return {account: b.account, path: b.path, emails: b.emails};
  }));
}
"""

JS_SENT_INDEX = _SENT_COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var box = findSent(Application('Mail'), a.account, a.path);
  var ms = box.messages.whose({dateSent: {_greaterThan: new Date(Date.now() - a.days * 86400000)}});
  var ids = ms.id(), dt = ms.dateSent(), out = [];
  for (var i = 0; i < ids.length; i++) out.push([ids[i], iso(dt[i])]);
  return JSON.stringify(out);
}
"""

JS_SENT_BATCH = _SENT_COMMON + r"""
function run(argv) {
  var a = JSON.parse(argv[0]);
  var box = findSent(Application('Mail'), a.account, a.path);
  var ms = box.messages.whose({_or: a.ids.map(function (i) { return {id: i}; })});
  var ids = ms.id(), subj = ms.subject(), dt = ms.dateSent(), body = ms.content(), to = [];
  try { to = ms.toRecipients.address(); } catch (e) { to = []; }
  var out = [];
  for (var i = 0; i < ids.length; i++)
    out.push({id: ids[i], subject: subj[i] || '', date: iso(dt[i]), to: to[i] || [], content: (body[i] || '').slice(0, a.max)});
  return JSON.stringify(out);
}
"""


def _osascript(script: str, args: dict, timeout: float = DEFAULT_TIMEOUT) -> object:
    try:
        p = subprocess.run(["osascript", "-l", "JavaScript", "-e", script, json.dumps(args)],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise MailTimeout(f"Mail didn't answer within {int(timeout)} seconds (it is usually still syncing or "
                          "downloading an account)") from None
    except OSError as e:
        raise MailError(f"osascript didn't run: {e}") from None
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip()
        if "-1743" in err or "Not authorized" in err or "not allowed" in err.lower():
            raise MailPermission(PERMISSION_FIX)
        if "-600" in err or "isn't running" in err:
            raise MailNotRunning("Mail isn't running and couldn't be started. Open the Mail app once, then try "
                                 "again.")
        if "-1712" in err or "timed out" in err.lower():  # Apple event timeout inside Mail
            raise MailTimeout("Mail didn't answer in time (it is usually still syncing or downloading an account)")
        # never echo email text: only the error type
        raise MailError("Mail reported an error: " + re.sub(r"\s+", " ", err)[-160:])
    out = p.stdout.strip()
    return json.loads(out) if out else None


class AppleMailBackend:
    """Same methods as FakeMailBackend. Dates are ISO strings (UTC). Since the index (mail_index.py) does the reading,
    this is used for drafts and sends, and for reading only when the index can't be used (no Full Disk Access)."""

    MAX_BODY = 20000
    source = "mail app"

    def __init__(self, run=_osascript):
        self.run = run
        self._spotlight: bool | None = None
        self.index_problem = ""  # why the fast index isn't used (shown by setup / doctor)

    # ------------------------------------------------------------------ status
    def status(self, days: int = 7) -> dict:
        return self.run(JS_STATUS, {"days": days})

    # ------------------------------------------------------------------ reading
    def headers(self, box: str = "inbox", days: int = 30, unread: bool = False, text: str = "", sender: str = "",
                content: bool = False, ids: list[int] | None = None) -> list[dict]:
        return self.run(JS_HEADERS, {"box": box, "days": days, "unread": unread, "text": text, "sender": sender,
                                     "content": content, "ids": ids or []}) or []

    def contents(self, box: str, ids: list[int], max_chars: int = 4000) -> dict[str, str]:
        if not ids:
            return {}
        return self.run(JS_CONTENT, {"box": box, "ids": ids, "max": max_chars}) or {}

    def message(self, mid: int) -> dict | None:
        return self.run(JS_MESSAGE, {"id": int(mid), "max": self.MAX_BODY})

    # ------------------------------------------------------------------ Spotlight (search inside bodies, fast)
    def spotlight_ok(self) -> bool:
        if self._spotlight is None:
            try:
                p = subprocess.run(["mdfind", "-onlyin", str(Path.home() / "Library" / "Mail"), "-count",
                                    'kMDItemContentType == "com.apple.mail.emlx"'],
                                   capture_output=True, text=True, timeout=10)
                self._spotlight = p.returncode == 0 and int((p.stdout or "0").strip() or 0) > 0
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self._spotlight = False
        return self._spotlight

    def spotlight_ids(self, query: str, sender: str = "", days: int = 30, limit: int = 40) -> list[int]:
        """Message ids whose text, subject or sender match every word (Spotlight's mail index)."""
        terms = []
        for w in re.findall(r"[\w'-]{2,}", query)[:6]:
            w = w.replace('"', "")
            terms.append(f'(kMDItemTextContent == "*{w}*"cdw || kMDItemSubject == "*{w}*"cdw || '
                         f'kMDItemAuthors == "*{w}*"cdw)')
        if sender:
            s = sender.replace('"', "")
            terms.append(f'(kMDItemAuthors == "*{s}*"cdw || kMDItemAuthorEmailAddresses == "*{s}*"cdw)')
        q = " && ".join(['kMDItemContentType == "com.apple.mail.emlx"',
                         f"kMDItemContentCreationDate >= $time.today(-{int(days)})", *terms])
        try:
            p = subprocess.run(["mdfind", "-onlyin", str(Path.home() / "Library" / "Mail"), q],
                               capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return []
        ids = []
        for line in p.stdout.splitlines():
            m = re.search(r"/(\d+)(?:\.partial)?\.emlx$", line)
            if m:
                ids.append(int(m.group(1)))
        return ids[:limit]

    # ------------------------------------------------------------------ own Sent folders, in small batches
    def sent_boxes(self, own: list[str]) -> list[dict]:
        return self.run(JS_SENT_BOXES, {"emails": [a.lower() for a in own]}) or []

    def sent_index(self, account: str, path: str, days: int, timeout: float = 60) -> list[list]:
        return self.run(JS_SENT_INDEX, {"account": account, "path": path, "days": int(days)}, timeout) or []

    def sent_batch(self, account: str, path: str, ids: list[int], timeout: float = 90) -> list[dict]:
        return self.run(JS_SENT_BATCH, {"account": account, "path": path, "ids": ids, "max": 6000}, timeout) or []

    # ------------------------------------------------------------------ writing (never called before the user's yes)
    def outgoing(self, action: str, draft: dict) -> dict:
        args = {"action": action, "to": draft.get("to") or [], "cc": draft.get("cc") or [],
                "subject": draft.get("subject", ""), "body": draft.get("body", ""), "sender": draft.get("sender", ""),
                "reply_to": int(draft.get("reply_to") or 0), "forward_of": int(draft.get("forward_of") or 0),
                "reply_all": bool(draft.get("reply_all")), "outgoing_id": int(draft.get("outgoing_id") or 0),
                "recreate": bool(draft.get("recreate"))}
        return self.run(JS_OUTGOING, args) or {"status": "failed"}


def real_backend():
    """Mail's local index for reading (fast) + the Mail app for drafts and sends. If the index can't be used (Full
    Disk Access off, unknown layout), everything goes through the Mail app (slower, small batches)."""
    if os.uname().sysname != "Darwin":
        raise MailError("the Mail module only works on macOS")
    from mail_index import EnvelopeIndex, IndexMailBackend, IndexUnavailable

    app = AppleMailBackend()
    try:
        index = EnvelopeIndex()
        index.check()
        return IndexMailBackend(index, app)
    except IndexUnavailable as e:
        app.index_problem = e.kind
        return app
