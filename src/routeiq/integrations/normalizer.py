"""Official TBO Hotel API v2.1 Inventory Normalizer (Phase 3.7).

Transforms documented TBO `/Search`, `/Hoteldetails`, and `/TBOHotelCodeList` JSON
responses into RouteIQ's internal schemas while strictly preserving:
- Original currency (NEVER silently converts USD -> INR or vice versa).
- Original commercial terms (refundability, cancellation policies, meal inclusions).
- Distinction between unavailable, unknown (`None`), and unsupported fields.
- Zero invented supplier identities (aggregated TBO offers remain `TBO_HOTEL_API`).
- Anti-double-charge flags (`quote_includes_occupancy=True`, `quote_includes_meal=True`)
  so local occupancy/meal surcharges are NEVER re-added to TBO quotations.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
import uuid

from routeiq.models import Offer

_STAR_MAP: dict[str, int] = {
    "onestar": 1,
    "1": 1,
    "twostar": 2,
    "2": 2,
    "threestar": 3,
    "3": 3,
    "fourstar": 4,
    "4": 4,
    "fivestar": 5,
    "5": 5,
}


def strip_html(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = re.sub(r"<[^>]+>", " ", str(raw))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned if cleaned else None


def parse_star_rating(raw: Any) -> int | None:
    if raw is None:
        return None
    key = re.sub(r"[^a-z0-9]", "", str(raw).strip().lower())
    return _STAR_MAP.get(key)


def parse_coordinates(hotel_meta: dict[str, Any]) -> tuple[float | None, float | None]:
    lat = hotel_meta.get("Latitude")
    lon = hotel_meta.get("Longitude")
    if lat is not None and lon is not None:
        try:
            return float(lat), float(lon)
        except (TypeError, ValueError):
            pass
    raw_map = str(hotel_meta.get("Map") or "").strip()
    if "|" in raw_map:
        parts = raw_map.split("|", 1)
    elif "," in raw_map:
        parts = raw_map.split(",", 1)
    else:
        parts = []
    if len(parts) == 2:
        try:
            return float(parts[0].strip()), float(parts[1].strip())
        except ValueError:
            pass
    return None, None


def normalize_tbo_meal_plan(meal_type: str | None, inclusion: str | None) -> str | None:
    combined = f"{meal_type or ''} {inclusion or ''}".strip().lower()
    if not combined:
        return None  # Explicitly unknown — never invented
    if "all_inclusive" in combined or "all inclusive" in combined:
        return "AI"
    if "full_board" in combined or "full board" in combined:
        return "FB"
    if "half_board" in combined or "half board" in combined:
        return "HB"
    if "breakfast" in combined or "bed_and_breakfast" in combined or "break_fast" in combined:
        return "BB"
    if "room_only" in combined or "room only" in combined:
        return "RO"
    return None


def parse_cancellation_deadline_hrs(cancel_policies: Any, check_in: str, refundable: bool | None) -> tuple[int | None, str | None]:
    """Extract earliest penalty deadline from TBO CancelPolicies without inventing deadlines."""
    if refundable is False:
        return 0, None
    if not isinstance(cancel_policies, list) or not cancel_policies:
        return None, None
    first = cancel_policies[0] if isinstance(cancel_policies[0], dict) else {}
    from_date = str(first.get("FromDate") or "").strip()
    if not from_date:
        return None, None
    # TBO typically formats FromDate as "DD-MM-YYYY HH:MM:SS" or ISO
    parsed_dt: datetime | None = None
    for fmt in ("%d-%m-%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            parsed_dt = datetime.strptime(from_date[:19], fmt).replace(tzinfo=timezone.utc)
            break
        except ValueError:
            continue
    if parsed_dt is None:
        return None, from_date
    try:
        ci_dt = datetime.strptime(check_in, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        hrs = max(0, int((ci_dt - parsed_dt).total_seconds() // 3600))
        return hrs, from_date
    except ValueError:
        return None, from_date


def infer_bed_type(room_name: str) -> str | None:
    low = (room_name or "").lower()
    if "king" in low:
        return "king"
    if "queen" in low:
        return "queen"
    if "twin" in low:
        return "twin"
    if "double" in low:
        return "double"
    if "single" in low:
        return "single"
    return None  # Explicitly unknown


def normalize_tbo_search_results(
    hotel_results: list[dict[str, Any]],
    *,
    hotel_metadata_by_code: dict[str, dict[str, Any]] | None = None,
    check_in: str,
    check_out: str,
    adults: int = 2,
    children_ages: list[int] | None = None,
    inventory_source_label: str = "TBO SANDBOX INVENTORY",
    latency_ms: float = 0.0,
) -> tuple[list[dict[str, Any]], list[Offer], dict[str, float | None]]:
    """Normalize official TBO `/Search` HotelResult list into structured dicts & RouteIQ Offer models.

    Returns `(normalized_records, routeiq_offers, coverage_metrics)`.
    """
    meta_map = hotel_metadata_by_code or {}
    normalized_records: list[dict[str, Any]] = []
    routeiq_offers: list[Offer] = []

    total_rooms = 0
    avail_present = 0
    cancel_present = 0
    payment_present = 0
    img_or_amen_present = 0

    for h_item in hotel_results:
        if not isinstance(h_item, dict):
            continue
        hcode = str(h_item.get("HotelCode") or "").strip()
        if not hcode:
            continue
        currency = str(h_item.get("Currency") or "").strip().upper() or None
        meta = meta_map.get(hcode, {})
        lat, lon = parse_coordinates(meta)
        images = [str(u) for u in (meta.get("Images") or []) if u]
        if not images and meta.get("Image"):
            images = [str(meta["Image"])]
        amenities = [str(f).strip() for f in (meta.get("HotelFacilities") or []) if str(f).strip()]
        star_rating = parse_star_rating(meta.get("HotelRating"))
        hotel_name = str(meta.get("HotelName") or h_item.get("HotelName") or f"TBO Property {hcode}").strip()
        address = strip_html(meta.get("Address"))
        city = str(meta.get("CityName") or "").strip() or None
        country = str(meta.get("CountryName") or meta.get("CountryCode") or "").strip() or None
        description = strip_html(meta.get("Description"))

        rooms = h_item.get("Rooms")
        if not isinstance(rooms, list):
            continue

        for r_idx, room in enumerate(rooms):
            if not isinstance(room, dict):
                continue
            total_rooms += 1

            raw_names = room.get("Name")
            room_cat = (
                str(raw_names[0]).strip()
                if isinstance(raw_names, list) and raw_names
                else str(raw_names or room.get("RoomName") or "").strip()
            )
            if not room_cat:
                continue

            total_fare_raw = room.get("TotalFare")
            total_tax_raw = room.get("TotalTax")
            try:
                total_payable = round(float(total_fare_raw), 2) if total_fare_raw is not None else None
            except (TypeError, ValueError):
                total_payable = None
            try:
                tax_amount = round(float(total_tax_raw), 2) if total_tax_raw is not None else None
            except (TypeError, ValueError):
                tax_amount = None

            if total_payable is None or total_payable <= 0:
                continue

            # Preserve exact provider fare: in TBO API v2.1 TotalFare is total payable (tax inclusive)
            base_price = (
                round(max(0.0, total_payable - tax_amount), 2)
                if tax_amount is not None and total_payable >= tax_amount
                else total_payable
            )

            refundable: bool | None = (
                bool(room["IsRefundable"]) if isinstance(room.get("IsRefundable"), bool) else None
            )
            cancel_hrs, cancel_deadline_raw = parse_cancellation_deadline_hrs(
                room.get("CancelPolicies"), check_in, refundable
            )
            meal_plan = normalize_tbo_meal_plan(room.get("MealType"), room.get("Inclusion"))
            payment_terms = (
                str(room["PaymentType"]).strip().lower()
                if room.get("PaymentType")
                else None  # Explicitly unknown if TBO omits PaymentType — never invented!
            )
            booking_code = str(room.get("BookingCode") or "").strip() or None
            bed_type = infer_bed_type(room_cat)
            availability = True  # Returned in live /Search available Rooms list

            avail_present += 1
            if refundable is not None or bool(room.get("CancelPolicies")):
                cancel_present += 1
            if payment_terms is not None:
                payment_present += 1
            if images or amenities:
                img_or_amen_present += 1

            rec = {
                "provider_name": "TBO_HOTEL_API",
                "inventory_source": inventory_source_label,
                "provider_hotel_code": hcode,
                "canonical_hotel_id": f"TBO_{hcode}",
                "hotel_name": hotel_name,
                "address": address,
                "city": city,
                "country": country,
                "latitude": lat,
                "longitude": lon,
                "star_rating": star_rating,
                "description": description,
                "room_category": room_cat,
                "bed_type": bed_type,
                "occupancy": {"adults": adults, "children_ages": list(children_ages or [])},
                "meal_plan": meal_plan,
                "meal_type_raw": room.get("MealType"),
                "inclusion_raw": room.get("Inclusion"),
                "base_price": base_price,
                "tax_amount": tax_amount,
                "total_payable": total_payable,
                "currency": currency,
                "refundability": refundable,
                "cancellation_deadline": cancel_deadline_raw,
                "cancel_deadline_hrs": cancel_hrs,
                "payment_terms": payment_terms,
                "availability": availability,
                "with_transfers": room.get("WithTransfers"),
                "supplier_reference": f"TBO_AGG:{hcode}",
                "booking_code_present": bool(booking_code),
                "offer_expiry": None,  # TBO Search does not emit explicit TTL timestamp
                "amenities": amenities,
                "images": images,
                "quote_includes_occupancy": True,  # Anti-double-charge flag
                "quote_includes_meal": True,  # Anti-double-charge flag
            }
            normalized_records.append(rec)

            # Build compatible RouteIQ Offer (only when currency & commercial fields exist; unknown kept explicit in policy_snapshot)
            if currency:
                routeiq_offers.append(
                    Offer(
                        offer_id=f"tbo_{hcode}_{r_idx}_{uuid.uuid4().hex[:6]}",
                        supplier_id="TBO_HOTEL_API",
                        hotel_id=f"TBO_{hcode}",
                        room_name=room_cat,
                        check_in=check_in,
                        check_out=check_out,
                        adults=adults,
                        children_ages=list(children_ages or []),
                        meal_plan=meal_plan or "unknown",
                        refundable=bool(refundable) if refundable is not None else False,
                        cancel_deadline_hrs=cancel_hrs if cancel_hrs is not None else 0,
                        bed_type=bed_type or "unknown",
                        view="unknown",
                        smoking=False,
                        accessible=False,
                        currency=currency,
                        tax_inclusive=True,
                        sell_price=total_payable,
                        net_cost=base_price,
                        fees=tax_amount or 0.0,
                        cancel_loss=0.0,
                        failure_cost=35.0,
                        p_book=0.30,
                        p_fail=0.05,
                        latency_ms=latency_ms,
                        policy_snapshot={
                            "provider_name": "TBO_HOTEL_API",
                            "inventory_source": inventory_source_label,
                            "payment_terms": payment_terms or "unknown",
                            "refundability_known": refundable is not None,
                            "quote_includes_occupancy": True,
                            "quote_includes_meal": True,
                            "read_only_validation": True,
                        },
                    )
                )

    denom = max(1, total_rooms)
    coverage = {
        "availability_field_coverage_pct": round(100.0 * avail_present / denom, 1) if total_rooms > 0 else None,
        "cancellation_policy_coverage_pct": round(100.0 * cancel_present / denom, 1) if total_rooms > 0 else None,
        "payment_term_coverage_pct": round(100.0 * payment_present / denom, 1) if total_rooms > 0 else None,
        "image_and_amenity_coverage_pct": round(100.0 * img_or_amen_present / denom, 1) if total_rooms > 0 else None,
    }
    return normalized_records, routeiq_offers, coverage
