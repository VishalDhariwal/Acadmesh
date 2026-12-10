from __future__ import annotations

from app.schemas.retrieval import RetrievedChunkRead


def _score_stream(stream: list[RetrievedChunkRead]) -> list[tuple[float, RetrievedChunkRead]]:
    if not stream:
        return []
    max_score = max((float(item.scores.final_score) for item in stream), default=1.0) or 1.0
    out: list[tuple[float, RetrievedChunkRead]] = []
    for rank_idx, item in enumerate(stream):
        rel = float(item.scores.final_score) / max_score
        fair_score = 0.65 * rel + 0.35 * (1.0 / (1.0 + 0.35 * rank_idx))
        out.append((fair_score, item))
    out.sort(key=lambda pair: pair[0], reverse=True)
    return out


def merge_retrieval_chunks(
    *,
    shared_chunks: list[RetrievedChunkRead],
    local_chunks: list[RetrievedChunkRead],
    top_k: int,
    max_chars: int,
) -> tuple[list[RetrievedChunkRead], bool]:
    """Merge shared and local chunks fairly with guaranteed dual-source slots and provenance."""
    k = max(1, top_k)
    scored_shared = _score_stream(shared_chunks)
    scored_local = _score_stream(local_chunks)

    # Guarantee comparative representation when both sources returned hits
    picked: list[tuple[float, RetrievedChunkRead]] = []
    picked_ids: set[str] = set()
    used_chars = 0
    truncated = False

    def _try_add(pair: tuple[float, RetrievedChunkRead]) -> bool:
        nonlocal used_chars, truncated
        cid = str(pair[1].chunk_id)
        if cid in picked_ids:
            return False
        text_len = len(pair[1].text)
        if picked and used_chars + text_len > max_chars:
            truncated = True
            return False
        picked_ids.add(cid)
        picked.append(pair)
        used_chars += text_len
        return True

    if scored_shared and scored_local and k >= 2:
        floor_each = max(1, k // 3)
        for pair in scored_shared[:floor_each]:
            if len(picked) < k:
                _try_add(pair)
        for pair in scored_local[:floor_each]:
            if len(picked) < k:
                _try_add(pair)

    combined = sorted(scored_shared + scored_local, key=lambda pair: pair[0], reverse=True)
    for pair in combined:
        if len(picked) >= k:
            break
        if str(pair[1].chunk_id) in picked_ids:
            continue
        if picked and used_chars + len(pair[1].text) > max_chars:
            truncated = True
            break
        _try_add(pair)

    picked.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in picked], truncated
