"""Authoritative server-side Dynamic Occupancy Pricing Engine (Milestone 3.5C).

All monetary calculations are executed strictly in integer minor units (e.g., INR paise)
using property-specific and supplier-specific pricing rules. Prevents double-charging
occupancy or meal fees that are already included in an upstream supplier quote.
"""

from __future__ import annotations

from datetime import date
import json
import sqlite3
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

# Configurable application occupancy bounds
MIN_ADULTS = 1
MAX_ADULTS = 30
MIN_CHILDREN = 0
MAX_CHILDREN = 15
MIN_ROOMS = 1
MAX_ROOMS = 10
MAX_CHILD_AGE = 17

DEFAULT_CHILD_BANDS: list[dict[str, Any]] = [
    {"min_age": 0, "max_age": 5, "charge_minor": 0, "label": "Complimentary (0–5 yrs)"},
    {"min_age": 6, "max_age": 11, "charge_minor": 65000, "label": "Child Rate (6–11 yrs)"},
    {"min_age": 12, "max_age": 17, "charge_minor": 100000, "label": "Teen Rate (12–17 yrs)"},
]

OPTIONAL_EXTRAS_CATALOG: dict[str, dict[str, Any]] = {
    "airport_transfer": {"label": "Airport Transfer (One-Way)", "price_minor": 120000, "per_night": False},
    "late_checkout": {"label": "Late Check-Out (2 PM)", "price_minor": 75000, "per_night": False},
    "early_checkin": {"label": "Early Check-In (10 AM)", "price_minor": 75000, "per_night": False},
}


class RoomOccupancySpec(BaseModel):
    adults: int = Field(ge=1, le=MAX_ADULTS)
    children_ages: list[int] = Field(default_factory=list)

    @field_validator("children_ages")
    @classmethod
    def _validate_ages(cls, ages: list[int]) -> list[int]:
        for a in ages:
            if not isinstance(a, int) or a < 0 or a > MAX_CHILD_AGE:
                raise ValueError(f"Child age must be an integer between 0 and {MAX_CHILD_AGE}.")
        return ages


def validate_stay_dates(
    check_in: str,
    check_out: str,
    *,
    reject_past: bool = False,
    today: date | None = None,
) -> tuple[date, date, int]:
    try:
        d1 = date.fromisoformat(check_in)
        d2 = date.fromisoformat(check_out)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Dates must be valid ISO YYYY-MM-DD strings.") from exc
    if reject_past:
        ref_today = today or date.today()
        if d1 < ref_today:
            raise HTTPException(status_code=422, detail="Check-in date cannot be in the past.")
    nights = (d2 - d1).days
    if nights <= 0:
        raise HTTPException(status_code=422, detail="Check-out date must be strictly after check-in date.")
    if nights > 60:
        raise HTTPException(status_code=422, detail="Maximum stay length is 60 nights.")
    return d1, d2, nights


def distribute_guests_across_rooms(
    adults: int,
    children_ages: list[int],
    rooms_count: int,
    room_guests: list[RoomOccupancySpec] | None = None,
) -> list[dict[str, Any]]:
    """Validate bounds and return explicit per-room guest distribution."""
    if not (MIN_ADULTS <= adults <= MAX_ADULTS):
        raise HTTPException(status_code=422, detail=f"Adults must be between {MIN_ADULTS} and {MAX_ADULTS}.")
    if not (MIN_CHILDREN <= len(children_ages) <= MAX_CHILDREN):
        raise HTTPException(status_code=422, detail=f"Children must be between {MIN_CHILDREN} and {MAX_CHILDREN}.")
    if not (MIN_ROOMS <= rooms_count <= MAX_ROOMS):
        raise HTTPException(status_code=422, detail=f"Rooms must be between {MIN_ROOMS} and {MAX_ROOMS}.")
    if adults < rooms_count:
        raise HTTPException(status_code=422, detail="At least 1 adult is required per room.")

    for age in children_ages:
        if not isinstance(age, int) or age < 0 or age > MAX_CHILD_AGE:
            raise HTTPException(status_code=422, detail=f"Child ages must be integers between 0 and {MAX_CHILD_AGE}.")

    if room_guests:
        if len(room_guests) != rooms_count:
            raise HTTPException(status_code=422, detail="room_guests length must equal rooms_count.")
        sum_a = sum(r.adults for r in room_guests)
        sum_c = sum(len(r.children_ages) for r in room_guests)
        if sum_a != adults or sum_c != len(children_ages):
            raise HTTPException(status_code=422, detail="room_guests totals must match overall adults and children.")
        return [{"adults": r.adults, "children_ages": list(r.children_ages)} for r in room_guests]

    # Balanced deterministic distribution across rooms
    dist: list[dict[str, Any]] = []
    base_a, rem_a = divmod(adults, rooms_count)
    for i in range(rooms_count):
        dist.append({"adults": base_a + (1 if i < rem_a else 0), "children_ages": []})
    for idx, age in enumerate(children_ages):
        dist[idx % rooms_count]["children_ages"].append(int(age))
    return dist


def get_property_pricing_rule(
    conn: sqlite3.Connection,
    hotel_code: str,
    category: str = "DEFAULT",
) -> dict[str, Any]:
    """Fetch owner-configured occupancy pricing rule for (hotel_code, category), falling back to hotel DEFAULT."""
    row = conn.execute(
        """
        SELECT * FROM room_pricing_rules
        WHERE hotel_code = ? AND UPPER(category) IN (UPPER(?), 'DEFAULT')
        ORDER BY CASE WHEN UPPER(category) = UPPER(?) THEN 0 ELSE 1 END
        LIMIT 1
        """,
        (hotel_code, category, category),
    ).fetchone()

    if row is not None:
        bands = json.loads(row["child_age_bands_json"] or "[]") or DEFAULT_CHILD_BANDS
        return {
            "hotel_code": hotel_code,
            "category": row["category"],
            "included_adults": int(row["included_adults"]),
            "max_adults": int(row["max_adults"]),
            "max_children": int(row["max_children"]),
            "max_occupancy": int(row["max_occupancy"]),
            "extra_adult_charge_minor": int(row["extra_adult_charge_minor"]),
            "complimentary_child_max_age": int(row["complimentary_child_max_age"]),
            "child_age_bands": bands,
            "extra_bed_available": bool(row["extra_bed_available"]),
            "extra_bed_rate_minor": int(row["extra_bed_rate_minor"]),
            "tax_rate_bps": int(row["tax_rate_bps"]),
            "mandatory_fee_minor": int(row["mandatory_fee_minor"]),
            "source": "owner_configured",
        }

    return {
        "hotel_code": hotel_code,
        "category": "DEFAULT",
        "included_adults": 2,
        "max_adults": 4,
        "max_children": 2,
        "max_occupancy": 5,
        "extra_adult_charge_minor": 120000,
        "complimentary_child_max_age": 5,
        "child_age_bands": DEFAULT_CHILD_BANDS,
        "extra_bed_available": True,
        "extra_bed_rate_minor": 90000,
        "tax_rate_bps": 1200,
        "mandatory_fee_minor": 25000,
        "source": "property_default",
    }


def _child_charge_for_age(age: int, complimentary_max_age: int, bands: list[dict[str, Any]]) -> int:
    if age <= complimentary_max_age:
        return 0
    for b in bands:
        if int(b.get("min_age", 0)) <= age <= int(b.get("max_age", 17)):
            return int(b.get("charge_minor", 0))
    return int(bands[-1].get("charge_minor", 0)) if bands else 0


def calculate_occupancy_pricing(
    conn: sqlite3.Connection,
    *,
    hotel_code: str,
    base_nightly_minor: int,
    check_in: str,
    check_out: str,
    adults: int,
    children_ages: list[int],
    rooms_count: int = 1,
    room_guests: list[RoomOccupancySpec] | None = None,
    category: str = "DEFAULT",
    meal_plan_code: str = "RO",
    extra_beds: int = 0,
    selected_extras: list[str] | None = None,
    supplier_quote_includes_occupancy: bool = False,
    supplier_quote_includes_meal: bool = False,
    validate_capacity: bool = True,
    reject_past: bool = False,
    rule_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute complete occupancy-adjusted payable breakdown strictly in minor units."""
    _, _, nights = validate_stay_dates(check_in, check_out, reject_past=reject_past)
    distribution = distribute_guests_across_rooms(adults, children_ages, rooms_count, room_guests)
    rule = rule_override or get_property_pricing_rule(conn, hotel_code, category=category)

    if validate_capacity:
        for idx, rg in enumerate(distribution):
            r_adults = int(rg["adults"])
            r_children = len(rg["children_ages"])
            if r_adults > int(rule["max_adults"]):
                raise HTTPException(
                    status_code=422,
                    detail=f"Room {idx + 1} has {r_adults} adults, exceeding maximum {rule['max_adults']} adults per room.",
                )
            if r_children > int(rule["max_children"]):
                raise HTTPException(
                    status_code=422,
                    detail=f"Room {idx + 1} has {r_children} children, exceeding maximum {rule['max_children']} children per room.",
                )
            if (r_adults + r_children) > int(rule["max_occupancy"]):
                raise HTTPException(
                    status_code=422,
                    detail=f"Room {idx + 1} total occupancy ({r_adults + r_children}) exceeds room capacity ({rule['max_occupancy']}).",
                )

    if extra_beds < 0 or extra_beds > rooms_count * 2:
        raise HTTPException(status_code=422, detail="Invalid extra_beds count.")
    if extra_beds > 0 and not rule["extra_bed_available"]:
        raise HTTPException(status_code=422, detail="Extra beds are not available for this room policy.")

    room_subtotal_minor = int(base_nightly_minor) * nights * rooms_count

    # Occupancy surcharges (strictly 0 if already included in upstream supplier quote!)
    extra_adult_count = 0
    extra_adult_minor = 0
    child_charges_minor = 0
    complimentary_children = 0

    if not supplier_quote_includes_occupancy:
        for rg in distribution:
            ea = max(0, int(rg["adults"]) - int(rule["included_adults"]))
            extra_adult_count += ea
            extra_adult_minor += ea * int(rule["extra_adult_charge_minor"]) * nights
            for age in rg["children_ages"]:
                c_nightly = _child_charge_for_age(
                    int(age),
                    int(rule["complimentary_child_max_age"]),
                    rule["child_age_bands"],
                )
                if c_nightly == 0:
                    complimentary_children += 1
                child_charges_minor += c_nightly * nights

    # Meal plan charges (strictly 0 if already included in upstream supplier quote!)
    meal_total_minor = 0
    currency = "INR"
    if not supplier_quote_includes_meal and meal_plan_code != "RO":
        mp = conn.execute(
            """
            SELECT breakfast_price_minor, lunch_price_minor, dinner_price_minor, currency
            FROM meal_plans
            WHERE hotel_code = ? AND plan_code = ? AND is_active = 1
            """,
            (hotel_code, meal_plan_code),
        ).fetchone()
        per_adult_night = 0
        if mp is not None:
            currency = str(mp["currency"] or "INR")
            if meal_plan_code == "BB":
                per_adult_night = int(mp["breakfast_price_minor"])
            elif meal_plan_code == "HB":
                per_adult_night = int(mp["breakfast_price_minor"]) + int(mp["dinner_price_minor"])
            elif meal_plan_code in ("FB", "AI"):
                per_adult_night = (
                    int(mp["breakfast_price_minor"])
                    + int(mp["lunch_price_minor"])
                    + int(mp["dinner_price_minor"])
                )
        else:
            fallback = {"BB": 45000, "HB": 120000, "FB": 185000, "AI": 240000}
            per_adult_night = fallback.get(meal_plan_code, 0)

        # Complimentary-age children eat free; older children charged 50% meal tariff
        paying_children = sum(
            1 for age in children_ages if int(age) > int(rule["complimentary_child_max_age"])
        )
        effective_meal_guests = adults + (paying_children * 0.5)
        meal_total_minor = int(round(per_adult_night * effective_meal_guests * nights))

    # Extra beds & optional extras
    extra_bed_minor = extra_beds * int(rule["extra_bed_rate_minor"]) * nights
    opt_extras_minor = 0
    extras_applied: list[dict[str, Any]] = []
    if extra_beds > 0:
        extras_applied.append(
            {"key": "extra_bed", "label": f"Extra Bed × {extra_beds}", "amount_minor": extra_bed_minor}
        )
    for key in (selected_extras or []):
        spec = OPTIONAL_EXTRAS_CATALOG.get(key)
        if spec:
            amt = int(spec["price_minor"]) * (nights if spec["per_night"] else 1)
            opt_extras_minor += amt
            extras_applied.append({"key": key, "label": spec["label"], "amount_minor": amt})

    extras_minor = extra_bed_minor + opt_extras_minor
    taxable_minor = room_subtotal_minor + extra_adult_minor + child_charges_minor + meal_total_minor + extras_minor
    tax_minor = int(round((taxable_minor * int(rule["tax_rate_bps"])) / 10000.0))
    fees_minor = int(rule["mandatory_fee_minor"]) * rooms_count
    total_minor = taxable_minor + tax_minor + fees_minor

    return {
        "nights": nights,
        "rooms_count": rooms_count,
        "adults": adults,
        "children": len(children_ages),
        "children_ages": list(children_ages),
        "room_distribution": distribution,
        "included_adults_per_room": int(rule["included_adults"]),
        "extra_adult_count": extra_adult_count,
        "complimentary_children": complimentary_children,
        "meal_plan_code": meal_plan_code,
        "supplier_quote_includes_occupancy": supplier_quote_includes_occupancy,
        "supplier_quote_includes_meal": supplier_quote_includes_meal,
        "room_subtotal_minor": room_subtotal_minor,
        "extra_adult_minor": extra_adult_minor,
        "child_charges_minor": child_charges_minor,
        "meal_total_minor": meal_total_minor,
        "extras_minor": extras_minor,
        "extras_applied": extras_applied,
        "tax_minor": tax_minor,
        "fees_minor": fees_minor,
        "total_minor": total_minor,
        "currency": currency,
        "policy_source": rule["source"],
    }
