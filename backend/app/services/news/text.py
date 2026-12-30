import hashlib
import html
import re
import unicodedata
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_TAG_RE = re.compile(r"</?(p|br|li|tr|div|h[1-6])\b[^>]*>", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_NON_WORD_RE = re.compile(r"[^\w&%.]+", re.UNICODE)
_TIME_RE = re.compile(r"\d{1,2}:\d{2}")

TRACKING_PARAMS = {
    "fbclid", "gclid", "ocid", "cmpid", "ref", "ref_src", "source", "src",
    "mc_cid", "mc_eid", "igshid", "spm", "from", "feature", "ito",
}  # fmt: skip

STOPWORDS = frozenset(
    "a an the of in on at to for and or as by with from is are was were be been its it "
    "this that after amid over says said new".split()
)


def clean_text(value: str | None, max_length: int | None = None) -> str:
    """Strip HTML, decode entities and collapse whitespace."""
    if not value:
        return ""
    text = _BLOCK_TAG_RE.sub(" ", value)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = _WS_RE.sub(" ", text).strip()
    if max_length and len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text


def canonicalize_url(url: str) -> str:
    """Normalise a URL so trivially different links to one page compare equal."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    )
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def url_hash(url: str) -> str:
    return sha256_hex(canonicalize_url(url))


def normalize_title(title: str) -> str:
    text = unicodedata.normalize("NFKC", html.unescape(title)).lower()
    return _WS_RE.sub(" ", _NON_WORD_RE.sub(" ", text)).strip()


def title_hash(title: str) -> str:
    return sha256_hex(normalize_title(title))


def title_tokens(title: str) -> frozenset[str]:
    """Meaningful words of a title; numbers are kept because they distinguish events."""
    words = (w.strip(".") for w in normalize_title(title).split())
    return frozenset(w for w in words if w and w not in STOPWORDS)


def numeric_tokens(tokens: frozenset[str]) -> frozenset[str]:
    return frozenset(t for t in tokens if any(c.isdigit() for c in t))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def parse_published(
    raw: str | None, default_tz: str = "UTC"
) -> tuple[datetime, str] | None:
    """Parse a feed timestamp into (UTC datetime, precision).

    precision is "datetime" or "date". Date-only values are returned at 00:00 of that day
    in the source timezone; consumers (e.g. backtesting) must treat them as end-of-day to
    avoid look-ahead bias. Timestamps without an offset use `default_tz`. Returns None if
    the value cannot be parsed; we never invent a publication time.
    """
    if not raw or not raw.strip():
        return None
    value = raw.strip().replace(",", " ")
    value = _WS_RE.sub(" ", value)
    has_time = bool(_TIME_RE.search(value))

    parsed: datetime | None = None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        pass
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            has_time = has_time or "T" in value
        except ValueError:
            pass
    if parsed is None:
        for fmt in ("%d %b %Y %z", "%d %b %Y", "%d %B %Y"):
            try:
                parsed = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(default_tz))
    return parsed.astimezone(UTC), "datetime" if has_time else "date"
