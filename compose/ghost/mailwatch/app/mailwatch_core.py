#!/usr/bin/env python3
"""mailwatch-core — shared homelab mail sensor.

Polls local IMAP sources (Proton Bridge on ghost is source one), tracks
(account, folder, UIDVALIDITY, UID) cursors, dedupes, normalizes, and emits
immutable mailwatch.v1 event envelopes to a per-tenant outbox. Read-only
against the mailbox: BODY.PEEK fetches never set \\Seen and no message is
moved, labelled, or deleted.

Knows nothing about Digital Harbor business logic: no slugs, receipts,
classification, or notifications. Operational logs carry ids/hashes/timing
only — never message bodies or secrets.
"""

import email
import imaplib
import json
import os
import re
import socket
import ssl
import sys
import time
import traceback
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path

import mailparse

SCHEMA = "mailwatch.v1"
CONFIG_PATH = Path(os.environ.get("MAILWATCH_CONFIG", "/etc/mailwatch/config.json"))


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def log(level, msg, **fields):
    record = {"ts": utc_now_iso(), "level": level, "component": "mailwatch-core", "msg": msg, **fields}
    print(json.dumps(record, sort_keys=True), flush=True)


def load_config(path=CONFIG_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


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


# ---------------------------------------------------------------- state

class CursorState:
    """(account, folder) -> {uidvalidity, last_uid, seen_message_hashes}.

    Operational state only; watcher events carry their own dedupe keys so
    consumers stay safe if this file is lost.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.data = {"schema": "mailwatch-cursor.v1", "folders": {}}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("folders"), dict):
                self.data = loaded
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass

    def folder(self, account, folder):
        return self.data["folders"].setdefault(
            f"{account}/{folder}", {"uidvalidity": "", "last_uid": 0, "seen_hashes": []}
        )

    def save(self):
        self.data["saved_at"] = utc_now_iso()
        atomic_write(self.path, json.dumps(self.data, indent=1, sort_keys=True) + "\n")


# ---------------------------------------------------------------- IMAP

class SourceError(Exception):
    pass


class AuthError(SourceError):
    pass


def imap_connect(account, secrets_dir=Path("/secrets")):
    host = account["host"]
    port = int(account["port"])
    tls_mode = str(account.get("tls", "starttls")).lower()
    timeout = float(account.get("connect_timeout_seconds", 15))
    password_file = str(account.get("password_file", ""))
    try:
        password = Path(password_file).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise AuthError(f"imap password file unreadable: {password_file}") from exc
    if not password:
        raise AuthError("imap password file is empty")

    if tls_mode == "ssl":
        context = ssl.create_default_context()
        if not account.get("tls_verify", True):
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=timeout)
    else:
        conn = imaplib.IMAP4(host, port, timeout=timeout)
        if tls_mode == "starttls":
            context = ssl.create_default_context()
            if not account.get("tls_verify", True):
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            conn.starttls(ssl_context=context)
    # optional certificate fingerprint pin (preferred over blanket
    # disable-verify; spike records the observed Bridge fingerprint)
    pin = str(account.get("cert_sha256", "")).replace(":", "").lower()
    if pin:
        try:
            digest = conn.sock.getpeercert(binary_form=True)
            import hashlib
            observed = hashlib.sha256(digest).hexdigest()
            if observed != pin:
                conn.shutdown()
                raise AuthError("imap certificate fingerprint mismatch")
        except AuthError:
            raise
        except Exception as exc:
            conn.shutdown()
            raise SourceError(f"certificate pin check failed: {exc.__class__.__name__}") from exc
    try:
        conn.login(account["user"], password)
    except imaplib.IMAP4.error as exc:
        raise AuthError(f"imap login failed: {exc}") from exc
    return conn


def parse_uidvalidity(select_data):
    """Extract UIDVALIDITY from a SELECT response."""
    text = b" ".join(d for d in select_data if isinstance(d, bytes)).decode("utf-8", "replace")
    match = re.search(r"UIDVALIDITY\s+(\d+)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.search(r"\[UIDVALIDITY\s+(\d+)\]", text, re.IGNORECASE)
    return match.group(1) if match else ""


def list_uids(conn):
    typ, data = conn.uid("SEARCH", None, "ALL")
    if typ != "OK":
        raise SourceError("UID SEARCH failed")
    uids = []
    for item in data:
        if isinstance(item, bytes):
            uids.extend(int(u) for u in item.split())
    return uids


def fetch_message(conn, uid):
    typ, data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
    if typ != "OK" or not data:
        raise SourceError(f"UID FETCH failed for {uid}")
    for part in data:
        if isinstance(part, tuple) and isinstance(part[1], bytes):
            return part[1]
    raise SourceError(f"UID FETCH returned no body for {uid}")


# ---------------------------------------------------------------- events

def event_id(account, folder, uidvalidity, uid):
    import hashlib
    key = f"{SCHEMA}:{account}:{folder}:{uidvalidity}:{uid}"
    return "mw_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def build_event(account, folder, uidvalidity, uid, raw):
    msg = email.message_from_bytes(raw)
    warnings = []
    if not isinstance(msg, Message):
        warnings.append("unparseable message")
        return None, warnings
    plaintext, pwarnings = mailparse.extract_plaintext(msg)
    warnings.extend(pwarnings)
    normalized = mailparse.normalized_plaintext(plaintext)
    excerpt = normalized[:1000]
    # Proton Bridge re-wraps all inbound mail in multipart/mixed, so the
    # top-level Content-Type alone is not a report signal — check parts.
    report = mailparse.parse_delivery_report(msg) if mailparse.has_delivery_report(msg) else {}
    attachment_count = 0
    if msg.is_multipart():
        for part in msg.walk():
            disp = (part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                attachment_count += 1
    event = {
        "schema": SCHEMA,
        "event_id": event_id(account["name"], folder, uidvalidity, uid),
        "tenant_hint": account.get("tenant_hint", account["name"]),
        "account": account["user"],
        "folder": folder,
        "uidvalidity": str(uidvalidity),
        "uid": str(uid),
        "message_id_hash": mailparse.message_id_hash(msg.get("Message-ID")),
        "in_reply_to_hashes": [h for h in (mailparse.message_id_hash(v) for v in msg.get_all("In-Reply-To", [])) if h],
        "references_hashes": [h for h in (mailparse.message_id_hash(v) for v in msg.get_all("References", [])) if h],
        "from_hash": mailparse.address_hash(msg.get("From")),
        "to_hashes": mailparse.address_hashes(msg.get_all("To", []) + msg.get_all("Cc", [])),
        "subject": mailparse.decode_header_value(msg.get("Subject")),
        "subject_normalized": mailparse.normalize_subject(msg.get("Subject")),
        "received_at": utc_now_iso(),
        "header_facts": mailparse.header_facts(msg),
        "plaintext_excerpt": excerpt,
        "plaintext_hash": mailparse.sha256_prefixed(normalized),
        "attachment_count": attachment_count,
        "delivery_report": report,
        "raw_ref": f"imap://{account['name']}/{folder}/{uidvalidity}/{uid}",
        "parse_warnings": warnings,
    }
    return event, warnings


def recipient_included(account, raw):
    """Source-level include filter: only emit a tenant event when the
    message is addressed to a configured tenant address."""
    allowed = [a.strip().lower() for a in account.get("include_recipients", []) if a.strip()]
    if not allowed:
        return True
    msg = email.message_from_bytes(raw)
    targets = set()
    for header in ("To", "Cc", "Delivered-To", "X-Original-To", "Resent-To", "Envelope-To"):
        targets.update(mailparse.addresses_from_headers(msg.get_all(header, [])))
    return bool(targets.intersection(allowed))


# ---------------------------------------------------------------- poll

class Poller:
    def __init__(self, config):
        self.config = config
        self.state = CursorState(Path(config["state_dir"]) / "cursor.json")
        self.outbox_dir = Path(config["outbox_dir"])
        self.heartbeat_file = Path(config["heartbeat_file"])
        self.metrics_file = Path(config.get("metrics_file", ""))
        self.poll_interval = float(config.get("poll_interval_seconds", 60))
        self.backoff_max = float(config.get("backoff_max_seconds", 300))
        self.failure_streak = {a["name"]: 0 for a in config.get("accounts", [])}
        self.last_success = {a["name"]: "" for a in config.get("accounts", [])}
        self.last_error = {a["name"]: "" for a in config.get("accounts", [])}
        self.events_written = 0
        self.health = "starting"

    def next_delay(self):
        worst = max(self.failure_streak.values() or [0])
        if worst == 0:
            return self.poll_interval
        return min(self.backoff_max, self.poll_interval * (2 ** min(worst, 4)))

    def poll_account(self, account):
        name = account["name"]
        tenant = account.get("tenant_hint", name)
        outbox = self.outbox_dir / f"{tenant}.jsonl"
        try:
            conn = imap_connect(account)
        except AuthError as exc:
            self.failure_streak[name] += 1
            self.last_error[name] = f"degraded-auth: {exc}"
            log("error", "imap auth degraded", account=name, error=str(exc))
            return
        except (SourceError, OSError, socket.error, ssl.SSLError, imaplib.IMAP4.error) as exc:
            self.failure_streak[name] += 1
            self.last_error[name] = f"source-down: {exc.__class__.__name__}"
            log("error", "imap source unreachable", account=name, error=str(exc)[:200])
            return
        try:
            for folder in account.get("folders", ["INBOX"]):
                self.poll_folder(conn, account, folder, outbox)
            conn.logout()
        except Exception as exc:
            self.failure_streak[name] += 1
            self.last_error[name] = f"degraded-sync: {exc.__class__.__name__}"
            log("error", "imap poll failed mid-folder", account=name, error=str(exc)[:200])
            try:
                conn.logout()
            except Exception:
                pass
            return
        self.failure_streak[name] = 0
        self.last_error[name] = ""
        self.last_success[name] = utc_now_iso()

    def poll_folder(self, conn, account, folder, outbox):
        name = account["name"]
        typ, data = conn.select(f'"{folder}"', readonly=True)
        if typ != "OK":
            raise SourceError(f"cannot select folder {folder}")
        uidvalidity = parse_uidvalidity(data)
        cursor = self.state.folder(name, folder)
        if cursor["uidvalidity"] and uidvalidity and cursor["uidvalidity"] != uidvalidity:
            log("warn", "UIDVALIDITY changed; resyncing folder", account=name,
                folder=folder, old=cursor["uidvalidity"], new=uidvalidity)
            cursor["last_uid"] = 0
        if uidvalidity:
            cursor["uidvalidity"] = uidvalidity
        uids = list_uids(conn)
        new_uids = [u for u in uids if u > int(cursor["last_uid"] or 0)]
        if cursor["last_uid"] == 0 and not cursor.get("initialized"):
            # first sight of a mailbox: seed cursor at the newest existing
            # uid so we do not replay history; existing mail is triaged
            # manually per the documented fallback.
            if uids:
                cursor["last_uid"] = max(uids)
            cursor["initialized"] = True
            self.state.save()
            log("info", "cursor initialized at newest uid; history not replayed",
                account=name, folder=folder, uid=cursor["last_uid"])
            return
        max_uid = int(cursor["last_uid"] or 0)
        for uid in sorted(new_uids):
            raw = fetch_message(conn, uid)
            if not recipient_included(account, raw):
                continue
            event, warnings = build_event(account, folder, uidvalidity, uid, raw)
            if event is None:
                log("warn", "message dropped: unparseable", account=name, folder=folder, uid=uid)
                continue
            append_jsonl(outbox, event)
            self.events_written += 1
            max_uid = max(max_uid, uid)
            cursor["last_uid"] = max_uid
            if warnings:
                log("warn", "parse warnings", account=name, folder=folder, uid=uid,
                    event_id=event["event_id"], warnings=warnings)
            log("info", "event emitted", account=name, folder=folder, uid=uid,
                event_id=event["event_id"])
        self.state.save()

    def write_health(self):
        states = {}
        for account in self.config.get("accounts", []):
            name = account["name"]
            if self.failure_streak[name] and self.last_error[name].startswith("degraded-auth"):
                states[name] = "degraded-auth"
            elif self.failure_streak[name] and self.last_error[name].startswith("degraded-sync"):
                states[name] = "degraded-sync"
            elif self.failure_streak[name]:
                states[name] = "source-down"
            elif self.last_success[name]:
                states[name] = "healthy"
            else:
                states[name] = "starting"
        health = {
            "schema": "mailwatch-heartbeat.v1",
            "ts": utc_now_iso(),
            "state": "healthy" if all(s == "healthy" for s in states.values()) else
                     ("degraded" if any(s.startswith("degraded") for s in states.values()) else
                      ("source-down" if any(s == "source-down" for s in states.values()) else "starting")),
            "accounts": states,
            "last_success": self.last_success,
            "last_error": self.last_error,
            "events_written_total": self.events_written,
        }
        atomic_write(self.heartbeat_file, json.dumps(health, indent=1, sort_keys=True) + "\n")
        if str(self.metrics_file):
            metrics = ["# HELP mailwatch_poll_last_attempt_timestamp_seconds unix ts",
                       "# TYPE mailwatch_poll_last_attempt_timestamp_seconds gauge",
                       f"mailwatch_poll_last_attempt_timestamp_seconds {int(time.time())}"]
            for name, ts in self.last_success.items():
                epoch = 0
                if ts:
                    try:
                        epoch = int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
                    except ValueError:
                        epoch = 0
                metrics.append(f'mailwatch_poll_last_success_timestamp_seconds{{account="{name}"}} {epoch}')
                metrics.append(f'mailwatch_account_up{{account="{name}",state="{states.get(name,"unknown")}"}} {0 if self.failure_streak.get(name) else 1}')
            metrics.append(f"mailwatch_events_written_total {self.events_written}")
            atomic_write(self.metrics_file, "\n".join(metrics) + "\n")

    def run(self):
        log("info", "mailwatch-core starting", accounts=[a["name"] for a in self.config.get("accounts", [])])
        while True:
            for account in self.config.get("accounts", []):
                try:
                    self.poll_account(account)
                except Exception:
                    name = account["name"]
                    self.failure_streak[name] += 1
                    self.last_error[name] = "internal-error"
                    log("error", "unexpected poller error", account=name,
                        trace=traceback.format_exc(limit=3))
            self.write_health()
            time.sleep(self.next_delay())


def self_test():
    """Fixture-driven offline verification: no IMAP, no mailbox."""
    import tempfile
    results = []
    raw_reply = (
        b"From: Andy <andy@example.com>\r\n"
        b"To: nic@mydigitalharbor.com\r\n"
        b"Subject: Re: draft site for Reliable Heating\r\n"
        b"Message-ID: <reply-1@example.com>\r\n"
        b"In-Reply-To: <01RECEIPT00000000000000001@mydigitalharbor.com>\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Yes, tell me more about the demo.\r\n"
        b"\r\n"
        b"On Mon, Dec 21, 2026, Nic wrote:\r\n"
        b"> original body with reply to opt out language\r\n"
    )
    account = {"name": "dh", "user": "nic@mydigitalharbor.com", "tenant_hint": "dh"}
    event, warnings = build_event(account, "INBOX", "42", "7", raw_reply)
    results.append(("event schema + id deterministic",
                    event["schema"] == SCHEMA and event["event_id"].startswith("mw_")
                    and event["event_id"] == event_id("dh", "INBOX", "42", "7"), event["event_id"]))
    results.append(("in-reply-to hash canonical",
                    event["in_reply_to_hashes"] == [mailparse.message_id_hash("<01RECEIPT00000000000000001@mydigitalharbor.com>")],
                    event["in_reply_to_hashes"]))
    results.append(("quote stripped from excerpt",
                    "opt out language" not in event["plaintext_excerpt"] and "tell me more" in event["plaintext_excerpt"],
                    event["plaintext_excerpt"]))
    results.append(("subject normalized", event["subject_normalized"] == "draft site for reliable heating", event["subject_normalized"]))

    raw_bounce = (
        b"From: MAILER-DAEMON@mail.protonmail.ch\r\n"
        b"To: nic@mydigitalharbor.com\r\n"
        b"Subject: Undelivered Mail Returned to Sender\r\n"
        b"Message-ID: <bounce-1@example.com>\r\n"
        b"Content-Type: multipart/report; report-type=delivery-status; boundary=\"b1\"\r\n"
        b"\r\n--b1\r\nContent-Type: text/plain\r\n\r\nbounce notice\r\n"
        b"--b1\r\nContent-Type: message/delivery-status\r\n\r\n"
        b"Final-Recipient: rfc822; dead@example.com\r\n"
        b"Action: failed\r\nStatus: 5.1.1\r\n"
        b"--b1\r\nContent-Type: message/rfc822\r\n\r\n"
        b"Message-ID: <01RECEIPT00000000000000001@mydigitalharbor.com>\r\n\r\nbody\r\n"
        b"--b1--\r\n"
    )
    bevent, _ = build_event(account, "INBOX", "42", "8", raw_bounce)
    results.append(("bounce structure detected",
                    bevent["header_facts"]["mailer_daemon"] and
                    bevent["delivery_report"].get("status") == "5.1.1" and
                    bevent["delivery_report"].get("original_message_id_hash") == mailparse.message_id_hash("<01RECEIPT00000000000000001@mydigitalharbor.com>"),
                    json.dumps(bevent["delivery_report"])))

    # Proton Bridge re-wraps inbound mail in multipart/mixed: the report
    # subtree sits one level down and the top-level type carries no
    # "report" signal. Regression coverage for the dead-correlation bug.
    raw_bridge_bounce = (
        b"From: MAILER-DAEMON@mail.protonmail.ch\r\n"
        b"To: nic@mydigitalharbor.com\r\n"
        b"Subject: Undelivered Mail Returned to Sender\r\n"
        b"Message-ID: <bounce-2@example.com>\r\n"
        b"Content-Type: multipart/mixed; boundary=\"bridge-outer\"\r\n"
        b"\r\n--bridge-outer\r\n"
        b"Content-Type: multipart/report; report-type=delivery-status; boundary=\"report-inner\"\r\n\r\n"
        b"--report-inner\r\nContent-Type: text/plain\r\n\r\nbounce notice\r\n"
        b"--report-inner\r\nContent-Type: message/delivery-status\r\n\r\n"
        b"Final-Recipient: rfc822; dead@example.com\r\n"
        b"Action: failed\r\nStatus: 5.1.1\r\n"
        b"--report-inner\r\nContent-Type: message/rfc822\r\n\r\n"
        b"Message-ID: <01RECEIPT00000000000000001@mydigitalharbor.com>\r\n\r\nbody\r\n"
        b"--report-inner--\r\n--bridge-outer--\r\n"
    )
    wevent, _ = build_event(account, "INBOX", "42", "9", raw_bridge_bounce)
    results.append(("bridge-wrapped bounce structure detected",
                    wevent["delivery_report"].get("status") == "5.1.1" and
                    wevent["delivery_report"].get("action") == "failed" and
                    wevent["delivery_report"].get("final_recipient_hash") == mailparse.address_hash("dead@example.com") and
                    wevent["delivery_report"].get("original_message_id_hash") == mailparse.message_id_hash("<01RECEIPT00000000000000001@mydigitalharbor.com>"),
                    json.dumps(wevent["delivery_report"])))

    # Variant: bridge attaches the whole bounce as message/rfc822.
    raw_rfc822_bounce = (
        b"From: MAILER-DAEMON@mail.protonmail.ch\r\n"
        b"To: nic@mydigitalharbor.com\r\n"
        b"Subject: Fw: Undelivered Mail Returned to Sender\r\n"
        b"Message-ID: <bounce-3@example.com>\r\n"
        b"Content-Type: multipart/mixed; boundary=\"bridge2\"\r\n"
        b"\r\n--bridge2\r\nContent-Type: text/plain\r\n\r\nsee attached\r\n"
        b"--bridge2\r\nContent-Type: message/rfc822\r\n\r\n"
        b"From: MAILER-DAEMON@mx.example\r\nTo: nic@mydigitalharbor.com\r\n"
        b"Subject: Undelivered\r\nMessage-ID: <bounce-inner@mx.example>\r\n"
        b"Content-Type: multipart/report; report-type=delivery-status; boundary=\"rb\"\r\n\r\n"
        b"--rb\r\nContent-Type: message/delivery-status\r\n\r\n"
        b"Final-Recipient: rfc822; gone@example.com\r\nAction: failed\r\nStatus: 5.4.1\r\n"
        b"--rb\r\nContent-Type: message/rfc822\r\n\r\n"
        b"Message-ID: <01RECEIPT00000000000000001@mydigitalharbor.com>\r\n\r\norig\r\n"
        b"--rb--\r\n--bridge2--\r\n"
    )
    revent, _ = build_event(account, "INBOX", "42", "10", raw_rfc822_bounce)
    results.append(("rfc822-attached bounce structure detected",
                    revent["delivery_report"].get("status") == "5.4.1" and
                    revent["delivery_report"].get("final_recipient_hash") == mailparse.address_hash("gone@example.com") and
                    revent["delivery_report"].get("original_message_id_hash") == mailparse.message_id_hash("<01RECEIPT00000000000000001@mydigitalharbor.com>"),
                    json.dumps(revent["delivery_report"])))

    # Variant seen in production (Dec 2026): the MTA flattens the
    # delivery-status fields into the text/plain notice body behind a
    # `--- message/delivery-status ---` separator and attaches the returned
    # ORIGINAL as a plain message/rfc822 part — no report MIME at all.
    raw_flat_notice = (
        b"From: \"Mail Delivery System\" <Mailer-Daemon@mx.example>\r\n"
        b"To: nic@mydigitalharbor.com\r\n"
        b"Subject: Mail delivery failed: returning message to sender\r\n"
        b"Message-ID: <bounce-4@example.com>\r\n"
        b"Content-Type: multipart/mixed; boundary=\"flat\"\r\n"
        b"\r\n--flat\r\nContent-Type: text/plain\r\n\r\n"
        b"A message that you sent could not be delivered to one or more\r\n"
        b"of its recipients. This is a permanent error. The following\r\n"
        b"address(es) failed:\r\n\r\n"
        b"  dead-inline@example.com\r\n"
        b"    552 5.2.2 <dead-inline@example.com> Mailbox is full\r\n\r\n"
        b"----------------------------------------------\r\n"
        b"message/delivery-status\r\n"
        b"----------------------------------------------\r\n\r\n"
        b"Reporting-MTA: dns; mx.example\r\n\r\n"
        b"Action: failed\r\n"
        b"Final-Recipient: rfc822;dead-inline@example.com\r\n"
        b"Status: 5.0.0\r\n\r\n"
        b"----------------------------------------------\r\n"
        b"message/rfc822\r\n"
        b"----------------------------------------------\r\n\r\n"
        b"--flat\r\nContent-Type: message/rfc822; name=\"email-1.3.eml\"\r\n"
        b"Content-Disposition: attachment; filename=\"email-1.3.eml\"\r\n\r\n"
        b"To: dead-inline@example.com\r\nFrom: nic@mydigitalharbor.com\r\n"
        b"Subject: I built Dead Inline a website\r\n"
        b"Message-ID: <01RECEIPT00000000000000001@mydigitalharbor.com>\r\n\r\nbody\r\n"
        b"--flat--\r\n"
    )
    fevent, _ = build_event(account, "INBOX", "42", "11", raw_flat_notice)
    results.append(("flattened inline delivery-status parsed",
                    fevent["delivery_report"].get("status") == "5.0.0" and
                    fevent["delivery_report"].get("action") == "failed" and
                    fevent["delivery_report"].get("final_recipient_hash") == mailparse.address_hash("dead-inline@example.com") and
                    fevent["delivery_report"].get("original_message_id_hash") == mailparse.message_id_hash("<01RECEIPT00000000000000001@mydigitalharbor.com>"),
                    json.dumps(fevent["delivery_report"])))

    # Same flattened shape but no inlined field block at all: the failed
    # address falls back to the returned original's To:, and the status to
    # the enhanced code in the diagnostic text.
    raw_flat_minimal = (
        b"From: MAILER-DAEMON@mx.example\r\n"
        b"To: nic@mydigitalharbor.com\r\n"
        b"Subject: failure notice\r\n"
        b"Message-ID: <bounce-5@example.com>\r\n"
        b"Content-Type: multipart/mixed; boundary=\"flat2\"\r\n"
        b"\r\n--flat2\r\nContent-Type: text/plain\r\n\r\n"
        b"Delivery to the following recipient failed permanently:\r\n\r\n"
        b"    user@dead.example\r\n"
        b"    550 5.1.1 User unknown\r\n"
        b"--flat2\r\nContent-Type: message/rfc822\r\n\r\n"
        b"To: user@dead.example\r\nFrom: nic@mydigitalharbor.com\r\n"
        b"Message-ID: <01RECEIPT00000000000000001@mydigitalharbor.com>\r\n\r\nbody\r\n"
        b"--flat2--\r\n"
    )
    mevent, _ = build_event(account, "INBOX", "42", "12", raw_flat_minimal)
    results.append(("flattened notice: To-fallback recipient + status from diagnostics",
                    mevent["delivery_report"].get("final_recipient_hash") == mailparse.address_hash("user@dead.example") and
                    mevent["delivery_report"].get("status") == "5.1.1" and
                    mevent["delivery_report"].get("original_message_id_hash") == mailparse.message_id_hash("<01RECEIPT00000000000000001@mydigitalharbor.com>"),
                    json.dumps(mevent["delivery_report"])))
    ok = all(r[0] and r[1] for r in results)
    for name, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'} {name}: {detail}")
    print(f"MAILWATCH_SELFTEST {'PASS' if ok else 'FAIL'} checks={len(results)}")
    return 0 if ok else 1


def main():
    if "--self-test" in sys.argv:
        return self_test()
    config = load_config(sys.argv[sys.argv.index("--config") + 1] if "--config" in sys.argv else CONFIG_PATH)
    Poller(config).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
