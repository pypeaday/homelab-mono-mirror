#!/usr/bin/env python3
"""Shared message parsing + canonical hashing for the mailwatch pipeline.

Normalization rules are part of the mailwatch.v1 / dh-reply-intake.v1 schema:
changing them requires a new schema version, not a silent behavior change.
"""

import hashlib
import re
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser


def sha256_prefixed(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def decode_header_value(value):
    """Decode an RFC 2047 header value to a flat str; never raises."""
    if value is None:
        return ""
    try:
        return str(make_header(decode_header(str(value))))
    except Exception:
        return str(value)


def unfold(value):
    """Collapse CRLF/TAB folding in a raw header value to single spaces."""
    return re.sub(r"\r?\n[ \t]+", " ", str(value or "")).strip()


def message_id_hash(value):
    """Canonical thread-id hash.

    Unfold, trim whitespace and angle brackets, preserve the interior
    exactly, UTF-8 encode, SHA-256. Do NOT lowercase: thread ids are
    case-sensitive in theory and the design pins exact preservation.
    """
    interior = unfold(value).strip()
    if interior.startswith("<") and interior.endswith(">"):
        interior = interior[1:-1]
    if not interior:
        return ""
    return sha256_prefixed(interior)


def address_hash(value):
    """Canonical address hash for one address or a display-name string.

    strip outer whitespace, lowercase (Python Unicode .lower()), preserve
    every interior character including plus tags, UTF-8, sha256: prefix.
    """
    _, addr = parseaddr(str(value or ""))
    normalized = (addr or str(value or "")).strip().lower()
    if not normalized:
        return ""
    return sha256_prefixed(normalized)


def address_hashes(header_values):
    out = []
    for _, addr in getaddresses([str(v or "") for v in header_values if v]):
        normalized = addr.strip().lower()
        if normalized:
            out.append(sha256_prefixed(normalized))
    return out


def addresses_from_headers(header_values):
    """Return normalized (lowercased, unstripped-interior) addresses."""
    out = []
    for _, addr in getaddresses([str(v or "") for v in header_values if v]):
        normalized = addr.strip().lower()
        if normalized:
            out.append(normalized)
    return out


REPLY_PREFIXES = re.compile(
    r"^(re|fw|fwd|aw|sv|vs|wg|antw|odp|r):\s*", re.IGNORECASE
)


def normalize_subject(value):
    """Decode RFC 2047 words, unfold, strip reply/forward prefixes
    repeatedly, collapse whitespace, lowercase."""
    subject = decode_header_value(unfold(value))
    previous = None
    while previous != subject:
        previous = subject
        subject = REPLY_PREFIXES.sub("", subject).strip()
    return re.sub(r"\s+", " ", subject).lower()


class _HTMLTextExtractor(HTMLParser):
    """Real HTML parser -> text. Never fetches or executes anything."""

    BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4",
                  "table", "ul", "ol", "blockquote", "hr", "section", "article"}
    SKIP_TAGS = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self._skip += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)

    def text(self):
        return "".join(self.parts)


def html_to_text(markup):
    parser = _HTMLTextExtractor()
    try:
        parser.feed(markup)
    except Exception:
        pass
    text = parser.text()
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def decode_text_part(part):
    """Decode a single text/* MIME part to str with charset handling."""
    try:
        payload = part.get_payload(decode=True)
    except Exception:
        return ""
    if payload is None:
        raw = part.get_payload()
        return raw if isinstance(raw, str) else ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except (LookupError, ValueError):
        return payload.decode("utf-8", errors="replace")


def extract_plaintext(msg):
    """Best-effort body text: prefer text/plain, else convert text/html."""
    warnings = []
    if msg.is_multipart():
        plain_parts = []
        html_parts = []
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            disp = (part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain":
                plain_parts.append(part)
            elif ctype == "text/html":
                html_parts.append(part)
        if plain_parts:
            return "\n".join(decode_text_part(p) for p in plain_parts), warnings
        if html_parts:
            warnings.append("html-only message converted to text")
            return "\n".join(html_to_text(decode_text_part(p)) for p in html_parts), warnings
        warnings.append("no text body found")
        return "", warnings
    ctype = msg.get_content_type()
    if ctype == "text/html":
        warnings.append("html-only message converted to text")
        return html_to_text(decode_text_part(msg)), warnings
    return decode_text_part(msg), warnings


_QUOTE_LINE = re.compile(r"^\s*>")
_WROTE_LINE = re.compile(
    r"^\s*(on .{0,120}?wrote:|on .{0,60}?at .{0,60}?wrote:|-{2,}\s*original "
    r"message\s*-{2,}|_{5,}|from:\s.*\bsent:|sent from my|begin forwarded)",
    re.IGNORECASE,
)
_SIG_LINE = re.compile(r"^--\s?$")


def strip_quotes(text):
    """Remove quoted reply material and signature/forward separators.

    Returns the unquoted top matter only, as required before classification
    (the outbound wave-1 mail itself contains opt-out language).
    """
    kept = []
    for line in (text or "").splitlines():
        if _QUOTE_LINE.match(line) or _WROTE_LINE.match(line) or _SIG_LINE.match(line):
            break
        kept.append(line)
    # drop the trailing blank tail
    while kept and not kept[-1].strip():
        kept.pop()
    return "\n".join(kept)


def unquoted_top(text, max_lines=5, max_chars=500):
    """First five non-empty unquoted lines, capped at 500 characters."""
    top = strip_quotes(text)
    lines = [line for line in top.splitlines() if line.strip()][:max_lines]
    return "\n".join(lines)[:max_chars]


def normalized_plaintext(text):
    """Schema-pinned normalization for plaintext_hash: unquoted top matter,
    NFC-equivalent line endings normalized to \n, trailing whitespace
    stripped per line, collapsed blank runs."""
    top = strip_quotes(text)
    lines = [line.rstrip() for line in top.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    collapsed = []
    blank = False
    for line in lines:
        if line.strip():
            collapsed.append(line)
            blank = False
        elif not blank:
            collapsed.append("")
            blank = True
    return "\n".join(collapsed).strip("\n")


_MAILER_DAEMON_FROM = re.compile(r"mailer-?daemon|postmaster@|mail[- ]delivery", re.IGNORECASE)
_INLINE_DSN_FIELD = re.compile(
    r"^(final-recipient|original-recipient|action|status)\s*:\s*(.+?)\s*$",
    re.IGNORECASE | re.M,
)
_ENHANCED_STATUS = re.compile(r"(?<![\d.])[45]\.\d{1,2}\.\d{1,2}(?![\d.])")


def has_delivery_report(msg):
    """True when the message carries delivery-report structure at ANY depth.

    Proton Bridge re-wraps all inbound mail in multipart/mixed, so the
    top-level Content-Type is never multipart/report — the report parts
    live one or more levels down (nested multipart/report, or a
    message/rfc822 attachment containing the original bounce). Gating on
    the top-level type left delivery_report permanently empty.

    A second real-world shape carries no MIME report parts at all: MTA
    bounce notices (Proton, Exim/cPanel "Mail Delivery System") flatten
    the delivery-status fields INTO the text/plain notice body behind a
    `--- message/delivery-status ---` separator and attach the returned
    original as a plain message/rfc822 part.
    """
    if "report" in msg.get_content_type():
        return True
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype in {"multipart/report", "message/delivery-status"}:
            return True
        if part.get_content_maintype() == "message":
            # message/rfc822-style container: walk() does not descend into
            # embedded messages, so check the inner message recursively.
            payload = part.get_payload()
            if isinstance(payload, list) and payload and has_delivery_report(payload[0]):
                return True
    if _MAILER_DAEMON_FROM.search(str(msg.get("From") or "")):
        for part in msg.walk():
            if part.get_content_type() == "message/rfc822":
                return True
        text, _ = extract_plaintext(msg)
        if re.search(r"^action\s*:\s*failed\s*$|^final-recipient\s*:", text,
                     re.IGNORECASE | re.M):
            return True
    return False


def parse_delivery_report(msg):
    """Extract structured bounce evidence from multipart/report mail.

    Returns {"final_recipient_hash", "original_message_id_hash",
             "status", "action"} with "" for missing values.
    """
    report = {"final_recipient_hash": "", "original_message_id_hash": "",
              "status": "", "action": ""}
    if msg.is_multipart():
        _extract_report_parts(msg, report)
    # Flattened notices: fill any still-missing fields from header-style
    # lines inlined in the notice body, then from enhanced status codes
    # (e.g. "552 5.2.2") in the diagnostic text.
    _extract_inline_report(msg, report)
    return report


def _extract_inline_report(msg, report):
    text, _ = extract_plaintext(msg)
    for match in _INLINE_DSN_FIELD.finditer(text or ""):
        key, value = match.group(1).lower(), unfold(match.group(2))
        if key == "final-recipient":
            report["final_recipient_hash"] = (
                address_hash(value.split(";", 1)[-1].strip())
                or report["final_recipient_hash"])
        elif key == "original-recipient" and not report["final_recipient_hash"]:
            report["final_recipient_hash"] = address_hash(
                value.split(";", 1)[-1].strip())
        elif key == "status" and not report["status"]:
            report["status"] = value.strip()
        elif key == "action" and not report["action"]:
            report["action"] = value.strip().lower()
    if not report["status"]:
        codes = _ENHANCED_STATUS.findall(text or "")
        fives = [c for c in codes if c.startswith("5")]
        report["status"] = (fives or codes or [""])[0]


def _extract_report_parts(msg, report):
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype == "message/delivery-status":
            # Python parses message/* parts as embedded Messages: the payload
            # is a list of Message objects, one per header block (per-message
            # fields, then one per-recipient block).
            inner = part.get_payload()
            blocks = inner if isinstance(inner, list) else []
            for block in blocks:
                items = block.items() if hasattr(block, "items") else []
                for key, value in items:
                    key = key.strip().lower()
                    value = unfold(value)
                    if key == "final-recipient":
                        addr = value.split(";", 1)[-1].strip()
                        report["final_recipient_hash"] = address_hash(addr)
                    elif key == "original-recipient" and not report["final_recipient_hash"]:
                        addr = value.split(";", 1)[-1].strip()
                        report["final_recipient_hash"] = address_hash(addr)
                    elif key == "status":
                        report["status"] = value.strip()
                    elif key == "action":
                        report["action"] = value.strip().lower()
        elif ctype == "message/rfc822" or ctype == "text/rfc822-headers":
            inner = part.get_payload()
            candidate = None
            inner_msg = None
            if isinstance(inner, list) and inner:
                inner_msg = inner[0]
                if ctype == "message/rfc822" and has_delivery_report(inner_msg):
                    # Bridge-wrapped bounce: the attached message IS the
                    # report, not the returned original — descend instead
                    # of treating its Message-ID as the original's.
                    _extract_report_parts(inner_msg, report)
                    continue
                candidate = inner_msg.get("Message-ID")
            elif isinstance(inner, str):
                match = re.search(r"^message-id:\s*(.+)$", inner, re.IGNORECASE | re.M)
                candidate = match.group(1) if match else None
            if candidate:
                report["original_message_id_hash"] = message_id_hash(candidate)
            # fallback: the returned original's To: names the failed address
            # when no Final-Recipient field exists anywhere in the notice.
            if inner_msg is not None and not report["final_recipient_hash"]:
                to_hashes = address_hashes(inner_msg.get_all("To", []))
                if to_hashes:
                    report["final_recipient_hash"] = to_hashes[0]


def header_facts(msg):
    auto = (msg.get("Auto-Submitted") or "").strip().lower() or None
    precedence = (msg.get("Precedence") or msg.get("X-Precedence") or "")
    precedence = precedence.strip().lower() or None
    from_addr = (msg.get("From") or "").lower()
    return {
        "auto_submitted": auto,
        "precedence": precedence,
        "content_type": msg.get_content_type(),
        "mailer_daemon": bool(re.search(r"mailer-?daemon|postmaster@", from_addr)),
        "list_id": bool(msg.get("List-Id")),
        "return_path_null": (msg.get("Return-Path") or "").strip() in {"<>", ""} and msg.get("Return-Path") is not None,
    }
