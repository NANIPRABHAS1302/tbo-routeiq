"""Expected-profit ranking formula for TBO RouteIQ.

Formula:
    Score = P_book * ((1 - p_fail) * (sell_price - net_cost - fees - cancel_loss) - p_fail * failure_cost)

Optional soft penalty when sell_price exceeds anchor_price * max_premium_ratio.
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
    """Return (final_score, base_score, premium_penalty)."""
    expected_margin = sell_price - net_cost - fees - cancel_loss
    base_score = p_book * ((1.0 - p_fail) * expected_margin - p_fail * failure_cost)

    premium_penalty = 0.0
    if (
        anchor_price is not None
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
) -> list[RankedOffer]:
    """Score and sort offers descending by expected-profit score."""
    ranked: list[RankedOffer] = []
    for offer in offers:
        eff_anchor = anchor_price if anchor_price is not None else offer.anchor_price
        eff_ratio = max_premium_ratio if enable_soft_penalty else None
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
                base_score=round(base_score, 6),
                premium_penalty=round(penalty, 6),
                score=round(final_score, 6),
                anchor_price=eff_anchor,
                max_premium_ratio=eff_ratio,
            )
        )

    ranked.sort(key=lambda r: (r.score, -r.sell_price, r.offer_id), reverse=True)
    for idx, item in enumerate(ranked, start=1):
        item.rank = idx
    return ranked
