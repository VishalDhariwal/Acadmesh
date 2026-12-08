from __future__ import annotations

import re
from dataclasses import dataclass

_UNIT_HINT_RE = re.compile(r"\b(?:unit|module)\s*[-:#]?\s*(\d+)\b", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-zA-Z0-9_+#.-]+")

_CONVERSATIONAL_FILLER = {
    "a",
    "about",
    "all",
    "an",
    "and",
    "are",
    "at",
    "based",
    "by",
    "can",
    "do",
    "explain",
    "find",
    "for",
    "from",
    "give",
    "how",
    "i",
    "in",
    "is",
    "it",
    "me",
    "my",
    "note",
    "notes",
    "of",
    "on",
    "or",
    "please",
    "previous",
    "professor",
    "professors",
    "pyq",
    "pyqs",
    "question",
    "questions",
    "revise",
    "scratch",
    "search",
    "show",
    "solve",
    "tell",
    "the",
    "this",
    "to",
    "understand",
    "using",
    "what",
    "which",
    "with",
    "year",
    "years",
}


@dataclass(frozen=True)
class FTSQueryPlan:
    focused_terms: list[str]
    and_websearch_query: str
    or_websearch_query: str
    unit_number_hint: int | None


def build_fts_query_plan(raw_query: str) -> FTSQueryPlan:
    """Extract clean academic search terms and optional unit hint from natural-language queries."""
    unit_hint: int | None = None
    unit_match = _UNIT_HINT_RE.search(raw_query)
    if unit_match:
        try:
            unit_hint = int(unit_match.group(1))
        except ValueError:
            unit_hint = None

    raw_tokens = [tok.strip(".,:;!?()[]{}\"'") for tok in _TOKEN_RE.findall(raw_query)]
    raw_tokens = [t for t in raw_tokens if len(t) >= 2 or t.isdigit()]

    focused = [
        t
        for t in raw_tokens
        if t.lower() not in _CONVERSATIONAL_FILLER
        and not (unit_hint is not None and t.lower() in {"unit", "module", str(unit_hint)})
    ]

    if not focused:
        focused = [t for t in raw_tokens if t.lower() not in {"the", "a", "an", "is", "of", "in"}]
    if not focused:
        focused = [raw_query.strip()] if raw_query.strip() else []

    # Deduplicate while preserving order
    deduped: list[str] = []
    seen: set[str] = set()
    for term in focused:
        low = term.lower()
        if low not in seen:
            seen.add(low)
            deduped.append(term)

    and_query = " ".join(deduped[:8])
    or_query = " OR ".join(deduped[:8])
    return FTSQueryPlan(
        focused_terms=deduped,
        and_websearch_query=and_query,
        or_websearch_query=or_query,
        unit_number_hint=unit_hint,
    )
