"""Image Enrichment & Deduplication Pipeline (Phase 3.6F).

Processes permitted local / representative synthetic imagery using Pillow:
- Image validation, resolution & aspect-ratio checks, low-quality detection.
- Exact duplicate detection (SHA-256 byte hash) kept STRICTLY separate from
  perceptual near-duplicate detection (64-bit difference hash / dHash Hamming distance).
- Representative hero image selection per category without deleting original assets.
- Records source attribution & usage permissions.
- Explicit invariant: visual similarity alone is NEVER treated as proof of property identity.
- Category galleries only return categories with available imagery.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any

from PIL import Image

SUPPORTED_GALLERY_CATEGORIES: tuple[str, ...] = (
    "exterior",
    "rooms",
    "dining",
    "amenities",
    "sightseeing",
)


@dataclass(frozen=True)
class SupplierImageAsset:
    asset_id: str
    supplier_id: str
    category: str
    file_path: str
    web_url: str
    source_attribution: str
    usage_permission: str = "synthetic_prototype_permitted"
    is_synthetic: bool = True


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _compute_dhash_64(img: Image.Image) -> int:
    """Compute a 64-bit perceptual difference hash (9x8 grayscale horizontal gradient)."""
    gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
    bits = 0
    for row in range(8):
        row_start = row * 9
        for col in range(8):
            left = pixels[row_start + col]
            right = pixels[row_start + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return bits


def hamming_distance_64(h1: int, h2: int) -> int:
    return (h1 ^ h2).bit_count()


def inspect_image_asset(
    asset: SupplierImageAsset,
    *,
    min_width: int = 320,
    min_height: int = 200,
) -> dict[str, Any]:
    """Validate a single image file, compute resolution/aspect/quality, exact SHA-256 & perceptual dHash."""
    p = Path(asset.file_path)
    if not p.exists() or not p.is_file():
        return {
            "asset_id": asset.asset_id,
            "supplier_id": asset.supplier_id,
            "category": asset.category,
            "web_url": asset.web_url,
            "valid": False,
            "low_quality": True,
            "quality_issues": ["file_missing_offline_fallback"],
            "width": None,
            "height": None,
            "aspect_ratio": None,
            "sha256": None,
            "dhash_hex": None,
            "dhash_int": None,
            "source_attribution": asset.source_attribution,
            "usage_permission": asset.usage_permission,
            "is_synthetic": asset.is_synthetic,
        }

    sha = _compute_sha256(p)
    suffix = p.suffix.lower()

    # Handle SVG representative vector assets cleanly (no raster decoding error)
    if suffix == ".svg":
        return {
            "asset_id": asset.asset_id,
            "supplier_id": asset.supplier_id,
            "category": asset.category,
            "web_url": asset.web_url,
            "valid": True,
            "format": "SVG",
            "low_quality": False,
            "quality_issues": [],
            "width": 640,
            "height": 400,
            "aspect_ratio": 1.6,
            "sha256": sha,
            "dhash_hex": None,
            "dhash_int": None,
            "source_attribution": asset.source_attribution,
            "usage_permission": asset.usage_permission,
            "is_synthetic": asset.is_synthetic,
        }

    try:
        with Image.open(p) as im:
            im.load()
            w, h = im.size
            fmt = im.format or suffix.lstrip(".").upper()
            ar = round(w / h, 3) if h > 0 else 0.0
            dhash_val = _compute_dhash_64(im)
            issues: list[str] = []
            if w < min_width or h < min_height:
                issues.append(f"low_resolution({w}x{h})")
            if ar < 0.5 or ar > 2.8:
                issues.append(f"extreme_aspect_ratio({ar})")
            return {
                "asset_id": asset.asset_id,
                "supplier_id": asset.supplier_id,
                "category": asset.category,
                "web_url": asset.web_url,
                "valid": True,
                "format": fmt,
                "low_quality": len(issues) > 0,
                "quality_issues": issues,
                "width": w,
                "height": h,
                "aspect_ratio": ar,
                "sha256": sha,
                "dhash_hex": f"{dhash_val:016x}",
                "dhash_int": dhash_val,
                "source_attribution": asset.source_attribution,
                "usage_permission": asset.usage_permission,
                "is_synthetic": asset.is_synthetic,
            }
    except Exception as exc:
        return {
            "asset_id": asset.asset_id,
            "supplier_id": asset.supplier_id,
            "category": asset.category,
            "web_url": asset.web_url,
            "valid": False,
            "low_quality": True,
            "quality_issues": [f"decode_error:{type(exc).__name__}"],
            "width": None,
            "height": None,
            "aspect_ratio": None,
            "sha256": sha,
            "dhash_hex": None,
            "dhash_int": None,
            "source_attribution": asset.source_attribution,
            "usage_permission": asset.usage_permission,
            "is_synthetic": asset.is_synthetic,
        }


def enrich_image_gallery(
    assets: list[SupplierImageAsset],
    *,
    near_duplicate_hamming_threshold: int = 8,
) -> dict[str, Any]:
    """Run exact duplicate detection, separate perceptual near-duplicate detection, quality filtering & hero selection.

    Never deletes original supplier assets; returns non-destructive enriched gallery views.
    """
    inspected = [inspect_image_asset(a) for a in assets]

    seen_sha: dict[str, str] = {}
    exact_duplicates: list[dict[str, Any]] = []
    near_duplicates: list[dict[str, Any]] = []
    unique_valid: list[dict[str, Any]] = []

    for item in inspected:
        if not item["valid"]:
            continue
        sha = item["sha256"]
        if sha and sha in seen_sha:
            exact_duplicates.append(
                {
                    "duplicate_asset_id": item["asset_id"],
                    "canonical_asset_id": seen_sha[sha],
                    "sha256": sha,
                    "detection_type": "exact_sha256",
                }
            )
            continue
        if sha:
            seen_sha[sha] = item["asset_id"]

        # Separate perceptual near-duplicate detection (dHash)
        near_match = None
        if item["dhash_int"] is not None:
            for prev in unique_valid:
                if prev["dhash_int"] is not None:
                    dist = hamming_distance_64(item["dhash_int"], prev["dhash_int"])
                    if dist <= near_duplicate_hamming_threshold:
                        near_match = (prev["asset_id"], dist)
                        break

        if near_match is not None:
            near_duplicates.append(
                {
                    "near_duplicate_asset_id": item["asset_id"],
                    "reference_asset_id": near_match[0],
                    "hamming_distance": near_match[1],
                    "detection_type": "perceptual_dhash",
                }
            )
            continue

        unique_valid.append(item)

    # Select representative hero image (highest resolution non-low-quality image)
    candidates_hero = [x for x in unique_valid if not x["low_quality"]] or unique_valid
    candidates_hero.sort(key=lambda x: -((x["width"] or 0) * (x["height"] or 0)))
    hero = candidates_hero[0] if candidates_hero else None

    # Build category galleries ONLY for categories with available imagery
    galleries: dict[str, list[dict[str, Any]]] = {}
    for cat in SUPPORTED_GALLERY_CATEGORIES:
        cat_items = [
            {k: v for k, v in x.items() if k != "dhash_int"}
            for x in unique_valid
            if x["category"] == cat and not x["low_quality"]
        ]
        if cat_items:
            galleries[cat] = cat_items

    low_quality_assets = [
        {"asset_id": x["asset_id"], "issues": x["quality_issues"], "supplier_id": x["supplier_id"]}
        for x in inspected
        if x["low_quality"]
    ]

    return {
        "policy_note": "Visual similarity is NEVER used as standalone proof of property identity; original supplier assets are preserved.",
        "total_input_assets": len(assets),
        "valid_assets": sum(1 for x in inspected if x["valid"]),
        "exact_duplicate_count": len(exact_duplicates),
        "near_duplicate_count": len(near_duplicates),
        "low_quality_count": len(low_quality_assets),
        "selected_unique_count": len(unique_valid),
        "representative_hero": {k: v for k, v in hero.items() if k != "dhash_int"} if hero else None,
        "exact_duplicates": exact_duplicates,
        "near_duplicates": near_duplicates,
        "low_quality_assets": low_quality_assets,
        "available_categories": list(galleries.keys()),
        "galleries": galleries,
    }
