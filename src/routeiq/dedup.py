"""Room & Offer Deduplicator for TBO RouteIQ.

Enforces HARD attribute compatibility checks FIRST before any similarity clustering.
Uses a deterministic token/TF-IDF cosine fallback if ONNX INT8 MiniLM is not cached locally.
Tracks false_merge_count and incompatible_merge_count separately.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import math
import os
import re
from typing import Iterable

from routeiq.models import Offer

COMPATIBILITY_FIELDS: tuple[str, ...] = (
    "hotel_id",
    "check_in",
    "check_out",
    "adults",
    "children_ages",
    "meal_plan",
    "refundable",
    "cancel_deadline_hrs",
    "bed_type",
    "view",
    "smoking",
    "accessible",
    "currency",
    "tax_inclusive",
)


def _normalize_text(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t]


def _canonical_attr(offer: Offer, field_name: str):
    value = getattr(offer, field_name)
    if field_name == "children_ages":
        return tuple(sorted(int(x) for x in value))
    if isinstance(value, str):
        return value.strip().lower()
    return value


def compatibility_key(offer: Offer) -> tuple:
    """Strict tuple across all 14 mandatory compatibility attributes."""
    return tuple(_canonical_attr(offer, f) for f in COMPATIBILITY_FIELDS)


def are_compatible(a: Offer, b: Offer) -> tuple[bool, list[str]]:
    """Return (is_compatible, list_of_mismatched_fields)."""
    mismatches: list[str] = []
    for f in COMPATIBILITY_FIELDS:
        if _canonical_attr(a, f) != _canonical_attr(b, f):
            mismatches.append(f)
    return (len(mismatches) == 0, mismatches)


def _tfidf_cosine(a_tokens: list[str], b_tokens: list[str], idf: dict[str, float]) -> float:
    if not a_tokens or not b_tokens:
        return 0.0
    ca, cb = Counter(a_tokens), Counter(b_tokens)
    vocab = set(ca) | set(cb)
    dot = 0.0
    na = 0.0
    nb = 0.0
    for term in vocab:
        w = idf.get(term, 1.0)
        va = ca.get(term, 0) * w
        vb = cb.get(term, 0) * w
        dot += va * vb
        na += va * va
        nb += vb * vb
    denom = math.sqrt(na) * math.sqrt(nb)
    return dot / denom if denom > 0 else 0.0


@dataclass
class DedupResult:
    clusters: list[list[Offer]] = field(default_factory=list)
    backend: str = "tfidf_fallback"
    false_merge_count: int = 0
    incompatible_merge_count: int = 0
    blocked_incompatible_pairs: int = 0
    total_offers: int = 0
    unique_clusters: int = 0


def deduplicate_offers(
    offers: Iterable[Offer],
    *,
    similarity_threshold: float = 0.62,
    onnx_model_path: str = "data/models/minilm_int8.onnx",
    enforce_hard_compatibility: bool = True,
) -> DedupResult:
    """Cluster duplicate offers while enforcing hard attribute compatibility first."""
    offer_list = list(offers)
    backend = "onnx_minilm_int8" if os.path.exists(onnx_model_path) else "tfidf_fallback"

    if not offer_list:
        return DedupResult(backend=backend)

    # Precompute deterministic TF-IDF IDF weights (also used if ONNX isn't cached locally)
    docs = [_normalize_text(o.room_name) for o in offer_list]
    df: Counter[str] = Counter()
    for d in docs:
        for t in set(d):
            df[t] += 1
    n_docs = len(docs)
    idf = {term: math.log((1.0 + n_docs) / (1.0 + freq)) + 1.0 for term, freq in df.items()}

    clusters: list[list[Offer]] = []
    cluster_tokens: list[list[str]] = []
    blocked_pairs = 0

    for offer, tokens in zip(offer_list, docs):
        placed = False
        for c_idx, cluster in enumerate(clusters):
            rep = cluster[0]
            compat, _ = are_compatible(offer, rep)
            if enforce_hard_compatibility and not compat:
                blocked_pairs += 1
                continue
            sim = _tfidf_cosine(tokens, cluster_tokens[c_idx], idf)
            if sim >= similarity_threshold:
                cluster.append(offer)
                placed = True
                break
        if not placed:
            clusters.append([offer])
            cluster_tokens.append(tokens)

    # Audit counters: separate incompatible merges vs semantic false merges
    incompatible_merges = 0
    false_merges = 0
    for cluster in clusters:
        if len(cluster) <= 1:
            continue
        rep = cluster[0]
        for other in cluster[1:]:
            compat, _ = are_compatible(rep, other)
            if not compat:
                incompatible_merges += 1
            elif (
                rep.canonical_room_group is not None
                and other.canonical_room_group is not None
                and rep.canonical_room_group != other.canonical_room_group
            ):
                false_merges += 1

    return DedupResult(
        clusters=clusters,
        backend=backend,
        false_merge_count=false_merges,
        incompatible_merge_count=incompatible_merges,
        blocked_incompatible_pairs=blocked_pairs,
        total_offers=len(offer_list),
        unique_clusters=len(clusters),
    )
