"""Pydantic v2 schemas for TBO RouteIQ."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    request_id: str
    hotel_id: str
    check_in: str
    check_out: str
    adults: int = Field(default=2, ge=1)
    children_ages: list[int] = Field(default_factory=list)
    currency: str = "INR"
    traffic_tier: str = "standard"
    scenario: str = "normal_replay"
    anchor_price: float | None = None


class Offer(BaseModel):
    offer_id: str
    supplier_id: str
    hotel_id: str
    check_in: str
    check_out: str
    adults: int
    children_ages: list[int] = Field(default_factory=list)
    room_name: str
    canonical_room_group: str | None = None
    meal_plan: str | None
    refundable: bool | None
    cancel_deadline_hrs: int | None = 0
    bed_type: str | None
    view: str | None
    smoking: bool | None = False
    accessible: bool | None = False
    currency: str | None = "INR"
    tax_inclusive: bool | None = True

    sell_price: float
    net_cost: float
    fees: float = 0.0
    cancel_loss: float = 0.0
    failure_cost: float = 25.0
    p_book: float = Field(default=0.2, ge=0.0, le=1.0)
    p_fail: float = Field(default=0.05, ge=0.0, le=1.0)
    anchor_price: float | None = None
    latency_ms: float = 120.0
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)


class RankedOffer(BaseModel):
    offer_id: str
    supplier_id: str
    room_name: str
    sell_price: float
    net_cost: float
    fees: float
    cancel_loss: float
    failure_cost: float
    p_book: float
    p_fail: float
    net_margin: float = 0.0
    base_score: float
    premium_penalty: float
    score: float
    anchor_price: float | None = None
    max_premium_ratio: float | None = None
    margin_floor_passed: bool = True
    price_cap_passed: bool = True
    guardrail_flags: list[str] = Field(default_factory=list)
    rank: int = 0


class RoutingDecision(BaseModel):
    request_id: str
    strategy: str
    selected_suppliers: list[str]
    skipped_suppliers: list[str]
    throttled_suppliers: list[str] = Field(default_factory=list)
    circuit_open_suppliers: list[str] = Field(default_factory=list)
    contract_floor_suppliers: list[str] = Field(default_factory=list)
    reason_codes: dict[str, list[str]] = Field(default_factory=dict)
    epsilon_used: float = 0.0


class BookingRequest(BaseModel):
    idempotency_key: str
    offer: Offer
    expected_sell_price: float
    correlation_id: str | None = None
    simulate_live_price: float | None = None
    simulate_ambiguous_timeout: bool = False
    simulate_supplier_error: bool = False
    simulate_backup_error: bool = False
    simulate_backup_ambiguous_timeout: bool = False
    backup_error_offer_ids: list[str] = Field(default_factory=list)
    backup_ambiguous_offer_ids: list[str] = Field(default_factory=list)
    from_cache: bool = False
    backup_offers: list[Offer] = Field(default_factory=list)
    backup_live_prices: dict[str, float] = Field(default_factory=dict)
    agent_price_consent: bool = False
    max_failover_hops: int = Field(default=1, ge=0, le=1)


BookingStatus = Literal[
    "CONFIRMED",
    "REVALIDATION_REQUIRED",
    "PRICE_CHANGED_CONFIRM_REQUIRED",
    "AMBIGUOUS_CHECK",
    "FAILED",
    "DUPLICATE_REPLAY",
]


class BookingResponse(BaseModel):
    status: BookingStatus
    idempotency_key: str
    correlation_id: str = ""
    supplier_id: str = ""
    offer_fingerprint: str
    confirmed: bool
    revalidated: bool
    from_cache: bool
    failover_used: bool = False
    failover_hops: int = 0
    price_delta: float = 0.0
    previous_price: float | None = None
    live_price: float | None = None
    booking_reference: str | None = None
    message: str
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    events: list[dict[str, Any]] = Field(default_factory=list)
