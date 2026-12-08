from __future__ import annotations

from app.services.retrieval.fts import build_fts_query_plan
from app.services.retrieval.intent import classify_query_intent, get_retrieval_profile
from app.services.retrieval.query_cache import QueryEmbeddingCache


def test_intent_classifier_covers_all_10_categories() -> None:
    cases = [
        ("Explain DBSCAN from scratch", "learn_concept"),
        ("What is the formula for Shannon entropy?", "learn_formula"),
        ("Derive the Pumping Lemma proof for regular languages", "learn_derivation"),
        ("Write the algorithm and time complexity of CYK", "learn_algorithm"),
        ("Solve a numerical to minimize the given DFA", "solve_numerical"),
        ("Give me a worked example of Chomsky Normal Form", "find_example"),
        ("Give me a quick revision summary of Unit 3", "revise_topic"),
        ("What are the prerequisites before learning Pushdown Automata?", "find_prerequisites"),
        ("Find previous-year questions from Unit 3", "find_pyqs"),
        ("Automata Theory syllabus textbooks", "search_course_material"),
    ]
    for query, expected in cases:
        intent, conf = classify_query_intent(query)
        assert intent == expected
        assert conf >= 0.65
        profile = get_retrieval_profile(intent)
        assert profile.intent == expected


def test_fts_query_plan_strips_conversational_filler_and_extracts_unit() -> None:
    plan1 = build_fts_query_plan("Explain DFA minimization using my professor's notes")
    assert plan1.unit_number_hint is None
    assert "DFA" in plan1.focused_terms
    assert "minimization" in plan1.focused_terms
    assert "professor" not in [t.lower() for t in plan1.focused_terms]

    plan2 = build_fts_query_plan("Find previous-year questions from Unit 3")
    assert plan2.unit_number_hint == 3
    assert len(plan2.or_websearch_query) > 0


def test_query_embedding_cache_lru_and_ttl() -> None:
    cache = QueryEmbeddingCache(max_size=2, ttl_seconds=60.0)
    cache.set(model_name="bge", version="v1.5", query="Explain DFA", vector=[1.0, 0.0])
    cache.set(model_name="bge", version="v1.5", query="Query 2", vector=[0.0, 1.0])
    # Refresh "Explain DFA" so "Query 2" becomes least recently used
    assert cache.get(model_name="bge", version="v1.5", query="  explain   dfa ") == [1.0, 0.0]
    assert cache.hits == 1

    cache.set(model_name="bge", version="v1.5", query="Query 3", vector=[0.5, 0.5])
    assert cache.get(model_name="bge", version="v1.5", query="Query 2") is None
    assert cache.get(model_name="bge", version="v1.5", query="Explain DFA") == [1.0, 0.0]

    expired_cache = QueryEmbeddingCache(max_size=4, ttl_seconds=-1.0)
    expired_cache.set(model_name="bge", version="v1.5", query="Stale", vector=[1.0])
    assert expired_cache.get(model_name="bge", version="v1.5", query="Stale") is None
