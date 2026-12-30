import re

SAMPLE_MARKER = re.compile(r"^\s*\[SAMPLE\]\s*", re.IGNORECASE)
DEFAULT_SUMMARY_CHARS = 300


def _excerpt(text: str, max_chars: int) -> str:
    """First `max_chars` characters, cut at a word boundary."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    boundary = cut.rfind(" ")
    return (cut[:boundary] if boundary > 0 else cut).rstrip(" ,;:-")


def prepare_text(
    title: str, summary: str | None, summary_chars: int = DEFAULT_SUMMARY_CHARS
) -> str:
    """Model input for an article: the headline plus a short lead from the summary.

    A long summary can drown out the headline's signal, so only the first `summary_chars`
    characters are used (0 = headline only).
    """
    title = SAMPLE_MARKER.sub("", title).strip()
    summary = SAMPLE_MARKER.sub("", summary or "").strip()
    if summary_chars <= 0 or not summary or summary.lower().startswith(title.lower()):
        return title
    joiner = "" if title.endswith((".", "!", "?")) else "."
    return f"{title}{joiner} {_excerpt(summary, summary_chars)}"
