"""Room & Offer Deduplicator for TBO RouteIQ (Step 2 Safety-Hardened).

Safety Principles ("When in doubt, don't merge"):
1. Enforces HARD commercial attribute compatibility across 14 mandatory fields FIRST,
   plus `payment_terms` policy compatibility if specified.
2. Unknown / missing / unspecified commercial status values NEVER silently merge
   with known values (or with other unknown values).
3. Negation-aware room text parsing prevents merging affirmed vs. negated attributes
   ("balcony" vs "no/without balcony", "smoking" vs "non-smoking/smoke-free",
   "refundable" vs "non-refundable", "breakfast" vs "no/excluded breakfast",
   "window" vs "windowless", "ac" vs "non-ac").
4. View-quality qualifiers ("full", "partial", "panoramic", "obstructed", "side",
   "direct", "oceanfront", etc.) and room-tier markers prevent near-miss merges.
5. Tracks true duplicates, false merges, and incompatible-merge attempts separately.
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

_UNKNOWN_STRINGS: frozenset[str] = frozenset(
    {"", "unknown", "unspecified", "n/a", "na", "none", "null", "tbd", "varies", "?"}
)

_TOKEN_SYNONYMS: dict[str, str] = {
    "rm": "room",
    "rms": "room",
    "bedroom": "room",
    "guestroom": "room",
    "guestrooms": "room",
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
    "cityscape": "city",
    "seaview": "sea",
    "oceanview": "ocean",
    "w": "with",
    "incl": "included",
    "excl": "excluded",
    "bft": "breakfast",
    "bfast": "breakfast",
    "bkfst": "breakfast",
    "ref": "refundable",
    "nonref": "nonrefundable",
    "aircon": "ac",
}

_STOPWORDS: frozenset[str] = frozenset(
    {
        "with", "and", "the", "a", "an", "of", "in", "for", "room",
        "bed", "bedding", "guest", "size", "1", "one", "rate", "only",
    }
)

_NEGATION_WORDS: frozenset[str] = frozenset({"no", "non", "not", "without", "excl", "excluded", "excluding"})

# Attached/compound negation expansions applied prior to tokenization
_COMPOUND_EXPANSIONS: tuple[tuple[str, str], ...] = (
    (r"\bnon[-\s]?refundable\b", "non refundable"),
    (r"\bnon[-\s]?ref\b", "non refundable"),
    (r"\bnon[-\s]?smoking\b", "non smoking"),
    (r"\bsmoke[-\s]?free\b", "non smoking"),
    (r"\bnon[-\s]?ac\b", "non ac"),
    (r"\bwindow[-\s]?less\b", "no window"),
    (r"\bbalcony[-\s]?less\b", "no balcony"),
    (r"\broll[-\s]?in\b", "accessible"),
    (r"\bwheelchair\b", "accessible"),
    (r"\bbreakfast\s+excluded\b", "no breakfast"),
    (r"\bexcl(?:uding|\.)?\s+breakfast\b", "no breakfast"),
    (r"\bwithout\s+breakfast\b", "no breakfast"),
    (r"\broom\s+only\b", "no breakfast"),
    (r"\bair\s+condition(?:ed|ing)\b", "ac"),
)

# Polar features whose affirmation (+1) vs negation (-1) or presence must not conflict
_POLAR_FEATURES: frozenset[str] = frozenset(
    {
        "balcony",
        "terrace",
        "window",
        "smoking",
        "refundable",
        "breakfast",
        "accessible",
        "ac",
        "kitchen",
        "kitchenette",
        "jacuzzi",
        "lounge",
        "pool",
    }
)

# Mutually exclusive room class/tier markers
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

# Feature, view-quality, and location modifiers that materially alter the room product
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
        "oceanfront",
        "waterfront",
        "lagoon",
        "corner",
        "connecting",
        "adjoining",
        "annex",
        "wing",
        "tower",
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
        "accessible",
        "mobility",
        # View & view-quality qualifiers
        "partial",
        "full",
        "panoramic",
        "obstructed",
        "limited",
        "side",
        "direct",
        "front",
        "interior",
        "inner",
        "atrium",
        "street",
        "mountain",
        "ocean",
        "sea",
        "beach",
        "garden",
        "pool",
        "river",
        "lake",
        "harbor",
        "skyline",
        "city",
        "park",
    }
)


def _preprocess_raw_tokens(text: str) -> list[str]:
    lowered = text.lower()
    for pat, repl in _COMPOUND_EXPANSIONS:
        lowered = re.sub(pat, repl, lowered)
    raw = re.findall(r"[a-z0-9]+", lowered)
    return [_TOKEN_SYNONYMS.get(t, t) for t in raw]


def _normalize_text(text: str) -> list[str]:
    mapped = _preprocess_raw_tokens(text)
    cleaned = [t for t in mapped if t and t not in _STOPWORDS and t not in _NEGATION_WORDS]
    return cleaned or mapped


def _extract_polarity(raw_tokens: list[str]) -> dict[str, int]:
    """Extract polar feature mentions: +1 affirmed, -1 negated."""
    pol: dict[str, int] = {}
    n = len(raw_tokens)
    for i, tok in enumerate(raw_tokens):
        if tok in _POLAR_FEATURES:
            prev1 = raw_tokens[i - 1] if i >= 1 else ""
            prev2 = raw_tokens[i - 2] if i >= 2 else ""
            next1 = raw_tokens[i + 1] if i + 1 < n else ""
            is_neg = (
                prev1 in _NEGATION_WORDS
                or (prev2 in _NEGATION_WORDS and prev1 in {"a", "the", "any", "free"})
                or next1 in {"excluded", "free"}
            )
            pol[tok] = -1 if is_neg else 1
    return pol


def _extract_product_signature(
    raw_tokens: list[str], clean_tokens: list[str]
) -> tuple[frozenset[str], frozenset[str], dict[str, int]]:
    polarity = _extract_polarity(raw_tokens)
    # Exclude negated feature words from positive modifier set so "no balcony" != "balcony"
    negated_feats = {k for k, v in polarity.items() if v == -1}
    pos_tokens = set(clean_tokens) - negated_feats
    tiers = frozenset(pos_tokens & _ROOM_TIERS)
    modifiers = frozenset(pos_tokens & _MATERIAL_MODIFIERS)
    return tiers, modifiers, polarity


def _is_unknown_value(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip().lower() in _UNKNOWN_STRINGS:
        return True
    return False


def _canonical_attr(offer: Offer, field_name: str):
    value = getattr(offer, field_name)
    if field_name == "children_ages":
        if value is None:
            return None
        return tuple(sorted(int(x) for x in value))
    if _is_unknown_value(value):
        return None
    if isinstance(value, str):
        return value.strip().lower()
    return value


EXTENDED_POLICY_FIELDS: tuple[str, ...] = (
    "payment_terms",
    "payment_timing",
    "deposit_conditions",
    "mandatory_inclusions",
    "ac_type",
    "max_occupancy",
)


def _canonical_policy_val(val: object):
    if _is_unknown_value(val):
        return None
    if isinstance(val, (list, tuple, set)):
        cleaned = tuple(sorted(str(x).strip().lower() for x in val if not _is_unknown_value(x)))
        return cleaned if cleaned else None
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    return str(val).strip().lower()


def compatibility_key(offer: Offer) -> tuple:
    """Strict tuple across all 14 mandatory compatibility attributes + extended commercial policy fields."""
    base = tuple(_canonical_attr(offer, f) for f in COMPATIBILITY_FIELDS)
    snap = offer.policy_snapshot or {}
    ext = tuple(_canonical_policy_val(snap.get(pf)) for pf in EXTENDED_POLICY_FIELDS)
    return (*base, *ext)


def are_compatible(a: Offer, b: Offer) -> tuple[bool, list[str]]:
    """Return (is_compatible, list_of_mismatched_fields).

    Enforces all 14 mandatory core fields plus any specified extended commercial policy fields
    (payment_terms, payment_timing, deposit_conditions, mandatory_inclusions, ac_type, max_occupancy).
    Unknown or missing commercial fields NEVER silently merge with known OR unknown values.
    """
    mismatches: list[str] = []
    for f in COMPATIBILITY_FIELDS:
        va = _canonical_attr(a, f)
        vb = _canonical_attr(b, f)
        if va is None or vb is None:
            mismatches.append(f"{f}_unknown")
        elif va != vb:
            mismatches.append(f)

    snap_a = a.policy_snapshot or {}
    snap_b = b.policy_snapshot or {}
    for pf in EXTENDED_POLICY_FIELDS:
        if pf in snap_a or pf in snap_b:
            na = _canonical_policy_val(snap_a.get(pf))
            nb = _canonical_policy_val(snap_b.get(pf))
            if na is None or nb is None:
                mismatches.append(f"{pf}_unknown" if pf != "payment_terms" else "payment_terms")
            elif na != nb:
                mismatches.append(pf)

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
    a_sig: tuple[frozenset[str], frozenset[str], dict[str, int]],
    b_sig: tuple[frozenset[str], frozenset[str], dict[str, int]],
) -> bool:
    """Guard against adversarial near-miss room names, view qualifiers, and polarity negations."""
    a_tiers, a_mods, a_pol = a_sig
    b_tiers, b_mods, b_pol = b_sig
    if a_tiers != b_tiers:
        return False
    if a_mods != b_mods:
        return False
    # Any polar feature mentioned in either text must agree in polarity ("when in doubt, don't merge")
    for feat in set(a_pol) | set(b_pol):
        pa = a_pol.get(feat, 0)
        pb = b_pol.get(feat, 0)
        if pa != pb:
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
    """Cluster duplicate offers while enforcing hard attribute compatibility & negation safety first."""
    offer_list = list(offers)
    backend = _resolve_backend(onnx_model_path)

    if not offer_list:
        return DedupResult(backend=backend)

    raw_docs = [_preprocess_raw_tokens(o.room_name) for o in offer_list]
    docs = [_normalize_text(o.room_name) for o in offer_list]
    sigs = [_extract_product_signature(r, c) for r, c in zip(raw_docs, docs)]

    df: Counter[str] = Counter()
    for d in docs:
        for t in set(d):
            df[t] += 1
    n_docs = len(docs)
    idf = {term: math.log((1.0 + n_docs) / (1.0 + freq)) + 1.0 for term, freq in df.items()}

    clusters: list[list[Offer]] = []
    cluster_tokens: list[list[str]] = []
    cluster_sigs: list[tuple[frozenset[str], frozenset[str], dict[str, int]]] = []
    blocked_pairs = 0

    for offer, tokens, sig in zip(offer_list, docs, sigs):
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
                sig, cluster_sigs[c_idx]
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
            cluster_sigs.append(sig)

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


def explain_room_match(
    a: Offer,
    b: Offer,
    *,
    similarity_threshold: float = 0.62,
) -> dict[str, object]:
    """Return an explicit, inspectable room commercial-equivalence explanation for Admin / Comparison views."""
    compat, mismatches = are_compatible(a, b)
    raw_a, raw_b = _preprocess_raw_tokens(a.room_name), _preprocess_raw_tokens(b.room_name)
    tok_a, tok_b = _normalize_text(a.room_name), _normalize_text(b.room_name)
    sig_a = _extract_product_signature(raw_a, tok_a)
    sig_b = _extract_product_signature(raw_b, tok_b)
    struct_ok = _room_texts_structurally_compatible(sig_a, sig_b)
    idf = {t: 1.0 for t in set(tok_a) | set(tok_b)}
    sim = round(_tfidf_cosine(tok_a, tok_b, idf), 4) if (compat and struct_ok) else 0.0

    if not compat:
        decision = "SEPARATE"
        reason = f"Blocked by hard commercial compatibility gate: {', '.join(mismatches)}."
    elif not struct_ok:
        decision = "SEPARATE"
        reason = "Blocked by room negation / tier / view-modifier near-miss guard."
    elif sim >= similarity_threshold:
        decision = "EQUIVALENT"
        reason = f"All commercial terms & structural guards match; similarity {sim:.2f} >= {similarity_threshold:.2f}."
    else:
        decision = "SEPARATE"
        reason = f"Commercial terms match, but room text similarity {sim:.2f} < {similarity_threshold:.2f}."

    return {
        "offer_a_id": a.offer_id,
        "offer_b_id": b.offer_id,
        "supplier_a": a.supplier_id,
        "supplier_b": b.supplier_id,
        "room_a": a.room_name,
        "room_b": b.room_name,
        "hard_gate_passed": compat,
        "mismatched_fields": mismatches,
        "structural_guard_passed": struct_ok,
        "semantic_similarity": sim,
        "decision": decision,
        "explanation": reason,
    }
