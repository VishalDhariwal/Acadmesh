from __future__ import annotations

import re
from dataclasses import dataclass

QUERY_INTENTS = (
    "learn_concept",
    "learn_formula",
    "learn_derivation",
    "learn_algorithm",
    "solve_numerical",
    "find_example",
    "revise_topic",
    "find_prerequisites",
    "find_pyqs",
    "search_course_material",
)


@dataclass(frozen=True)
class RetrievalProfile:
    intent: str
    pedagogical_boosts: dict[str, float]
    content_type_boosts: dict[str, float]
    vector_weight: float
    fts_weight: float
    expand_adjacent: bool
    include_prerequisites: bool
    include_topic_outline: bool


_INTENT_PROFILES: dict[str, RetrievalProfile] = {
    "learn_concept": RetrievalProfile(
        intent="learn_concept",
        pedagogical_boosts={"definition": 0.014, "concept": 0.012, "outline": 0.006},
        content_type_boosts={"professor_ppt": 0.008, "lecture_notes": 0.008},
        vector_weight=1.1,
        fts_weight=0.9,
        expand_adjacent=False,
        include_prerequisites=True,
        include_topic_outline=True,
    ),
    "learn_formula": RetrievalProfile(
        intent="learn_formula",
        pedagogical_boosts={"formula": 0.020, "derivation": 0.010, "definition": 0.004},
        content_type_boosts={"professor_ppt": 0.006, "lecture_notes": 0.006},
        vector_weight=1.0,
        fts_weight=1.1,
        expand_adjacent=False,
        include_prerequisites=False,
        include_topic_outline=False,
    ),
    "learn_derivation": RetrievalProfile(
        intent="learn_derivation",
        pedagogical_boosts={"derivation": 0.022, "formula": 0.012, "concept": 0.004},
        content_type_boosts={"lecture_notes": 0.008, "professor_ppt": 0.006},
        vector_weight=1.0,
        fts_weight=1.0,
        expand_adjacent=True,
        include_prerequisites=True,
        include_topic_outline=False,
    ),
    "learn_algorithm": RetrievalProfile(
        intent="learn_algorithm",
        pedagogical_boosts={"algorithm": 0.022, "concept": 0.008, "numerical_example": 0.004},
        content_type_boosts={"professor_ppt": 0.008, "lecture_notes": 0.008},
        vector_weight=1.0,
        fts_weight=1.1,
        expand_adjacent=True,
        include_prerequisites=False,
        include_topic_outline=True,
    ),
    "solve_numerical": RetrievalProfile(
        intent="solve_numerical",
        pedagogical_boosts={"numerical_example": 0.022, "formula": 0.012, "algorithm": 0.006},
        content_type_boosts={"solved_examples": 0.014, "professor_ppt": 0.006, "pyq": 0.005},
        vector_weight=1.0,
        fts_weight=1.0,
        expand_adjacent=True,
        include_prerequisites=False,
        include_topic_outline=False,
    ),
    "find_example": RetrievalProfile(
        intent="find_example",
        pedagogical_boosts={"numerical_example": 0.020, "concept": 0.006},
        content_type_boosts={"solved_examples": 0.014, "professor_ppt": 0.008},
        vector_weight=1.0,
        fts_weight=1.0,
        expand_adjacent=False,
        include_prerequisites=False,
        include_topic_outline=False,
    ),
    "revise_topic": RetrievalProfile(
        intent="revise_topic",
        pedagogical_boosts={"outline": 0.014, "definition": 0.012, "formula": 0.012},
        content_type_boosts={"syllabus": 0.010, "professor_ppt": 0.008},
        vector_weight=1.0,
        fts_weight=1.0,
        expand_adjacent=False,
        include_prerequisites=True,
        include_topic_outline=True,
    ),
    "find_prerequisites": RetrievalProfile(
        intent="find_prerequisites",
        pedagogical_boosts={"outline": 0.015, "definition": 0.010, "concept": 0.006},
        content_type_boosts={"syllabus": 0.012, "professor_ppt": 0.006},
        vector_weight=1.0,
        fts_weight=1.0,
        expand_adjacent=False,
        include_prerequisites=True,
        include_topic_outline=True,
    ),
    "find_pyqs": RetrievalProfile(
        intent="find_pyqs",
        pedagogical_boosts={"pyq": 0.025, "numerical_example": 0.008},
        content_type_boosts={"pyq": 0.025},
        vector_weight=0.85,
        fts_weight=1.25,
        expand_adjacent=False,
        include_prerequisites=False,
        include_topic_outline=False,
    ),
    "search_course_material": RetrievalProfile(
        intent="search_course_material",
        pedagogical_boosts={},
        content_type_boosts={"professor_ppt": 0.004, "lecture_notes": 0.004},
        vector_weight=1.0,
        fts_weight=1.0,
        expand_adjacent=False,
        include_prerequisites=False,
        include_topic_outline=False,
    ),
}

_INTENT_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "find_pyqs",
        re.compile(
            r"\b(?:pyqs?|previous[\s-]*year|past\s+papers?|exam\s+questions?|mid[\s-]*sem|end[\s-]*sem)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "find_prerequisites",
        re.compile(
            r"\b(?:prerequisites?|before\s+learning|what\s+should\s+i\s+know\s+before|dependenc(?:y|ies))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "solve_numerical",
        re.compile(
            r"\b(?:numerical|solve|calculate|compute|minimize\s+the|convert\s+.*to|construct\s+(?:a|the)\s+(?:dfa|nfa|cfg|pda|tm))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "find_example",
        re.compile(
            r"\b(?:examples?|worked\s+out|solved\s+problems?|illustrate|sample\s+problem)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "learn_derivation",
        re.compile(
            r"\b(?:derive|derivation|prove|proof\s+of|how\s+is\s+.*derived)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "learn_formula",
        re.compile(
            r"\b(?:formula|formulas|formulae|equation|equations|identity|theorem\s+statement)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "learn_algorithm",
        re.compile(
            r"\b(?:algorithm|pseudocode|steps\s+(?:for|of|to)|procedure|complexity\s+of)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "revise_topic",
        re.compile(
            r"\b(?:revise|revision|quick\s+summary|recap|cheat\s*sheet|overview\s+of)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "learn_concept",
        re.compile(
            r"\b(?:explain|what\s+is|define|definition|concept|understand|meaning\s+of|from\s+scratch|intuition)\b",
            re.IGNORECASE,
        ),
    ),
]


def classify_query_intent(query: str, explicit_intent: str | None = None) -> tuple[str, float]:
    """Return (intent_name, confidence) for a student query."""
    if explicit_intent and explicit_intent in _INTENT_PROFILES:
        return explicit_intent, 1.0

    for intent_name, pattern in _INTENT_RULES:
        if pattern.search(query):
            return intent_name, 0.9

    return "search_course_material", 0.65


def get_retrieval_profile(intent: str) -> RetrievalProfile:
    return _INTENT_PROFILES.get(intent, _INTENT_PROFILES["search_course_material"])
