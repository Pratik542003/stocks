import re

_NON_WORD = re.compile(r"[^a-z0-9&]+")


def normalize_alias(value: str) -> str:
    """Lower-case and collapse punctuation/whitespace; '&' is kept so 'L&T' stays distinct."""
    return _NON_WORD.sub(" ", value.lower()).strip()


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
