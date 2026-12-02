"""Whether an LLM's summary may be shown (Stage 3).

The model is asked for `[{"text": "...", "cites": ["F3", "F7"]}, ...]`. The
answer is accepted **only if every line passes**, and otherwise thrown away
whole — a summary that is mostly grounded is still a summary with one invented
line in it:

1. it parses as a non-empty list of such objects, within the bullet limit;
2. every line cites at least one fact, and every cited id exists;
3. **every number in a line appears in a fact that line cites.** Not merely
   somewhere in the list: "BP 146/90" citing a fact about glucose fails.
4. no line is longer than `BULLET_MAX_CHARS`;
5. **no line reasons about causes or diagnoses** (`SPECULATIVE_PHRASES`): the
   brief says what was recorded and what to check, never why. Grounded numbers
   don't make "low BP may explain the giddiness" a fact.

Rule 2 is also the prompt-injection defence. Text inside a nurse's note or a
document is quoted data; an instruction hidden in it can at most make the
model write a line, and a line that isn't grounded in cited facts never
reaches a reader.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ...core.intelligence import BULLET_MAX_CHARS, SPECULATIVE_PHRASES
from ..documents.extraction import numbers_in
from .facts import FactList

_SPECULATIVE = re.compile(
    "|".join(
        rf"\b{re.escape(phrase[:-1])}" if phrase.endswith("*") else rf"\b{re.escape(phrase)}\b"
        for phrase in SPECULATIVE_PHRASES
    ),
    re.IGNORECASE,
)


_INLINE_CITES = re.compile(r"\s*\((?:F\d+[,;\s]*)+\)")


def speculative(text: str) -> bool:
    return bool(_SPECULATIVE.search(text))


@dataclass(frozen=True)
class Bullet:
    text: str
    cites: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"text": self.text, "cites": list(self.cites)}


def _parse(answer: str) -> list[dict] | None:
    start, end = answer.find("["), answer.rfind("]")
    if start == -1 or end <= start:
        return None
    try:
        items = json.loads(answer[start : end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(items, list) or not items:
        return None
    return items


def _numbers(text: str) -> list[float]:
    # Signs are meaningless here ("146/90 - steady"); compare magnitudes.
    return [abs(n) for n in numbers_in(text)]


def check(answer: str | None, facts: FactList, *, max_bullets: int) -> list[Bullet] | None:
    """The accepted bullets, or `None` if the answer fails any rule."""
    if not answer:
        return None
    items = _parse(answer)
    if items is None or len(items) > max_bullets:
        return None

    known = facts.by_id()
    bullets: list[Bullet] = []
    for item in items:
        if not isinstance(item, dict):
            return None
        text = item.get("text")
        cites = item.get("cites")
        if not isinstance(text, str) or not text.strip() or len(text) > BULLET_MAX_CHARS:
            return None
        if speculative(text):
            return None
        if not isinstance(cites, list) or not cites or not all(isinstance(c, str) and c in known for c in cites):
            return None
        allowed = [n for cite in cites for n in _numbers(known[cite].text)]
        if any(not any(abs(n - a) < 1e-9 for a in allowed) for n in _numbers(text)):
            return None
        clean = _INLINE_CITES.sub("", text).strip()
        bullets.append(Bullet(text=clean, cites=tuple(dict.fromkeys(cites))))
    return bullets
