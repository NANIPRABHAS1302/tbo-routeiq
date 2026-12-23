"""Conditional Expected Net Contribution ranker for TBO RouteIQ.

Formula:
    Score = P_book * ((1 - p_fail) * (sell_price - net_cost - fees - cancel_loss) - p_fail * failure_cost)

Key properties:
- Failure cost is strictly conditional on booking (multiplied by P_book), so unbooked
  offers (P_book == 0) receive 0.0 rather than a negative penalty.
- Optional soft penalty when sell_price exceeds anchor_price * max_premium_ratio.
- Configurable margin-floor and customer price-cap guardrails.
"""

from __future__ import annotations

from typing import Iterable

from routeiq.models import Offer, RankedOffer


def compute_offer_score(
    *,
    p_book: float,
    p_fail: float,
    sell_price: float,
    net_cost: float,
    fees: float = 0.0,
    cancel_loss: float = 0.0,
    failure_cost: float = 25.0,
    anchor_price: float | None = None,
    max_premium_ratio: float | None = None,
    premium_penalty_per_ratio: float = 25.0,
) -> tuple[float, float, float]:
    """Return (final_score, base_score, premium_penalty).

    Unbooked offers (p_book <= 0) never incur a negative failure or premium penalty.
    """
    clamped_p_book = max(0.0, min(1.0, float(p_book)))
    clamped_p_fail = max(0.0, min(1.0, float(p_fail)))

    expected_margin = sell_price - net_cost - fees - cancel_loss
    base_score = clamped_p_book * (
        (1.0 - clamped_p_fail) * expected_margin - clamped_p_fail * failure_cost
    )

    premium_penalty = 0.0
    if (
        clamped_p_book > 0.0
        and anchor_price is not None
        and anchor_price > 0.0
        and max_premium_ratio is not None
        and max_premium_ratio > 0.0
    ):
        threshold = anchor_price * max_premium_ratio
        if sell_price > threshold:
            excess_ratio = (sell_price - threshold) / anchor_price
            premium_penalty = excess_ratio * premium_penalty_per_ratio

    final_score = base_score - premium_penalty
    return final_score, base_score, premium_penalty


def rank_offers(
    offers: Iterable[Offer],
    *,
    anchor_price: float | None = None,
    max_premium_ratio: float | None = 1.08,
    premium_penalty_per_ratio: float = 25.0,
    enable_soft_penalty: bool = True,
    min_margin_amount: float | None = None,
    min_margin_pct: float | None = None,
    customer_price_cap: float | None = None,
    max_price_cap_ratio: float | None = None,
    exclude_guardrail_violations: bool = False,
) -> list[RankedOffer]:
    """Score, apply guardrails, and sort offers descending by expected net contribution."""
    ranked: list[RankedOffer] = []
    for offer in offers:
        eff_anchor = anchor_price if anchor_price is not None else offer.anchor_price
        eff_ratio = max_premium_ratio if enable_soft_penalty else None
        net_margin = offer.sell_price - offer.net_cost - offer.fees - offer.cancel_loss

        final_score, base_score, penalty = compute_offer_score(
            p_book=offer.p_book,
            p_fail=offer.p_fail,
            sell_price=offer.sell_price,
            net_cost=offer.net_cost,
            fees=offer.fees,
            cancel_loss=offer.cancel_loss,
            failure_cost=offer.failure_cost,
            anchor_price=eff_anchor,
            max_premium_ratio=eff_ratio,
            premium_penalty_per_ratio=premium_penalty_per_ratio,
        )

        guardrail_flags: list[str] = []
        margin_floor_passed = True
        if min_margin_amount is not None and net_margin < min_margin_amount:
            margin_floor_passed = False
            guardrail_flags.append("MARGIN_FLOOR_AMOUNT_BREACH")
        if min_margin_pct is not None:
            margin_pct = (net_margin / offer.sell_price) if offer.sell_price > 0 else -1.0
            if margin_pct < min_margin_pct:
                margin_floor_passed = False
                guardrail_flags.append("MARGIN_FLOOR_PCT_BREACH")

        price_cap_passed = True
        if customer_price_cap is not None and offer.sell_price > customer_price_cap:
            price_cap_passed = False
            guardrail_flags.append("CUSTOMER_PRICE_CAP_BREACH")
        if (
            max_price_cap_ratio is not None
            and eff_anchor is not None
            and eff_anchor > 0.0
            and offer.sell_price > eff_anchor * max_price_cap_ratio
        ):
            price_cap_passed = False
            guardrail_flags.append("ANCHOR_PRICE_CAP_BREACH")

        if exclude_guardrail_violations and not (margin_floor_passed and price_cap_passed):
            continue

        ranked.append(
            RankedOffer(
                offer_id=offer.offer_id,
                supplier_id=offer.supplier_id,
                room_name=offer.room_name,
                sell_price=offer.sell_price,
                net_cost=offer.net_cost,
                fees=offer.fees,
                cancel_loss=offer.cancel_loss,
                failure_cost=offer.failure_cost,
                p_book=offer.p_book,
                p_fail=offer.p_fail,
                net_margin=round(net_margin, 6),
                base_score=round(base_score, 6),
                premium_penalty=round(penalty, 6),
                score=round(final_score, 6),
                anchor_price=eff_anchor,
                max_premium_ratio=eff_ratio,
                margin_floor_passed=margin_floor_passed,
                price_cap_passed=price_cap_passed,
                guardrail_flags=guardrail_flags,
            )
        )

    ranked.sort(
        key=lambda r: (
            1 if (r.margin_floor_passed and r.price_cap_passed) else 0,
            r.score,
            -r.sell_price,
            r.offer_id,
        ),
        reverse=True,
    )
    for idx, item in enumerate(ranked, start=1):
        item.rank = idx
    return ranked
