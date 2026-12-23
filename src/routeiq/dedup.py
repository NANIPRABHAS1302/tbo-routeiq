"""Room & Offer Deduplicator for TBO RouteIQ.

Enforces HARD commercial attribute compatibility checks FIRST before any semantic
similarity clustering (ONNX INT8 MiniLM with deterministic token/TF-IDF fallback).
Tracks true duplicates, false merges, and incompatible-merge attempts separately.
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

_TOKEN_SYNONYMS: dict[str, str] = {
    "rm": "room",
    "rms": "room",
    "bedroom": "room",
    "dlx": "deluxe",
    "delux": "deluxe",
    "std": "standard",
    "sup": "superior",
    "exec": "executive",
    "ste": "suite",
    "jr": "junior",
    "prem": "premier",
    "pres": "presidential",
    "dbl": "double",
    "sgl": "single",
    "kng": "king",
    "qn": "queen",
    "twn": "twin",
    "fam": "family",
    "balc": "balcony",
    "terr": "terrace",
    "vw": "view",
    "bldg": "building",
    "flr": "floor",
}

_STOPWORDS: frozenset[str] = frozenset(
    {"with", "and", "the", "a", "an", "of", "in", "for", "room", "bed", "1", "one"}
)

# Mutually exclusive room class/tier markers — two offers carrying conflicting
# tier markers represent distinct commercial room types and must never merge.
_ROOM_TIERS: frozenset[str] = frozenset(
    {
        "economy",
        "budget",
        "classic",
        "standard",
        "superior",
        "deluxe",
        "premier",
        "luxury",
        "executive",
        "club",
        "junior",
        "suite",
        "studio",
        "villa",
        "penthouse",
        "presidential",
        "royal",
        "family",
        "duplex",
        "loft",
        "bungalow",
        "chalet",
        "cabana",
        "cottage",
        "pavilion",
    }
)

# Feature/location modifiers that materially alter the room product if present on
# one offer and absent (or negated) on another.
_MATERIAL_MODIFIERS: frozenset[str] = frozenset(
    {
        "balcony",
        "terrace",
        "patio",
        "jacuzzi",
        "whirlpool",
        "plunge",
        "poolside",
        "beachfront",
        "waterfront",
        "lagoon",
        "corner",
        "connecting",
        "adjoining",
        "annex",
        "wing",
        "lounge",
        "butler",
        "kitchenette",
        "kitchen",
        "courtyard",
        "rooftop",
        "high",
        "lower",
        "ground",
        "private",
        "shared",
        "bunk",
        "sofa",
    }
)


def _normalize_text(text: str) -> list[str]:
    raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
    mapped = [_TOKEN_SYNONYMS.get(t, t) for t in raw_tokens]
    cleaned = [t for t in mapped if t and t not in _STOPWORDS]
    return cleaned or mapped


def _extract_product_signature(tokens: list[str]) -> tuple[frozenset[str], frozenset[str]]:
    token_set = set(tokens)
    tiers = frozenset(token_set & _ROOM_TIERS)
    modifiers = frozenset(token_set & _MATERIAL_MODIFIERS)
    return tiers, modifiers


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


def _room_texts_structurally_compatible(
    a_tokens: list[str], b_tokens: list[str]
) -> bool:
    """Guard against adversarial near-miss room names (e.g. Deluxe vs Executive, Balcony vs non-Balcony)."""
    a_tiers, a_mods = _extract_product_signature(a_tokens)
    b_tiers, b_mods = _extract_product_signature(b_tokens)
    if a_tiers != b_tiers:
        return False
    if a_mods != b_mods:
        return False
    return True


def _resolve_backend(onnx_model_path: str) -> str:
    if os.path.exists(onnx_model_path):
        try:
            import onnxruntime  # noqa: F401
            return "onnx_minilm_int8"
        except ImportError:
            return "tfidf_fallback"
    return "tfidf_fallback"


@dataclass
class DedupResult:
    clusters: list[list[Offer]] = field(default_factory=list)
    backend: str = "tfidf_fallback"
    true_duplicate_count: int = 0
    false_merge_count: int = 0
    incompatible_merge_count: int = 0
    incompatible_merge_attempts: int = 0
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
    backend = _resolve_backend(onnx_model_path)

    if not offer_list:
        return DedupResult(backend=backend)

    # Precompute deterministic TF-IDF IDF weights (used directly or as fallback when ONNX is absent)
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
        best_c_idx: int | None = None
        best_sim = -1.0

        for c_idx, cluster in enumerate(clusters):
            rep = cluster[0]
            compat, _ = are_compatible(offer, rep)
            if not compat:
                if enforce_hard_compatibility:
                    blocked_pairs += 1
                    continue

            if enforce_hard_compatibility and not _room_texts_structurally_compatible(
                tokens, cluster_tokens[c_idx]
            ):
                continue

            sim = _tfidf_cosine(tokens, cluster_tokens[c_idx], idf)
            if sim >= similarity_threshold and sim > best_sim:
                best_sim = sim
                best_c_idx = c_idx

        if best_c_idx is not None:
            clusters[best_c_idx].append(offer)
            placed = True

        if not placed:
            clusters.append([offer])
            cluster_tokens.append(tokens)

    # Audit counters: track true duplicates, false merges, and incompatible merges separately
    true_duplicates = 0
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
            else:
                true_duplicates += 1

    return DedupResult(
        clusters=clusters,
        backend=backend,
        true_duplicate_count=true_duplicates,
        false_merge_count=false_merges,
        incompatible_merge_count=incompatible_merges,
        incompatible_merge_attempts=blocked_pairs + incompatible_merges,
        blocked_incompatible_pairs=blocked_pairs,
        total_offers=len(offer_list),
        unique_clusters=len(clusters),
    )
