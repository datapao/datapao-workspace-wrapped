"""Everything that decides what identifying or sensitive text may reach the browser."""

import re

PATTERN_MAX_CHARS = 110

_SQL_KEYWORDS = {
    "select", "from", "where", "group", "by", "order", "having", "limit", "join", "left", "right", "inner",
    "outer", "full", "cross", "on", "and", "or", "not", "in", "is", "null", "as", "with", "union", "all",
    "distinct", "case", "when", "then", "else", "end", "between", "like", "asc", "desc", "over", "partition",
    "count", "sum", "avg", "min", "max", "coalesce", "cast", "date_trunc", "current_date", "interval", "exists",
}
_SECRETS = [
    re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),  # emails
    re.compile(r"\bdapi[0-9a-f]{16,}\b", re.I),  # Databricks PATs
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),  # UUIDs
    re.compile(r"\b[0-9a-f]{16,}\b", re.I),  # long hex ids / keys
    re.compile(r"\b[A-Za-z0-9+/-]{32,}={0,2}"),  # base64-ish tokens (no underscore, so long snake_case names survive)
]
_DEV_PREFIX = re.compile(r"^\[[^\]]*\]\s*")
_SKELETON_SYMBOLS = set("?(),=*<>")


def display_name(email: str) -> str:
    """'jane.doe@x.com' -> 'Jane D.'; never returns the address."""
    parts = [p for p in re.split(r"[._\-+]", email.split("@")[0]) if p and not p.isdigit()]
    if not parts:
        return "Someone"
    first = parts[0].capitalize()
    return f"{first} {parts[1][0].upper()}." if len(parts) > 1 else first


def person_tokens(emails: list[str]) -> set[str]:
    """Name fragments that, when found in an object name, tie that object to a person."""
    tokens = set()
    for email in emails:
        for part in re.split(r"[._\-+0-9]", email.split("@")[0].lower()):
            if len(part) >= 3:
                tokens.add(part)
    return tokens


def mentions_person(text: str, tokens: set[str]) -> bool:
    lowered = text.lower()
    return any(token in lowered for token in tokens)


def scrub_secrets(text: str) -> str:
    for pattern in _SECRETS:
        text = pattern.sub("?", text)
    return text


def sql_pattern(pattern: str, anonymous: bool) -> str | None:
    """Display form of an already literal-stripped SQL pattern, or None if it can't be shown safely.

    Anonymous mode keeps only the keyword skeleton, so table and column names disappear too.
    """
    if "'" in pattern or '"' in pattern:  # an unterminated literal slipped through the SQL-side stripping
        return None
    words = re.findall(r"`[^`]*`|[\w.]+|[^\w\s]", scrub_secrets(pattern))
    shown: list[str] = []
    for word in words:
        if word.lower() in _SQL_KEYWORDS:
            shown.append(word.upper())
        elif anonymous and word not in _SKELETON_SYMBOLS:
            if not shown or shown[-1] != "…":
                shown.append("…")
        else:
            shown.append(word)
    text = re.sub(r"\s+([,)])", r"\1", " ".join(shown)).replace("( ", "(")
    text = re.sub(r"…(, …)+", "…", text)
    text = re.sub(r"\b(COUNT|SUM|AVG|MIN|MAX|COALESCE|CAST|DATE_TRUNC) \(", r"\1(", text)
    if len(text) > PATTERN_MAX_CHARS:
        text = text[: PATTERN_MAX_CHARS - 1].rstrip(" ,…") + "…"
    return text


def object_name(name: str | None, tokens: set[str], anonymous: bool, fallback: str) -> str:
    """Job/table/catalog name for display; in anonymous mode masks names that reveal a person."""
    if not name:
        return fallback
    name = _DEV_PREFIX.sub("", name)  # bundle dev-mode "[dev jane_doe]" prefixes are noise either way
    if anonymous and mentions_person(name, tokens):
        return fallback
    return name
