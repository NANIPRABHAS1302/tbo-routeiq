"""Seeded 16-supplier hotel simulator with ground truth for skipped suppliers.

Wired to:
- `rate_limiter.py`: per-supplier RPM token-bucket checks
- `auth.py`: automatic primary -> secondary supplier API key failover on simulated 401/429
- `router.py`, `dedup.py`, `ranker.py`, `cache_failover.py`

Models log-normal tail latency, timeouts, HTTP 401/429 auth/quota events,
price drift, room traps, and checkout failures across 5 SYNTHETIC prototype scenarios:
1. normal_replay
2. peak_5x_timeouts
3. supplier_drift
4. room_traps
5. checkout_chaos_ambiguous

Plus ablations (no_cooldown, no_hard_compat, no_soft_penalty).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from routeiq.auth import ResilientSupplierKeyManager
from routeiq.cache_failover import FailoverCacheStore
from routeiq.dedup import deduplicate_offers
from routeiq.metrics import build_metrics_payload, export_metrics
from routeiq.models import BookingRequest, Offer, SearchRequest
from routeiq.ranker import rank_offers
from routeiq.rate_limiter import SupplierRateLimiter
from routeiq.router import SupplierRouter

DEFAULT_SCENARIOS: tuple[str, ...] = (
    "normal_replay",
    "peak_5x_timeouts",
    "supplier_drift",
    "room_traps",
    "checkout_chaos_ambiguous",
)

DEFAULT_STRATEGIES: tuple[str, ...] = (
    "all_suppliers",
    "random_k",
    "static_top_k",
    "lgbm_epsilon_greedy",
)

TIMEOUT_MS_THRESHOLD = 1800.0


@dataclass
class SupplierProfile:
    supplier_id: str
    base_reliability: float
    base_latency_ms: float
    base_margin: float
    base_cost_bias: float
    rpm_limit: int = 80


@dataclass
class GroundTruthOutcome:
    offer: Offer
    success: bool
    timed_out: bool
    http_status: int
    live_checkout_price: float


def build_supplier_profiles(num_suppliers: int = 16, seed: int = 42) -> list[SupplierProfile]:
    rng = np.random.default_rng(seed)
    profiles: list[SupplierProfile] = []
    for i in range(num_suppliers):
        tier = 0 if i < 5 else (1 if i < 11 else 2)
        if tier == 0:
            rel = float(rng.uniform(0.93, 0.98))
            lat = float(rng.uniform(95, 165))
            margin = float(rng.uniform(34, 52))
            rpm = int(rng.integers(75, 110))
        elif tier == 1:
            rel = float(rng.uniform(0.84, 0.92))
            lat = float(rng.uniform(160, 260))
            margin = float(rng.uniform(26, 44))
            rpm = int(rng.integers(55, 85))
        else:
            rel = float(rng.uniform(0.70, 0.83))
            lat = float(rng.uniform(250, 420))
            margin = float(rng.uniform(20, 38))
            rpm = int(rng.integers(40, 65))
        profiles.append(
            SupplierProfile(
                supplier_id=f"SUP_{i+1:02d}",
                base_reliability=rel,
                base_latency_ms=lat,
                base_margin=margin,
                base_cost_bias=float(rng.uniform(-4.0, 6.0)),
                rpm_limit=rpm,
            )
        )
    return profiles


def _generate_ground_truth_outcomes(
    rng: np.random.Generator,
    req: SearchRequest,
    profiles: list[SupplierProfile],
    step_idx: int,
    total_steps: int,
) -> dict[str, GroundTruthOutcome]:
    """Generate ground truth for ALL 16 suppliers (including skipped ones)."""
    outcomes: dict[str, GroundTruthOutcome] = {}
    anchor = req.anchor_price or 120.0
    drift_phase = step_idx >= (total_steps // 2)

    for idx, prof in enumerate(profiles):
        rel = prof.base_reliability
        sigma = 0.35
        lat_mult = 1.0
        auth_error_prob = 0.01

        if req.scenario == "peak_5x_timeouts":
            sigma = 0.72 if idx % 3 == 0 else 0.50
            lat_mult = 1.75 if idx % 3 == 0 else 1.25
            rel -= 0.14 if idx % 4 == 0 else 0.04
            auth_error_prob = 0.08 if idx % 4 == 0 else 0.03
        elif req.scenario == "supplier_drift" and drift_phase:
            if idx < 4:
                rel -= 0.25
                lat_mult = 1.85
                sigma = 0.65
                auth_error_prob = 0.06
            elif idx >= 12:
                rel = min(0.98, rel + 0.18)
                lat_mult = 0.72
        elif req.scenario == "checkout_chaos_ambiguous":
            rel -= 0.08 if idx % 3 == 1 else 0.0
            auth_error_prob = 0.05

        # Log-normal tail latency
        lat = float(prof.base_latency_ms * lat_mult * rng.lognormal(mean=0.0, sigma=sigma))
        timed_out = lat >= TIMEOUT_MS_THRESHOLD
        if timed_out:
            lat = TIMEOUT_MS_THRESHOLD

        rel = float(np.clip(rel, 0.25, 0.99))

        # Simulated HTTP status (including 401/429 for key failover testing)
        http_status = 200
        if timed_out:
            http_status = 504
        elif rng.random() < auth_error_prob:
            http_status = 429 if idx % 2 == 0 else 401

        ok = (not timed_out) and (http_status == 200) and bool(rng.random() < rel)

        net_cost = max(
            60.0,
            anchor - prof.base_margin + prof.base_cost_bias + float(rng.normal(0.0, 5.0)),
        )
        sell_price = net_cost + max(10.0, prof.base_margin + float(rng.normal(0.0, 4.0)))
        fees = round(float(rng.uniform(2.0, 6.0)), 2)
        cancel_loss = round(float(rng.uniform(1.0, 4.0)), 2)

        # Price drift at checkout
        drift_pct = 0.0
        if req.scenario in ("checkout_chaos_ambiguous", "supplier_drift") and rng.random() < 0.18:
            drift_pct = float(rng.uniform(-0.04, 0.09))
        live_checkout_price = round(sell_price * (1.0 + drift_pct), 2)

        # Room trap scenario introduces subtle attribute mismatches with similar room text
        if req.scenario == "room_traps" and idx % 2 == 1:
            meal_plan = "RO"
            refundable = False
            cancel_deadline_hrs = 0
            room_name = "Deluxe King Room City View"
            group = "deluxe_king_ro_nonref"
        else:
            meal_plan = "BB"
            refundable = True
            cancel_deadline_hrs = 24
            room_name = "Deluxe King Room with City View" if idx % 3 else "Deluxe King City View"
            group = "deluxe_king_bb_ref"

        offer = Offer(
            offer_id=f"{req.request_id}_{prof.supplier_id}",
            supplier_id=prof.supplier_id,
            hotel_id=req.hotel_id,
            check_in=req.check_in,
            check_out=req.check_out,
            adults=req.adults,
            children_ages=req.children_ages,
            room_name=room_name,
            canonical_room_group=group,
            meal_plan=meal_plan,
            refundable=refundable,
            cancel_deadline_hrs=cancel_deadline_hrs,
            bed_type="king",
            view="city",
            smoking=False,
            accessible=False,
            currency=req.currency,
            tax_inclusive=True,
            sell_price=round(sell_price, 2),
            net_cost=round(net_cost, 2),
            fees=fees,
            cancel_loss=cancel_loss,
            failure_cost=25.0,
            p_book=float(np.clip(rng.uniform(0.18, 0.35), 0.05, 0.8)),
            p_fail=round(1.0 - rel, 4),
            anchor_price=anchor,
            latency_ms=round(lat, 2),
        )
        outcomes[prof.supplier_id] = GroundTruthOutcome(
            offer=offer,
            success=ok,
            timed_out=timed_out,
            http_status=http_status,
            live_checkout_price=live_checkout_price,
        )

    return outcomes


def _run_one_cell(
    *,
    scenario: str,
    strategy: str,
    requests_per_scenario: int,
    profiles: list[SupplierProfile],
    seed: int,
    top_k: int = 5,
    epsilon: float = 0.12,
    use_cooldown: bool = True,
    enforce_hard_compat: bool = True,
    enable_soft_penalty: bool = True,
    label_override: str | None = None,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    supplier_ids = [p.supplier_id for p in profiles]
    priors = {p.supplier_id: p.base_reliability for p in profiles}

    # Simulated clock: peak_5x_timeouts arrives 5x faster per request
    sim_time = [0.0]
    step_dt = 0.25 if scenario == "peak_5x_timeouts" else 1.25

    rate_limiter = SupplierRateLimiter(
        supplier_ids=supplier_ids,
        per_supplier_rpm={p.supplier_id: p.rpm_limit for p in profiles},
        clock=lambda: sim_time[0],
    )
    key_manager = ResilientSupplierKeyManager()
    router = SupplierRouter(
        supplier_ids,
        top_k=top_k,
        epsilon=epsilon,
        seed=seed,
        priors=priors,
        rate_limiter=rate_limiter,
    )
    cache_store = FailoverCacheStore(ttl_seconds=120.0)

    total_calls = 0
    total_profit = 0.0
    oracle_best_profit = 0.0
    latencies: list[float] = []
    success_count = 0
    ambiguous_count = 0
    failover_recoveries = 0
    incompatible_merges = 0
    incompatible_attempts = 0
    false_merges = 0
    true_duplicates = 0
    rpm_throttled_calls = 0
    key_failovers = 0
    circuit_breaker_skips = 0

    for step in range(requests_per_scenario):
        sim_time[0] += step_dt
        req = SearchRequest(
            request_id=f"{scenario}_{strategy}_{step:04d}",
            hotel_id=f"HTL_{(step % 8) + 1:03d}",
            check_in="2027-01-15",
            check_out="2027-01-17",
            adults=2,
            children_ages=[6] if step % 5 == 0 else [],
            currency="INR",
            scenario=scenario,
            anchor_price=float(120.0 + (step % 5) * 10.0),
        )
        gt = _generate_ground_truth_outcomes(
            rng, req, profiles, step, requests_per_scenario
        )
        all_offers = [g.offer for g in gt.values()]

        # Ground-truth best offer across ALL 16 suppliers (including skipped ones)
        all_ranked = rank_offers(
            all_offers,
            anchor_price=req.anchor_price,
            enable_soft_penalty=enable_soft_penalty,
        )
        oracle_best_profit += all_ranked[0].score

        decision = router.select_suppliers(
            req,
            strategy=strategy,
            step_idx=step,
            top_k=top_k,
            use_cooldown=use_cooldown,
            respect_rpm=True,
            consume_rpm=False,  # consumed below per actual supplier call
        )
        circuit_breaker_skips += len(decision.circuit_open_suppliers)

        chosen_offers: list[Offer] = []
        call_latencies: list[float] = []

        for sid in decision.selected_suppliers:
            # Per-supplier RPM check
            if not rate_limiter.allow(sid):
                rpm_throttled_calls += 1
                router.record_outcome(
                    req,
                    sid,
                    success=False,
                    latency_ms=50.0,
                    profit=-gt[sid].offer.failure_cost,
                    step_idx=step,
                )
                continue

            total_calls += 1
            outcome = gt[sid]
            _ = key_manager.get_active_key(sid)
            effective_ok = outcome.success

            # Automatic primary -> secondary API key failover on simulated 401/429
            if outcome.http_status in (401, 429):
                failed_over = key_manager.report_http_status(sid, outcome.http_status)
                if failed_over:
                    key_failovers += 1
                    # Secondary key retry recovers unless supplier also timed out
                    effective_ok = not outcome.timed_out

            offer = outcome.offer
            chosen_offers.append(offer)
            call_latencies.append(offer.latency_ms)

            est_margin = offer.sell_price - offer.net_cost - offer.fees - offer.cancel_loss
            router.record_outcome(
                req,
                sid,
                success=effective_ok,
                latency_ms=offer.latency_ms,
                profit=est_margin if effective_ok else -offer.failure_cost,
                step_idx=step,
            )
            cache_store.put_offer(offer, now=sim_time[0])

        req_latency = max(call_latencies, default=0.0)
        latencies.append(req_latency)

        if not chosen_offers:
            continue

        dedup_res = deduplicate_offers(
            chosen_offers,
            enforce_hard_compatibility=enforce_hard_compat,
        )
        incompatible_merges += dedup_res.incompatible_merge_count
        incompatible_attempts += dedup_res.incompatible_merge_attempts
        false_merges += dedup_res.false_merge_count
        true_duplicates += dedup_res.true_duplicate_count

        ranked = rank_offers(
            chosen_offers,
            anchor_price=req.anchor_price,
            enable_soft_penalty=enable_soft_penalty,
        )
        best = ranked[0]
        total_profit += best.score
        best_gt = gt[best.supplier_id]
        backups = [gt[r.supplier_id].offer for r in ranked[1:3]]

        if scenario == "checkout_chaos_ambiguous" and step % 6 == 0:
            br = cache_store.book_with_safeguards(
                BookingRequest(
                    idempotency_key=f"idem_{req.request_id}",
                    correlation_id=f"corr_{req.request_id}",
                    offer=best_gt.offer,
                    expected_sell_price=best.sell_price,
                    simulate_ambiguous_timeout=True,
                )
            )
            if br.status == "AMBIGUOUS_CHECK":
                ambiguous_count += 1
        elif not best_gt.success:
            br = cache_store.book_with_safeguards(
                BookingRequest(
                    idempotency_key=f"idem_{req.request_id}",
                    correlation_id=f"corr_{req.request_id}",
                    offer=best_gt.offer,
                    expected_sell_price=best.sell_price,
                    simulate_supplier_error=True,
                    backup_offers=backups,
                    backup_live_prices={
                        b.offer_id: gt[b.supplier_id].live_checkout_price for b in backups
                    },
                    agent_price_consent=True,
                )
            )
            if br.confirmed and br.failover_used:
                failover_recoveries += 1
                success_count += 1
        else:
            success_count += 1

    avg_calls = total_calls / max(1, requests_per_scenario)
    call_savings_pct = (1.0 - (avg_calls / len(profiles))) * 100.0
    p95_latency = float(np.percentile(latencies, 95)) if latencies else 0.0
    regret = max(0.0, oracle_best_profit - total_profit) / max(1, requests_per_scenario)

    return {
        "scenario": scenario,
        "strategy": label_override or strategy,
        "requests": requests_per_scenario,
        "avg_supplier_calls": round(avg_calls, 2),
        "call_savings_pct": round(call_savings_pct, 2),
        "avg_expected_profit_score": round(total_profit / max(1, requests_per_scenario), 3),
        "avg_regret_vs_oracle": round(regret, 3),
        "success_rate_pct": round((success_count / max(1, requests_per_scenario)) * 100.0, 2),
        "p95_latency_ms": round(p95_latency, 2),
        "ambiguous_checks": ambiguous_count,
        "failover_recoveries": failover_recoveries,
        "rpm_throttled_calls": rpm_throttled_calls,
        "key_failovers": key_failovers,
        "circuit_breaker_skips": circuit_breaker_skips,
        "true_duplicate_count": true_duplicates,
        "incompatible_merge_attempts": incompatible_attempts,
        "incompatible_merge_count": incompatible_merges,
        "false_merge_count": false_merges,
    }


def run_simulation(
    *,
    seed: int = 42,
    num_suppliers: int = 16,
    requests_per_scenario: int = 120,
    scenarios: list[str] | None = None,
    strategies: list[str] | None = None,
    top_k: int = 5,
    epsilon: float = 0.12,
    output_json: str = "data/outputs/metrics.json",
    output_csv: str = "data/outputs/summary.csv",
) -> dict[str, Any]:
    profiles = build_supplier_profiles(num_suppliers=num_suppliers, seed=seed)
    scen_list = list(scenarios or DEFAULT_SCENARIOS)
    strat_list = list(strategies or DEFAULT_STRATEGIES)

    rows: list[dict[str, Any]] = []
    for s_idx, scenario in enumerate(scen_list):
        for st_idx, strategy in enumerate(strat_list):
            row = _run_one_cell(
                scenario=scenario,
                strategy=strategy,
                requests_per_scenario=requests_per_scenario,
                profiles=profiles,
                seed=seed + s_idx * 100 + st_idx * 17,
                top_k=top_k,
                epsilon=epsilon,
            )
            rows.append(row)

    ablations = [
        _run_one_cell(
            scenario="supplier_drift",
            strategy="lgbm_epsilon_greedy",
            requests_per_scenario=requests_per_scenario,
            profiles=profiles,
            seed=seed + 901,
            top_k=top_k,
            epsilon=epsilon,
            use_cooldown=False,
            label_override="ablation_no_cooldown",
        ),
        _run_one_cell(
            scenario="room_traps",
            strategy="lgbm_epsilon_greedy",
            requests_per_scenario=requests_per_scenario,
            profiles=profiles,
            seed=seed + 902,
            top_k=top_k,
            epsilon=epsilon,
            enforce_hard_compat=False,
            label_override="ablation_no_hard_compat",
        ),
        _run_one_cell(
            scenario="normal_replay",
            strategy="lgbm_epsilon_greedy",
            requests_per_scenario=requests_per_scenario,
            profiles=profiles,
            seed=seed + 903,
            top_k=top_k,
            epsilon=epsilon,
            enable_soft_penalty=False,
            label_override="ablation_no_soft_penalty",
        ),
    ]

    payload = build_metrics_payload(
        seed=seed,
        num_suppliers=num_suppliers,
        requests_per_scenario=requests_per_scenario,
        rows=rows,
        ablations=ablations,
    )
    export_metrics(payload, json_path=output_json, csv_path=output_csv)
    return payload


def main() -> None:
    cfg_path = Path("configs/default.yaml")
    if cfg_path.exists():
        with cfg_path.open("r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    else:
        cfg = {}

    meta = cfg.get("meta", {})
    sim = cfg.get("simulation", {})
    rtr = cfg.get("router", {})

    payload = run_simulation(
        seed=int(meta.get("seed", 42)),
        num_suppliers=int(meta.get("num_suppliers", 16)),
        requests_per_scenario=int(sim.get("requests_per_scenario", 120)),
        scenarios=sim.get("scenarios"),
        strategies=sim.get("strategies"),
        top_k=int(rtr.get("top_k", 5)),
        epsilon=float(rtr.get("epsilon", 0.12)),
        output_json=sim.get("output_json", "data/outputs/metrics.json"),
        output_csv=sim.get("output_csv", "data/outputs/summary.csv"),
    )
    print(f"[SYNTHETIC] Exported {len(payload['results'])} scenario rows and {len(payload['ablations'])} ablations.")
    print("Outputs: data/outputs/metrics.json, data/outputs/summary.csv")


if __name__ == "__main__":
    main()
