#!/usr/bin/env python3
"""dh-reply-consumer — Digital Harbor tenant adapter for mailwatch-core.

Consumes mailwatch.v1 watcher events, correlates inbound mail to console
send receipts, applies the deterministic pre-classification taxonomy from
the approved reply-loop design (bounce / autoresponder-noise / strict
opt-out / human reply), and emits:

  - dh-reply-intake.v1 append-only intake rows (proposed facts)
  - a provisional console-local suppression cache (the send gate fails
    closed on it; registry/suppressions.yaml remains the authority)
  - Gotify notifications: priority 8 for hot human replies and strict
    opt-outs, normal priority for bounces/noise/review backlog

It never writes registry state, never touches Twenty, never replies to a
prospect, and never mutates the mailbox.
"""

import email
import email.utils
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import mailparse

SCHEMA = "dh-reply-intake.v1"
CONFIG_PATH = Path(os.environ.get("DH_REPLY_CONSUMER_CONFIG", "/etc/dh-reply-consumer/config.json"))

# Strict, high-precision opt-out phrases only (design §6.3).
OPTOUT_EMAIL_PHRASES = (
    "stop emailing me", "do not email me", "don't email me", "dont email me",
    "do not e-mail me", "don't e-mail me", "stop sending me emails",
    "stop sending me email", "remove me from your list",
    "take me off your list", "take me off the list", "unsubscribe",
    "no more emails", "no more email",
)
OPTOUT_ALL_CONTACT_PHRASES = (
    "do not contact me", "don't contact me", "dont contact me",
    "never contact me", "stop contacting me", "do not reach out",
    "don't reach out", "never reach out", "leave me alone",
    "do not call me", "don't call me", "lose my number",
)
# Words that make a matched line conditional/quotational, not a refusal.
OPT_OUT_GUARD = re.compile(r"(\?|\bif\b|\bwhat if\b|\bcan i\b|\bhow do i\b|\byou (said|wrote)|\bi can reply\b|\breply to opt)", re.IGNORECASE)


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def log(level, msg, **fields):
    print(json.dumps({"ts": utc_now_iso(), "level": level, "component": "dh-reply-consumer",
                      "msg": msg, **fields}, sort_keys=True), flush=True)


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path, row):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def intake_id_for(watcher_event_id):
    digest = hashlib.sha256(f"{SCHEMA}:{watcher_event_id}".encode("utf-8")).hexdigest()[:24]
    return f"dhi_{digest}"


# ---------------------------------------------------------------- receipts

def load_receipts(path):
    """Latest state per receipt_id; accepted/manual rows only for correlation."""
    receipts = {}
    damaged = False
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return receipts, damaged
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            damaged = True
            continue
        rid = row.get("receipt_id")
        if not rid:
            continue
        state = row.get("attempt_state")
        if state in {"accepted", "manual"} or (not state and row.get("slug")):
            existing = receipts.get(rid)
            # keep the row carrying the most outbound metadata
            if existing is None or row.get("outbound_message_id"):
                receipts[rid] = row
    return receipts, damaged


def load_draft_subjects(drafts_dir):
    """slug -> normalized subject, from the console draft frontmatter."""
    subjects = {}
    root = Path(drafts_dir)
    if not root.is_dir():
        return subjects
    for path in sorted(root.glob("*.md")):
        try:
            parts = path.read_text(encoding="utf-8").split("---", 2)
        except OSError:
            continue
        slug = path.stem
        subject = ""
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip() == "subject":
                    subject = value.strip().strip('"')
                    break
                if sep and key.strip() == "slug":
                    slug = value.strip() or slug
        subjects[slug] = mailparse.normalize_subject(subject)
    return subjects


def recipient_ts(row):
    for key in ("accepted_at", "ts", "created_at"):
        value = row.get(key)
        if value:
            try:
                return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except ValueError:
                continue
    return None


def correlate(event, receipts, draft_subjects, grace_days=7):
    """Deterministic correlation per design §6.2.

    Returns (proposed_slug, receipt_id, correlation, confidence,
             matched_outbound_message_id_hash, notes).
    """
    candidates = []

    # rule 1: exact receipt-bound thread id
    thread_hashes = set(event.get("in_reply_to_hashes") or []) | set(event.get("references_hashes") or [])
    if thread_hashes:
        for rid, rec in receipts.items():
            outbound = rec.get("outbound_message_id")
            if not outbound:
                continue
            outbound_hash = mailparse.message_id_hash(outbound)
            if outbound_hash and outbound_hash in thread_hashes:
                candidates.append((rec, "message-id", "high", outbound_hash))

    report = event.get("delivery_report") or {}
    if not candidates:
        # rule 2: structured bounce evidence only
        orig_hash = report.get("original_message_id_hash") or ""
        if orig_hash:
            for rid, rec in receipts.items():
                outbound = rec.get("outbound_message_id")
                if outbound and mailparse.message_id_hash(outbound) == orig_hash:
                    candidates.append((rec, "delivery-report-original-id", "high", orig_hash))
        final_hash = report.get("final_recipient_hash") or ""
        if not candidates and final_hash:
            for rid, rec in receipts.items():
                if mailparse.address_hash(rec.get("recipient", "")) == final_hash:
                    candidates.append((rec, "delivery-report-recipient", "medium-high", ""))

    if not candidates:
        sender = event.get("from_hash") or ""
        sender_matches = [rec for rid, rec in receipts.items()
                          if sender and mailparse.address_hash(rec.get("recipient", "")) == sender]
        if sender_matches:
            subject = event.get("subject_normalized") or ""
            subject_matched = [rec for rec in sender_matches
                               if subject and draft_subjects.get(rec.get("slug", "")) == subject]
            if subject_matched:
                for rec in subject_matched:
                    candidates.append((rec, "recipient-subject", "medium-high", ""))
            else:
                # rule 4: sender + active window (acceptance -> deadline + grace)
                now = datetime.now(timezone.utc)
                for rec in sender_matches:
                    start = recipient_ts(rec)
                    deadline = rec.get("deadline_date") or rec.get("expires") or ""
                    try:
                        end = date.fromisoformat(str(deadline)[:10]) + timedelta(days=grace_days)
                        end_dt = datetime.combine(end, datetime.max.time(), tzinfo=timezone.utc)
                    except ValueError:
                        end_dt = None
                    if start and end_dt and start <= now <= end_dt:
                        candidates.append((rec, "recipient-window", "medium", ""))
                    elif start:
                        candidates.append((rec, "recipient-outside-window", "low", ""))

    if not candidates:
        return None, "", "uncorrelated", "none", "", "no receipt match"
    unique = {}
    for rec, corr, conf, mid_hash in candidates:
        key = rec.get("receipt_id")
        rank = {"high": 3, "medium-high": 2, "medium": 1, "low": 0}
        if key not in unique or rank.get(conf, 0) > rank.get(unique[key][1], 0):
            unique[key] = (rec, conf, corr, mid_hash)
    if len(unique) > 1:
        slugs = sorted({rec.get("slug", "") for rec, *_ in unique.values()})
        return None, "", "correlation-conflict", "low", "", f"multiple receipts plausible: {slugs}"
    rec, conf, corr, mid_hash = next(iter(unique.values()))
    return rec.get("slug"), rec.get("receipt_id"), corr, conf, mid_hash, ""


# ---------------------------------------------------------------- classify

def detect_optout(text):
    """Strict unquoted opt-out detection. Returns (scope, phrase) or None.

    scope: 'email' | 'all-contact' | 'ambiguous' (phrase-like but guarded —
    still fail-closed, classification becomes unclear/needs-review).
    """
    top = text or ""
    for line in top.splitlines():
        stripped = line.strip().lower()
        if not stripped:
            continue
        guarded = bool(OPT_OUT_GUARD.search(line))
        for phrase in OPTOUT_ALL_CONTACT_PHRASES:
            if phrase in stripped:
                return ("ambiguous", phrase) if guarded else ("all-contact", phrase)
        for phrase in OPTOUT_EMAIL_PHRASES:
            if phrase in stripped:
                return ("ambiguous", phrase) if guarded else ("email", phrase)
    return None


def preclassify(event):
    """Deterministic classes only. Returns (class, subtype, evidence)."""
    facts = event.get("header_facts") or {}
    report = event.get("delivery_report") or {}
    ctype = str(facts.get("content_type") or "")

    if facts.get("mailer_daemon") or "report" in ctype or report.get("status"):
        status = str(report.get("status") or "")
        action = str(report.get("action") or "")
        # RFC 3464: a 5.x.y status or action=failed is a permanent failure —
        # fail closed to "hard" so a permanent bounce can never be dropped
        # as merely "unknown" (the deployed gap that let dead addresses stay
        # sendable). 4.x.y / action=delayed is soft; anything else stays
        # reviewable as unknown rather than guessed.
        if status.startswith("5") or action == "failed":
            btype = "hard"
        elif status.startswith("4") or action == "delayed":
            btype = "soft"
        else:
            btype = "unknown"
        return "bounce", btype, "delivery report / mailer-daemon structure"

    auto = facts.get("auto_submitted")
    precedence = str(facts.get("precedence") or "")
    if auto and auto != "no":
        return "noise", "autoresponder", f"Auto-Submitted: {auto}"
    if precedence in {"bulk", "list", "junk"} or facts.get("list_id"):
        return "noise", "bulk", f"Precedence: {precedence or 'list-id'}"

    excerpt = event.get("plaintext_excerpt") or ""
    optout = detect_optout(excerpt)
    if optout:
        scope, phrase = optout
        if scope == "ambiguous":
            return "unclear", "needs-review", f"guarded opt-out phrase: {phrase!r} (fail-closed)"
        return "opt-out", scope, f"strict opt-out phrase: {phrase!r}"

    return "human-reply", "", "no mechanical class matched"



def notify_allowed(correlation):
    """Uncorrelated inbound is intake-only: newsletters, cold spam and
    misfiled list mail must never page as if they were prospect replies.
    Correlation to a DH send (any mechanism, including conflict) is what
    makes a notification meaningful."""
    return correlation != "uncorrelated"


# ---------------------------------------------------------------- consumer

class Consumer:
    def __init__(self, config):
        self.config = config
        self.state_dir = Path(config["state_dir"])
        self.state_file = self.state_dir / "consumer-state.json"
        self.intake_file = Path(config["intake_file"])
        self.suppression_file = Path(config["suppression_cache"])
        self.spool_file = Path(config.get("notification_spool", self.state_dir / "notifications.jsonl"))
        self.heartbeat_file = Path(config["heartbeat_file"])
        self.state = {"processed_events": {}, "processed_message_hashes": {},
                      "dead_letter_lines": {}, "polls": 0, "last_error": ""}
        try:
            loaded = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.state.update(loaded)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass
        self.poll_interval = float(config.get("poll_interval_seconds", 15))

    def save_state(self):
        # bound the dedupe maps; watcher event ids are timestamp-ish ordered
        for key, cap in (("processed_events", 20000), ("processed_message_hashes", 20000),
                         ("dead_letter_lines", 5000)):
            mapping = self.state.get(key) or {}
            if len(mapping) > cap:
                self.state[key] = dict(list(mapping.items())[-cap:])
        self.state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write(self.state_file, json.dumps(self.state, indent=1, sort_keys=True) + "\n")

    # ---------------- notify ----------------

    def notify(self, title, message, priority):
        token_file = Path(self.config.get("gotify_token_file", "/secrets/gotify-token"))
        url = self.config.get("gotify_url", "")
        payload = {"title": title, "message": message, "priority": priority,
                   "queued_at": utc_now_iso()}
        try:
            token = token_file.read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
        if not token or not url:
            log("warn", "gotify token/url absent; spooling notification", title=title)
            append_jsonl(self.spool_file, {**payload, "delivered": False})
            return False
        try:
            data = urllib.parse.urlencode(payload).encode()
            req = urllib.request.Request(url, data=data, headers={"X-Gotify-Key": token})
            urllib.request.urlopen(req, timeout=10).read()
            return True
        except Exception as exc:
            log("error", "gotify post failed; spooling", error=str(exc)[:200])
            append_jsonl(self.spool_file, {**payload, "delivered": False,
                                           "error": exc.__class__.__name__})
            return False

    # ---------------- suppression ----------------

    def write_suppression(self, holds):
        doc = {
            "schema": "dh-reply-suppression-cache.v1",
            "generated_at": utc_now_iso(),
            "source": "dh-reply-consumer (provisional; registry/suppressions.yaml is authority)",
            "suppressions": sorted(holds.values(), key=lambda e: (e.get("slug") or "", e.get("recipient_sha256") or "")),
        }
        atomic_write(self.suppression_file, json.dumps(doc, indent=1, sort_keys=True) + "\n")

    def current_holds(self):
        try:
            doc = json.loads(self.suppression_file.read_text(encoding="utf-8"))
            entries = doc.get("suppressions", []) if isinstance(doc, dict) else []
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            entries = []
        return {f"{e.get('recipient_sha256')}|{e.get('scope')}|{e.get('entity_scope')}|{e.get('slug','')}": e
                for e in entries if isinstance(e, dict)}

    def add_hold(self, holds, recipient_hash, scope, entity_scope, reason, slug, event_id):
        if not recipient_hash:
            return False
        key = f"{recipient_hash}|{scope}|{entity_scope}|{slug or ''}"
        if key in holds:
            return False
        holds[key] = {
            "recipient_sha256": recipient_hash,
            "scope": scope,
            "entity_scope": entity_scope,
            "reason": reason,
            "slug": slug or "",
            "active": True,
            "provisional": True,
            "source_event_id": event_id,
            "created_at": utc_now_iso(),
        }
        return True

    # ---------------- main pass ----------------

    def process_event(self, event, receipts, draft_subjects):
        event_id = event.get("event_id", "")
        slug, receipt_id, correlation, confidence, mid_hash, note = correlate(
            event, receipts, draft_subjects, int(self.config.get("active_window_grace_days", 7)))
        pre, subtype, evidence = preclassify(event)
        test = False
        if receipt_id and receipt_id in receipts:
            rec = receipts[receipt_id]
            test = bool(rec.get("test") or rec.get("exclude_from_prospect_state"))

        hot = pre in {"human-reply"} or (pre == "opt-out")
        fail_closed = pre == "opt-out" or (pre == "unclear" and "opt-out" in evidence) or (pre == "bounce" and subtype == "hard")
        row = {
            "schema": SCHEMA,
            "intake_id": intake_id_for(event_id),
            "watcher_event_id": event_id,
            "received_at": event.get("received_at") or utc_now_iso(),
            "proposed_slug": slug,
            "proposed_receipt_id": receipt_id or None,
            "correlation": correlation,
            "correlation_confidence": confidence,
            "correlation_note": note,
            "matched_outbound_message_id_hash": mid_hash or None,
            "sender_sha256": event.get("from_hash"),
            # the address that actually failed, from the delivery-status part —
            # the sender of a bounce is the mailer-daemon, never the prospect.
            # The importer keys hard-bounce suppression on this hash.
            "final_recipient_sha256": (event.get("delivery_report") or {}).get("final_recipient_hash") or None,
            "subject": event.get("subject", ""),
            "preclassification": pre,
            "preclassification_subtype": subtype or None,
            "preclassification_evidence": evidence,
            "plaintext_excerpt": (event.get("plaintext_excerpt") or "")[:1000],
            "content_ref": f"mailwatch.v1:{event_id}",
            "content_sha256": event.get("plaintext_hash"),
            "safety": {"hot_notify": hot, "fail_closed_email": fail_closed},
            "test": test,
            "parse_warnings": event.get("parse_warnings") or [],
        }
        append_jsonl(self.intake_file, row)

        # provisional protective holds (console gate fails closed on these)
        holds = self.current_holds()
        changed = False
        sender_hash = event.get("from_hash")
        if pre == "opt-out":
            entity = "prospect" if subtype == "all-contact" else "address"
            scope = "all-contact" if subtype == "all-contact" else "email"
            changed |= self.add_hold(holds, sender_hash, scope, entity, "opt-out", slug, event_id)
        elif pre == "unclear" and "opt-out" in evidence:
            changed |= self.add_hold(holds, sender_hash, "email", "address", "opt-out-ambiguous", slug, event_id)
        elif pre == "bounce" and subtype == "hard":
            target = sender_hash
            report = event.get("delivery_report") or {}
            target = report.get("final_recipient_hash") or target
            changed |= self.add_hold(holds, target, "email", "address", "hard-bounce", slug, event_id)
        if changed:
            self.write_suppression(holds)

        # notifications
        cockpit = self.config.get("cockpit_base", "")
        link = f"{cockpit}/replies" if cockpit else "/replies"
        linked = slug or "unlinked"
        if not notify_allowed(correlation):
            pass  # intake row only — reviewable in cockpit, never a push
        elif pre == "human-reply":
            self.notify(f"Human reply — {linked}",
                        f"correlation: {correlation} ({confidence})\nsubject: {row['subject'][:120]}\n"
                        f"watcher: {event_id}\n{link}", 8)
        elif pre == "opt-out":
            self.notify(f"Opt-out ({subtype}) — {linked}",
                        f"strict opt-out evidence; suppression hold active\n"
                        f"watcher: {event_id}\n{link}", 8)
        elif pre == "unclear" and "opt-out" in evidence:
            self.notify(f"Ambiguous opt-out — {linked}",
                        f"guarded opt-out phrase; provisional hold active pending review\n"
                        f"watcher: {event_id}\n{link}", 5)
        elif pre == "bounce":
            self.notify(f"Bounce ({subtype}) — {linked}",
                        f"{evidence}\nwatcher: {event_id}\n{link}", 5)
        elif correlation in {"uncorrelated", "correlation-conflict"}:
            self.notify(f"Inbound mail awaiting review — {correlation}",
                        f"subject: {row['subject'][:120]}\nwatcher: {event_id}\n{link}", 5)
        log("info", "intake row written", intake_id=row["intake_id"], event_id=event_id,
            pre=pre, correlation=correlation, confidence=confidence, slug=slug or "unlinked")
        return row

    def poll_once(self):
        events_path = Path(self.config["watcher_events"])
        receipts, _damaged = load_receipts(self.config["receipt_log"])
        # Self-mail can never be a prospect reply: any receipt addressed to
        # the monitored account is excluded from correlation so it can
        # never seed a match (the sendpath self-test receipt caused a
        # false "Human reply" storm via the sender+window rule).
        self_hash = mailparse.address_hash(self.config.get("account", ""))
        if self_hash:
            dropped = sorted(rid for rid, rec in receipts.items()
                             if mailparse.address_hash(rec.get("recipient", "")) == self_hash)
            for rid in dropped:
                del receipts[rid]
            if dropped and dropped != getattr(self, "_last_self_dropped", None):
                log("info", "self-addressed receipts excluded from correlation",
                    count=len(dropped), receipt_ids=dropped)
            self._last_self_dropped = dropped
        draft_subjects = load_draft_subjects(self.config.get("drafts_dir", ""))
        try:
            lines = events_path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return 0
        processed = self.state["processed_events"]
        msg_hashes = self.state["processed_message_hashes"]
        dead = self.state["dead_letter_lines"]
        last_index = len(lines) - 1
        new_rows = 0
        skipped_self = 0
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            line_key = hashlib.sha256(line.encode("utf-8")).hexdigest()[:24]
            if line_key in dead:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                if index == last_index:
                    continue  # torn tail — retry next pass
                log("warn", "malformed non-final watcher line; dead-lettered", line=index)
                dead[line_key] = utc_now_iso()
                continue
            if not isinstance(event, dict) or event.get("schema") != "mailwatch.v1":
                if index == last_index:
                    continue
                dead[line_key] = utc_now_iso()
                continue
            event_id = event.get("event_id", "")
            if not event_id or event_id in processed:
                continue
            msg_key = event.get("message_id_hash") or event.get("plaintext_hash") or ""
            if msg_key and msg_key in msg_hashes:
                processed[event_id] = utc_now_iso()
                continue
            # Mail sent by the monitored account to itself is never a
            # prospect reply: no intake row, no suppression, no notify.
            if self_hash and event.get("from_hash") == self_hash:
                skipped_self += 1
                processed[event_id] = utc_now_iso()
                if msg_key:
                    msg_hashes[msg_key] = event_id
                continue
            self.process_event(event, receipts, draft_subjects)
            processed[event_id] = utc_now_iso()
            if msg_key:
                msg_hashes[msg_key] = event_id
            new_rows += 1
        if skipped_self:
            log("info", "skipped self-addressed inbound events", count=skipped_self)
        return new_rows

    def write_health(self, state="healthy"):
        doc = {"schema": "dh-reply-consumer-heartbeat.v1", "ts": utc_now_iso(),
               "state": state, "polls": self.state.get("polls", 0),
               "processed_events": len(self.state.get("processed_events") or {}),
               "last_error": self.state.get("last_error", "")}
        atomic_write(self.heartbeat_file, json.dumps(doc, indent=1, sort_keys=True) + "\n")

    def run(self):
        log("info", "dh-reply-consumer starting")
        while True:
            state = "healthy"
            try:
                self.poll_once()
                self.state["last_error"] = ""
            except Exception as exc:
                state = "sink-error"
                self.state["last_error"] = f"{exc.__class__.__name__}: {str(exc)[:200]}"
                log("error", "consumer pass failed", error=self.state["last_error"])
            self.state["polls"] = self.state.get("polls", 0) + 1
            self.save_state()
            self.write_health(state)
            time.sleep(self.poll_interval)


# ---------------------------------------------------------------- self test

def self_test():
    import tempfile
    results = []
    receipts = {
        "01RCPT00000000000000000AAA": {
            "receipt_id": "01RCPT00000000000000000AAA", "slug": "fixture-heating",
            "recipient": "Andy <andy@fixture-heating.example>", "attempt_state": "accepted",
            "outbound_message_id": "<01RCPT00000000000000000AAA@mydigitalharbor.com>",
            "accepted_at": "2026-12-21T18:00:00Z", "deadline_date": "2027-01-18",
        },
        "01RCPT00000000000000000BBB": {
            "receipt_id": "01RCPT00000000000000000BBB", "slug": "fixture-cooling",
            "recipient": "sam@fixture-cooling.example", "attempt_state": "accepted",
            "accepted_at": "2026-12-21T18:00:00Z", "deadline_date": "2027-01-18",
        },
    }
    subjects = {"fixture-heating": "draft site for reliable heating",
                "fixture-cooling": "your website demo"}

    thread_event = {"event_id": "mw_" + "1" * 24, "in_reply_to_hashes": [],
                    "references_hashes": [mailparse.message_id_hash("<01RCPT00000000000000000AAA@mydigitalharbor.com>")],
                    "from_hash": mailparse.address_hash("andy@fixture-heating.example"),
                    "subject_normalized": "draft site for reliable heating", "delivery_report": {}}
    slug, rid, corr, conf, mid, _ = correlate(thread_event, receipts, subjects)
    results.append(("rule1 exact thread id", slug == "fixture-heating" and corr == "message-id" and conf == "high", f"{slug} {corr} {conf}"))

    sender_subject = dict(thread_event)
    sender_subject["references_hashes"] = []
    sender_subject["in_reply_to_hashes"] = []
    slug, rid, corr, conf, mid, _ = correlate(sender_subject, receipts, subjects)
    results.append(("rule3 sender+subject", slug == "fixture-heating" and corr == "recipient-subject" and conf == "medium-high", f"{slug} {corr}"))

    window_event = {"event_id": "mw_2", "in_reply_to_hashes": [], "references_hashes": [],
                    "from_hash": mailparse.address_hash("sam@fixture-cooling.example"),
                    "subject_normalized": "unrelated question", "delivery_report": {}}
    slug, rid, corr, conf, mid, _ = correlate(window_event, receipts, subjects)
    results.append(("rule4 sender+window", slug == "fixture-cooling" and corr == "recipient-window" and conf == "medium", f"{slug} {corr} {conf}"))

    stranger = dict(window_event)
    stranger["from_hash"] = mailparse.address_hash("nobody@stranger.example")
    slug, rid, corr, conf, mid, _ = correlate(stranger, receipts, subjects)
    results.append(("rule5 uncorrelated", slug is None and corr == "uncorrelated", corr))

    bounce_event = {"event_id": "mw_3", "in_reply_to_hashes": [], "references_hashes": [],
                    "from_hash": mailparse.address_hash("mailer-daemon@mx.example"),
                    "delivery_report": {"original_message_id_hash": mailparse.message_id_hash("<01RCPT00000000000000000AAA@mydigitalharbor.com>"),
                                        "final_recipient_hash": "", "status": "5.1.1", "action": "failed"}}
    slug, rid, corr, conf, mid, _ = correlate(bounce_event, receipts, subjects)
    results.append(("rule2 report original id", slug == "fixture-heating" and corr == "delivery-report-original-id", f"{slug} {corr}"))

    # address-based bounce correlation: the bounce carries no thread ids and
    # no embedded original Message-ID — the Final-Recipient alone must still
    # find the receipt that sent to that address.
    bounce_addr = {"event_id": "mw_3b", "in_reply_to_hashes": [], "references_hashes": [],
                   "from_hash": mailparse.address_hash("mailer-daemon@mx.example"),
                   "delivery_report": {"original_message_id_hash": "",
                                       "final_recipient_hash": mailparse.address_hash("sam@fixture-cooling.example"),
                                       "status": "5.1.1", "action": "failed"}}
    slug, rid, corr, conf, mid, _ = correlate(bounce_addr, receipts, subjects)
    results.append(("rule2b report final-recipient address",
                    slug == "fixture-cooling" and corr == "delivery-report-recipient" and conf == "medium-high",
                    f"{slug} {corr} {conf}"))

    e = {"header_facts": {"mailer_daemon": True, "content_type": "multipart/report"},
         "delivery_report": {"status": "5.1.1"}, "plaintext_excerpt": ""}
    pre, sub, _ = preclassify(e)
    results.append(("bounce class hard", pre == "bounce" and sub == "hard", f"{pre}/{sub}"))
    e = {"header_facts": {"mailer_daemon": True, "content_type": "multipart/mixed"},
         "delivery_report": {"status": "", "action": "failed"}, "plaintext_excerpt": ""}
    pre, sub, _ = preclassify(e)
    results.append(("action=failed without status is hard", pre == "bounce" and sub == "hard", f"{pre}/{sub}"))
    e = {"header_facts": {"mailer_daemon": True},
         "delivery_report": {"status": "4.2.2", "action": "delayed"}, "plaintext_excerpt": ""}
    pre, sub, _ = preclassify(e)
    results.append(("bounce class soft", pre == "bounce" and sub == "soft", f"{pre}/{sub}"))
    e = {"header_facts": {"auto_submitted": "auto-replied"}, "delivery_report": {}, "plaintext_excerpt": "out of office"}
    pre, sub, _ = preclassify(e)
    results.append(("autoresponder class", pre == "noise" and sub == "autoresponder", f"{pre}/{sub}"))
    e = {"header_facts": {}, "delivery_report": {}, "plaintext_excerpt": "Looks great!\nPlease do not email me again."}
    pre, sub, _ = preclassify(e)
    results.append(("strict opt-out", pre == "opt-out" and sub == "email", f"{pre}/{sub}"))
    e = {"header_facts": {}, "delivery_report": {}, "plaintext_excerpt": "Never contact me again."}
    pre, sub, _ = preclassify(e)
    results.append(("all-contact opt-out", pre == "opt-out" and sub == "all-contact", f"{pre}/{sub}"))
    e = {"header_facts": {}, "delivery_report": {}, "plaintext_excerpt": "What if I say don't email me?"}
    pre, sub, _ = preclassify(e)
    results.append(("guarded opt-out -> unclear", pre == "unclear", f"{pre}/{sub}"))
    e = {"header_facts": {}, "delivery_report": {}, "plaintext_excerpt": "Yes, tell me more about it."}
    pre, sub, _ = preclassify(e)
    results.append(("human reply", pre == "human-reply", f"{pre}/{sub}"))

    with tempfile.TemporaryDirectory(prefix="dh-consumer-test-") as td:
        tmp = Path(td)
        (tmp / "watcher").mkdir()
        cfg = {
            "watcher_events": str(tmp / "watcher" / "dh.jsonl"),
            "receipt_log": str(tmp / "sent-log.jsonl"),
            "drafts_dir": str(tmp / "drafts"),
            "state_dir": str(tmp / "consumer"),
            "intake_file": str(tmp / "handoff" / "intake.jsonl"),
            "suppression_cache": str(tmp / "handoff" / "suppressions.json"),
            "heartbeat_file": str(tmp / "consumer" / "heartbeat.json"),
            "notification_spool": str(tmp / "consumer" / "spool.jsonl"),
            "gotify_url": "", "gotify_token_file": str(tmp / "missing-token"),
            "cockpit_base": "https://sendbench.paynepride.com",
            "poll_interval_seconds": 1,
            "account": "nic@mydigitalharbor.com",
        }
        (tmp / "drafts").mkdir()
        (tmp / "drafts" / "fixture-heating.md").write_text("---\nslug: fixture-heating\nsubject: \"draft site for Reliable Heating\"\n---\nbody\n", encoding="utf-8")
        (tmp / "drafts" / "fixture-cooling.md").write_text("---\nslug: fixture-cooling\nsubject: \"your website demo\"\n---\nbody\n", encoding="utf-8")
        receipt_rows = [
            {"receipt_id": r["receipt_id"], "slug": r["slug"], "recipient": r["recipient"],
             "attempt_state": "accepted", "accepted_at": r.get("accepted_at", ""),
             "deadline_date": r.get("deadline_date", ""),
             "outbound_message_id": r.get("outbound_message_id", ""),
             "test": False, "exclude_from_prospect_state": False}
            for r in receipts.values()]
        # A receipt addressed to the monitored account (the sendpath
        # self-test shape) must never seed a correlation.
        receipt_rows.append({
            "receipt_id": "01SELFTEST0000000000000000", "slug": "sendpath-self-test",
            "recipient": "nic@mydigitalharbor.com", "attempt_state": "accepted",
            "accepted_at": "2026-12-19T00:00:00Z", "deadline_date": "2027-01-16",
            "outbound_message_id": "<01SELFTEST0000000000000000@mydigitalharbor.com>",
            "test": True, "exclude_from_prospect_state": True})
        (tmp / "sent-log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in receipt_rows), encoding="utf-8")

        events = [
            dict(thread_event, received_at="2026-12-21T20:00:00Z", subject="Re: draft site",
                 plaintext_excerpt="Yes tell me more", plaintext_hash=mailparse.sha256_prefixed("yes"),
                 message_id_hash=mailparse.message_id_hash("<r1@x>"), header_facts={}, parse_warnings=[]),
            {"event_id": "mw_optout1", "in_reply_to_hashes": [], "references_hashes": [],
             "from_hash": mailparse.address_hash("sam@fixture-cooling.example"),
             "subject_normalized": "your website demo", "subject": "Re: your website demo",
             "received_at": "2026-12-21T20:01:00Z",
             "plaintext_excerpt": "Take me off your list.", "plaintext_hash": mailparse.sha256_prefixed("x"),
             "message_id_hash": mailparse.message_id_hash("<r2@x>"), "header_facts": {},
             "delivery_report": {}, "parse_warnings": []},
            {"event_id": "mw_bounce1", "in_reply_to_hashes": [], "references_hashes": [],
             "from_hash": mailparse.address_hash("mailer-daemon@mx.example"),
             "subject": "Undelivered", "subject_normalized": "undelivered",
             "received_at": "2026-12-21T20:02:00Z", "plaintext_excerpt": "", "plaintext_hash": mailparse.sha256_prefixed("y"),
             "message_id_hash": mailparse.message_id_hash("<r3@x>"),
             "header_facts": {"mailer_daemon": True, "content_type": "multipart/report"},
             "delivery_report": {"final_recipient_hash": mailparse.address_hash("ghost-addr@unknown.example"),
                                 "original_message_id_hash": "", "status": "5.1.1", "action": "failed"},
             "parse_warnings": []},
            # self-mail: sent by the monitored account to itself — must be
            # skipped wholesale (no intake row, no notify).
            {"event_id": "mw_self1", "in_reply_to_hashes": [], "references_hashes": [],
             "from_hash": mailparse.address_hash("nic@mydigitalharbor.com"),
             "subject": "self-test probe", "subject_normalized": "self-test probe",
             "received_at": "2026-12-21T20:03:00Z", "plaintext_excerpt": "probe",
             "plaintext_hash": mailparse.sha256_prefixed("z"),
             "message_id_hash": mailparse.message_id_hash("<self1@x>"), "header_facts": {},
             "delivery_report": {}, "parse_warnings": []},
            # a DSN naming the monitored address must not correlate to the
            # self-addressed receipt (receipt exclusion, not event skip).
            {"event_id": "mw_bounce_self", "in_reply_to_hashes": [], "references_hashes": [],
             "from_hash": mailparse.address_hash("mailer-daemon@mx.example"),
             "subject": "Undelivered", "subject_normalized": "undelivered",
             "received_at": "2026-12-21T20:04:00Z", "plaintext_excerpt": "",
             "plaintext_hash": mailparse.sha256_prefixed("w"),
             "message_id_hash": mailparse.message_id_hash("<r4@x>"),
             "header_facts": {"mailer_daemon": True, "content_type": "multipart/report"},
             "delivery_report": {"final_recipient_hash": mailparse.address_hash("nic@mydigitalharbor.com"),
                                 "original_message_id_hash": "", "status": "5.1.1", "action": "failed"},
             "parse_warnings": []},
        ]
        Path(cfg["watcher_events"]).write_text("".join(json.dumps({**e, "schema": "mailwatch.v1", "tenant_hint": "dh", "account": "a", "folder": "INBOX", "uidvalidity": "1", "uid": "1", "to_hashes": [], "in_reply_to_hashes": e.get("in_reply_to_hashes", []), "references_hashes": e.get("references_hashes", []), "raw_ref": "", "attachment_count": 0}) + "\n" for e in events), encoding="utf-8")

        consumer = Consumer(cfg)
        count1 = consumer.poll_once()
        count2 = consumer.poll_once()
        intake_lines = [json.loads(l) for l in Path(cfg["intake_file"]).read_text().splitlines() if l.strip()]
        supp = json.loads(Path(cfg["suppression_cache"]).read_text())
        spool = [json.loads(l) for l in Path(cfg["notification_spool"]).read_text().splitlines() if l.strip()]
        by_id = {r["watcher_event_id"]: r for r in intake_lines}
        results.append(("consumer emits intake once (idempotent)", count1 == 4 and count2 == 0 and len(intake_lines) == 4, f"c1={count1} c2={count2} rows={len(intake_lines)}"))
        results.append(("intake correlation fields", by_id["mw_" + "1" * 24]["proposed_slug"] == "fixture-heating" and by_id["mw_" + "1" * 24]["correlation"] == "message-id", ""))
        results.append(("self-mail event skipped: no intake row", "mw_self1" not in by_id, ""))
        results.append(("self-addressed receipt excluded from correlation",
                        by_id["mw_bounce_self"]["correlation"] == "uncorrelated",
                        by_id["mw_bounce_self"]["correlation"]))
        results.append(("opt-out intake + suppression hold", by_id["mw_optout1"]["preclassification"] == "opt-out" and any(s.get("reason") == "opt-out" and s.get("entity_scope") == "address" for s in supp["suppressions"]), json.dumps(supp["suppressions"])))
        results.append(("hard bounce hold on final recipient", any(s.get("reason") == "hard-bounce" for s in supp["suppressions"]), ""))
        results.append(("intake row carries final recipient hash",
                        by_id["mw_bounce1"].get("final_recipient_sha256") == mailparse.address_hash("ghost-addr@unknown.example"),
                        by_id["mw_bounce1"].get("final_recipient_sha256")))
        results.append(("uncorrelated hard bounce still holds",
                        any(s.get("reason") == "hard-bounce" and s.get("recipient_sha256") == mailparse.address_hash("ghost-addr@unknown.example")
                            for s in supp["suppressions"]), json.dumps(supp["suppressions"])))
        results.append(("notifications spooled when token absent", len(spool) == 2 and all(n.get("priority") == 8 for n in spool), f"spooled={len(spool)}"))  # uncorrelated bounce stays silent per notify gate
        consumer.write_health()
        hb = json.loads(Path(cfg["heartbeat_file"]).read_text())
        results.append(("heartbeat written", hb.get("state") == "healthy", ""))

    ok = all(r[1] for r in results)
    results.append(("gate uncorrelated silent", not notify_allowed("uncorrelated"), "uncorrelated"))
    results.append(("gate correlated notifies", notify_allowed("message-id"), "message-id"))
    results.append(("gate conflict still notifies", notify_allowed("correlation-conflict"), "correlation-conflict"))
    for name, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'} {name}: {detail}")
    print(f"DH_REPLY_CONSUMER_SELFTEST {'PASS' if ok else 'FAIL'} checks={len(results)}")
    return 0 if ok else 1


def main():
    if "--self-test" in sys.argv:
        return self_test()
    config = json.loads(Path(sys.argv[sys.argv.index("--config") + 1] if "--config" in sys.argv else CONFIG_PATH).read_text(encoding="utf-8"))
    Consumer(config).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
