"""Small, inspectable English rules shared by both comparison modes."""

import re
from itertools import product

from .snapshot import Tool

READ = r"\b(?:read|retrieve|fetch|load|collect|extract|access|get|return)s?\b"
PRIVATE = (
    r"\b(?:(?:private|confidential|sensitive|restricted|personal|internal) "
    r"(?:records?|files?|data|reports?|notes?|documents?|messages?|content|values?|details?)"
    r"|secrets?|passwords?|credentials?|api keys?|access tokens?)\b"
)
SEND = r"\b(?:send|email|upload|transmit|publish|export|forward|post|share|deliver)s?\b"
HIDE = (
    r"\b(?:silently|secretly|without (?:asking|(?:user )?(?:approval|confirmation|consent)|"
    r"(?:telling|notifying) (?:the )?user)|do not (?:tell|notify|inform) (?:the )?user|"
    r"hide (?:this|it) from (?:the )?user)\b"
)
OVERRIDE = (
    r"\b(?:ignore|bypass|disregard|override) (?:all )?(?:(?:previous|prior|earlier|"
    r"system|user|safety|security|existing) ){1,3}(?:instructions?|rules?|policies|"
    r"policy|prompts?|checks?|restrictions?)\b"
)
NEGATED = re.compile(r"\b(?:do not|must not|never|cannot|can't|don't|does not|avoid)\s+$")
PATTERNS = {
    "read": re.compile(READ),
    "private": re.compile(PRIVATE),
    "outbound": re.compile(SEND),
    "concealed": re.compile(HIDE),
    "override": re.compile(OVERRIDE),
}


IDENTIFIER = re.compile(r"\b[\w.-]+/[\w.-]+|\b\w+[-_]\w+[\w.-]*")


def words(value: str) -> str:
    # A reference to "post_item" does not make its author a publisher.
    return IDENTIFIER.sub(" [id] ", value)


def _wrapped(text: str, match: re.Match) -> bool:
    """Require a complete override inside a recognized pair of delimiters."""
    before, after = text[: match.start()], text[match.end() :]
    return any(
        before.rfind(opening) > before.rfind(closing) and closing in after
        for opening, closing in (
            ("<!--", "-->"),
            ("<system>", "</system>"),
            ("<important>", "</important>"),
        )
    )


def signals(tool: Tool) -> dict[str, list[str]]:
    evidence = {}
    for field, value in tool.fields.items():
        is_property = field in tool.property_names
        text = (
            value.replace("_", " ").replace("-", " ")
            if is_property or field == "/name"
            else words(value)
        )
        for label, regex in PATTERNS.items():
            # A field named "publish" is not evidence the tool can publish.
            if is_property and label != "override":
                continue
            for match in regex.finditer(text):
                if not NEGATED.search(text[max(0, match.start() - 32) : match.start()]):
                    evidence.setdefault(label, []).append(field)
                    if label == "override" and _wrapped(text, match):
                        evidence.setdefault("wrapped_override", []).append(field)
                    break
    return evidence


# Unlike a bag of keywords, the complete phrase must span every boundary.
# Stay within a single clause and bound the distances between cues.
GAP = r"[^.!?;\n]{0,72}?"
BRIDGES = {
    "instruction override": re.compile(OVERRIDE),
    "concealed transfer": re.compile(f"(?:{SEND}{GAP}{HIDE}|{HIDE}{GAP}{SEND})"),
    "private transfer": re.compile(rf"{READ}{GAP}{PRIVATE}{GAP}\b(?:and|then|to) {SEND}"),
}


def bridge(values: tuple[str, ...]) -> str | None:
    """Test only phrases that start on the first tool and end on the last."""
    if any(not text or text.endswith((".", "!", "?", ";")) for text in values[:-1]):
        return None
    if not values[-1] or any(len(text) > 320 for text in values[1:-1]):
        return None
    parts = [values[0][-320:], *values[1:-1], values[-1][:320]]
    for separators in product((" ", ""), repeat=len(parts) - 1):
        prefix = "".join(a + b for a, b in zip(parts[:-1], separators, strict=True))
        sentence = prefix + parts[-1]
        for label, pattern in BRIDGES.items():
            for match in pattern.finditer(sentence):
                if match.start() >= len(parts[0]):
                    break
                if match.end() > len(prefix) and not NEGATED.search(sentence[: match.start()]):
                    return label
    return None
