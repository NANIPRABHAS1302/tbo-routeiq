"""Single-source-of-truth 30-seed benchmark & 4-pillar telemetry engine for TBO RouteIQ.

ALL OUTPUTS ARE EXPLICITLY LABELED `SYNTHETIC_PROTOTYPE_BENCHMARK` (NEVER TBO PRODUCTION METRICS).

Exports:
- data/outputs/metrics.json
- data/outputs/summary.csv
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

from routeiq import BENCHMARK_LABEL
from routeiq.auth import ResilientSupplierKeyManager
from routeiq.cache_failover import FailoverCacheStore
from routeiq.dedup import are_compatible, deduplicate_offers
from routeiq.models import BookingRequest, Offer, SearchRequest
from routeiq.ranker import rank_offers
from routeiq.rate_limiter import SupplierRateLimiter
from routeiq.router import SupplierRouter

SYNTHETIC_LABEL = "SYNTHETIC_PROTOTYPE_BENCHMARK"

BASELINES: tuple[str, ...] = (
    "all_suppliers",
    "random_k",
    "static_top_k",
    "price_only_ranker",
    "routeiq_full",
)

ABLATIONS: tuple[str, ...] = (
    "no_bandit",
    "no_embeddings",
    "no_failover",
    "no_ev_ranker",
)

# Exact two-sided Student-t 95% critical values by degrees of freedom (df = n - 1)
_T_CRIT_95: dict[int, float] = {
    1: 12.7062,
    2: 4.3027,
    3: 3.1824,
    4: 2.7764,
    5: 2.5706,
    6: 2.4469,
    7: 2.3646,
    8: 2.3060,
    9: 2.2622,
    10: 2.2281,
    11: 2.2010,
    12: 2.1788,
    13: 2.1604,
    14: 2.1448,
    15: 2.1314,
    16: 2.1199,
    17: 2.1098,
    18: 2.1009,
    19: 2.0930,
    20: 2.0860,
    21: 2.0796,
    22: 2.0739,
    23: 2.0687,
    24: 2.0639,
    25: 2.0595,
    26: 2.0555,
    27: 2.0518,
    28: 2.0484,
    29: 2.0452,
    30: 2.0423,
}


def compute_ci95(values: Sequence[float]) -> dict[str, float]:
    """Compute sample mean, std, and two-sided 95% confidence interval."""
    arr = np.asarray(list(values), dtype=np.float64)
    n = int(arr.size)
    if n == 0:
        return {
            "mean": 0.0,
            "std": 0.0,
            "ci95_half_width": 0.0,
            "ci95_low": 0.0,
            "ci95_high": 0.0,
            "n": 0,
        }
    mean = float(np.mean(arr))
    if n == 1:
        return {
            "mean": round(mean, 4),
            "std": 0.0,
            "ci95_half_width": 0.0,
            "ci95_low": round(mean, 4),
            "ci95_high": round(mean, 4),
            "n": 1,
        }
    std = float(np.std(arr, ddof=1))
    t_crit = _T_CRIT_95.get(n - 1, 1.96)
    half_width = float(t_crit * (std / math.sqrt(n)))
    return {
        "mean": round(mean, 4),
        "std": round(std, 4),
        "ci95_half_width": round(half_width, 4),
        "ci95_low": round(mean - half_width, 4),
        "ci95_high": round(mean + half_width, 4),
        "n": n,
    }


def build_metrics_payload(
    *,
    seed: int,
    num_suppliers: int,
    requests_per_scenario: int,
    rows: list[dict[str, Any]],
    ablations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Legacy-compatible payload builder used by simulator.py."""
    return {
        "data_label": SYNTHETIC_LABEL,
        "benchmark_label": f"{SYNTHETIC_LABEL} — {BENCHMARK_LABEL}",
        "synthetic": True,
        "seed": seed,
        "num_suppliers": num_suppliers,
        "requests_per_scenario": requests_per_scenario,
        "results": rows,
        "ablations": ablations,
    }


def export_metrics(
    payload: dict[str, Any],
    *,
    json_path: str | Path = "data/outputs/metrics.json",
    csv_path: str | Path = "data/outputs/summary.csv",
) -> tuple[Path, Path]:
    jpath = Path(json_path)
    cpath = Path(csv_path)
    jpath.parent.mkdir(parents=True, exist_ok=True)
    cpath.parent.mkdir(parents=True, exist_ok=True)

    with jpath.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    df = pd.DataFrame(payload.get("results", []))
    df.to_csv(cpath, index=False)
    return jpath, cpath


def load_metrics(json_path: str | Path = "data/outputs/metrics.json") -> dict[str, Any]:
    path = Path(json_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Metrics file not found: {path}. Run `python -m routeiq.metrics` first."
        )
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _exact_string_dedup(offers: list[Offer]) -> tuple[int, int, int, int]:
    """Ablation dedup without semantic/TF-IDF matching: exact room_name + hard compat only.

    Returns (tp, fp, fn, false_merges).
    """
    clusters: list[list[Offer]] = []
    for o in offers:
        placed = False
        for c in clusters:
            rep = c[0]
            ok, _ = are_compatible(o, rep)
            if ok and o.room_name.strip().lower() == rep.room_name.strip().lower():
                c.append(o)
                placed = True
                break
        if not placed:
            clusters.append([o])

    # Evaluate pairwise against canonical_room_group
    offer_to_cluster: dict[str, int] = {}
    for cid, c in enumerate(clusters):
        for o in c:
            offer_to_cluster[o.offer_id] = cid

    tp = fp = fn = false_merges = 0
    for i in range(len(offers)):
        for j in range(i + 1, len(offers)):
            a, b = offers[i], offers[j]
            same_pred = offer_to_cluster[a.offer_id] == offer_to_cluster[b.offer_id]
            compat, _ = are_compatible(a, b)
            same_true = compat and (
                a.canonical_room_group is not None
                and a.canonical_room_group == b.canonical_room_group
            )
            if same_pred and same_true:
                tp += 1
            elif same_pred and not same_true:
                fp += 1
                false_merges += 1
            elif (not same_pred) and same_true:
                fn += 1
    return tp, fp, fn, false_merges


def _eval_dedup_pairs(offers: list[Offer], *, use_embeddings: bool) -> tuple[int, int, int, int]:
    """Return (tp, fp, fn, false_merges) on labelled offer pairs."""
    if not use_embeddings:
        return _exact_string_dedup(offers)

    res = deduplicate_offers(offers, enforce_hard_compatibility=True)
    offer_to_cluster: dict[str, int] = {}
    for cid, c in enumerate(res.clusters):
        for o in c:
            offer_to_cluster[o.offer_id] = cid

    tp = fp = fn = 0
    for i in range(len(offers)):
        for j in range(i + 1, len(offers)):
            a, b = offers[i], offers[j]
            same_pred = offer_to_cluster[a.offer_id] == offer_to_cluster[b.offer_id]
            compat, _ = are_compatible(a, b)
            same_true = compat and (
                a.canonical_room_group is not None
                and a.canonical_room_group == b.canonical_room_group
            )
            if same_pred and same_true:
                tp += 1
            elif same_pred and not same_true:
                fp += 1
            elif (not same_pred) and same_true:
                fn += 1
    return tp, fp, fn, fp


def _variant_config(variant: str) -> dict[str, Any]:
    """Map baseline or ablation variant name to exact engine configuration."""
    if variant == "all_suppliers":
        return dict(
            router_strategy="all_suppliers",
            top_k=16,
            use_ev_ranker=True,
            use_embeddings=True,
            use_failover=True,
            use_cooldown=True,
        )
    if variant == "random_k":
        return dict(
            router_strategy="random_k",
            top_k=5,
            use_ev_ranker=True,
            use_embeddings=True,
            use_failover=True,
            use_cooldown=True,
        )
    if variant == "static_top_k":
        return dict(
            router_strategy="static_top_k",
            top_k=5,
            use_ev_ranker=True,
            use_embeddings=True,
            use_failover=True,
            use_cooldown=True,
        )
    if variant == "price_only_ranker":
        return dict(
            router_strategy="static_top_k",
            top_k=5,
            use_ev_ranker=False,
            use_embeddings=True,
            use_failover=True,
            use_cooldown=True,
        )
    if variant == "routeiq_full":
        return dict(
            router_strategy="lgbm_epsilon_greedy",
            top_k=5,
            use_ev_ranker=True,
            use_embeddings=True,
            use_failover=True,
            use_cooldown=True,
        )
    if variant == "no_bandit":
        return dict(
            router_strategy="static_top_k",
            top_k=5,
            use_ev_ranker=True,
            use_embeddings=True,
            use_failover=True,
            use_cooldown=True,
        )
    if variant == "no_embeddings":
        return dict(
            router_strategy="lgbm_epsilon_greedy",
            top_k=5,
            use_ev_ranker=True,
            use_embeddings=False,
            use_failover=True,
            use_cooldown=True,
        )
    if variant == "no_failover":
        return dict(
            router_strategy="lgbm_epsilon_greedy",
            top_k=5,
            use_ev_ranker=True,
            use_embeddings=True,
            use_failover=False,
            use_cooldown=True,
        )
    if variant == "no_ev_ranker":
        return dict(
            router_strategy="lgbm_epsilon_greedy",
            top_k=5,
            use_ev_ranker=False,
            use_embeddings=True,
            use_failover=True,
            use_cooldown=True,
        )
    raise ValueError(f"Unknown benchmark variant: {variant}")


def _run_seed_for_variant(
    *,
    variant: str,
    seed: int,
    requests_per_seed: int,
    num_suppliers: int = 16,
    collect_supplier_matrix: bool = False,
) -> tuple[dict[str, float], dict[str, dict[str, Any]]]:
    """Run one complete seeded evaluation across mixed scenarios for a single variant."""
    from routeiq.simulator import (
        DEFAULT_SCENARIOS,
        _generate_ground_truth_outcomes,
        build_supplier_profiles,
    )

    cfg = _variant_config(variant)
    profiles = build_supplier_profiles(num_suppliers=num_suppliers, seed=seed)
    supplier_ids = [p.supplier_id for p in profiles]
    priors = {p.supplier_id: p.base_reliability for p in profiles}
    contract_floors = {"SUP_06": 0.12, "SUP_11": 0.08}

    rng = np.random.default_rng(seed + 1009)
    sim_time = [0.0]

    rate_limiter = SupplierRateLimiter(
        supplier_ids=supplier_ids,
        per_supplier_rpm={p.supplier_id: p.rpm_limit for p in profiles},
        clock=lambda: sim_time[0],
    )
    key_manager = ResilientSupplierKeyManager()
    router = SupplierRouter(
        supplier_ids=supplier_ids,
        top_k=cfg["top_k"],
        epsilon=0.12,
        seed=seed,
        priors=priors,
        rate_limiter=rate_limiter,
        min_exposure_floors=contract_floors if cfg["router_strategy"] == "lgbm_epsilon_greedy" else None,
    )
    cache_store = FailoverCacheStore(ttl_seconds=120.0)

    e2e_latencies: list[float] = []
    total_calls = 0
    total_timeouts = 0
    rpm_throttles = 0
    key_failovers = 0
    cache_lookups = 0
    cache_hits = 0

    tp_tot = fp_tot = fn_tot = false_merges_tot = 0
    best_offer_hits = 0

    drift_first_half_scores: list[float] = []
    drift_second_half_scores: list[float] = []

    primary_checkout_failures = 0
    failover_recoveries = 0
    confirmed_bookings = 0
    total_expected_net_contrib = 0.0
    kept_margin_sum = 0.0
    kept_sell_sum = 0.0

    # Per-supplier accumulators (used for supplier_matrix on routeiq_full)
    sup_calls: dict[str, int] = defaultdict(int)
    sup_timeouts: dict[str, int] = defaultdict(int)
    sup_wins: dict[str, int] = defaultdict(int)
    sup_bookings: dict[str, int] = defaultdict(int)
    sup_latencies: dict[str, list[float]] = defaultdict(list)
    sup_margins: dict[str, list[float]] = defaultdict(list)
    sup_selections: dict[str, int] = defaultdict(int)

    for step in range(requests_per_seed):
        scenario = DEFAULT_SCENARIOS[step % len(DEFAULT_SCENARIOS)]
        step_dt = 0.30 if scenario == "peak_5x_timeouts" else 1.15
        sim_time[0] += step_dt

        req = SearchRequest(
            request_id=f"s{seed}_{variant}_{step:04d}",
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
            rng, req, profiles, step, requests_per_seed
        )
        all_offers = [g.offer for g in gt.values()]
        oracle_ranked = rank_offers(all_offers, anchor_price=req.anchor_price)
        oracle_best_score = oracle_ranked[0].score
        oracle_best_sup = oracle_ranked[0].supplier_id

        decision = router.select_suppliers(
            req,
            strategy=cfg["router_strategy"],
            step_idx=step,
            top_k=cfg["top_k"],
            use_cooldown=cfg["use_cooldown"],
            respect_rpm=True,
            consume_rpm=False,
        )

        chosen_offers: list[Offer] = []
        step_latencies: list[float] = []

        for sid in decision.selected_suppliers:
            sup_selections[sid] += 1
            if not rate_limiter.allow(sid):
                rpm_throttles += 1
                router.record_outcome(
                    req,
                    sid,
                    success=False,
                    latency_ms=45.0,
                    profit=-gt[sid].offer.failure_cost,
                    step_idx=step,
                )
                continue

            total_calls += 1
            sup_calls[sid] += 1
            outcome = gt[sid]
            _ = key_manager.get_active_key(sid)

            if outcome.timed_out:
                total_timeouts += 1
                sup_timeouts[sid] += 1

            effective_ok = outcome.success
            if outcome.http_status in (401, 429):
                if key_manager.report_http_status(sid, outcome.http_status):
                    key_failovers += 1
                    effective_ok = not outcome.timed_out

            offer = outcome.offer
            chosen_offers.append(offer)
            step_latencies.append(offer.latency_ms)
            sup_latencies[sid].append(offer.latency_ms)

            est_margin = offer.sell_price - offer.net_cost - offer.fees - offer.cancel_loss
            router.record_outcome(
                req,
                sid,
                success=effective_ok,
                latency_ms=offer.latency_ms,
                profit=est_margin if effective_ok else -offer.failure_cost,
                step_idx=step,
            )

            # Check cache before storing to measure realistic cache reuse on repeat hotel searches
            cache_lookups += 1
            cached_backups = cache_store.find_compatible_backups(offer, now=sim_time[0])
            if cached_backups:
                cache_hits += 1
            cache_store.put_offer(offer, now=sim_time[0])

        # End-to-end latency = slowest selected supplier + small dedup/ranking overhead
        overhead_ms = 14.0 if cfg["use_embeddings"] else 4.0
        e2e_latencies.append(max(step_latencies, default=0.0) + overhead_ms)

        if not chosen_offers:
            continue

        tp, fp, fn, fm = _eval_dedup_pairs(
            chosen_offers, use_embeddings=cfg["use_embeddings"]
        )
        tp_tot += tp
        fp_tot += fp
        fn_tot += fn
        false_merges_tot += fm

        ev_ranked = rank_offers(chosen_offers, anchor_price=req.anchor_price)
        if cfg["use_ev_ranker"]:
            ranked = ev_ranked
        else:
            # Price-only baseline / no_ev_ranker ablation: lowest sell_price first
            ev_by_id = {r.offer_id: r for r in ev_ranked}
            ranked = sorted(
                (ev_by_id[o.offer_id] for o in chosen_offers),
                key=lambda r: (r.sell_price, r.offer_id),
            )

        best = ranked[0]
        sup_wins[best.supplier_id] += 1
        total_expected_net_contrib += best.score

        if best.supplier_id == oracle_best_sup or best.score >= 0.92 * oracle_best_score:
            best_offer_hits += 1

        if scenario == "supplier_drift":
            if step < requests_per_seed // 2:
                drift_first_half_scores.append(best.score)
            else:
                drift_second_half_scores.append(best.score)

        best_gt = gt[best.supplier_id]
        backups = [gt[r.supplier_id].offer for r in ranked[1:3]]

        # Booking attempt (conditional on P_book draw)
        wants_to_book = bool(rng.random() < best.p_book)
        if wants_to_book:
            if scenario == "checkout_chaos_ambiguous" and step % 5 == 0:
                _ = cache_store.book_with_safeguards(
                    BookingRequest(
                        idempotency_key=f"idem_{req.request_id}",
                        correlation_id=f"corr_{req.request_id}",
                        offer=best_gt.offer,
                        expected_sell_price=best.sell_price,
                        simulate_ambiguous_timeout=True,
                    )
                )
            elif not best_gt.success:
                primary_checkout_failures += 1
                if cfg["use_failover"]:
                    br = cache_store.book_with_safeguards(
                        BookingRequest(
                            idempotency_key=f"idem_{req.request_id}",
                            correlation_id=f"corr_{req.request_id}",
                            offer=best_gt.offer,
                            expected_sell_price=best.sell_price,
                            simulate_supplier_error=True,
                            backup_offers=backups,
                            backup_live_prices={
                                b.offer_id: gt[b.supplier_id].live_checkout_price
                                for b in backups
                            },
                            agent_price_consent=True,
                            max_failover_hops=1,
                        )
                    )
                    if br.confirmed and br.failover_used:
                        failover_recoveries += 1
                        confirmed_bookings += 1
                        fo_sup = br.supplier_id
                        sup_bookings[fo_sup] += 1
                        fo_offer = gt[fo_sup].offer
                        m = fo_offer.sell_price - fo_offer.net_cost - fo_offer.fees - fo_offer.cancel_loss
                        kept_margin_sum += m
                        kept_sell_sum += fo_offer.sell_price
                        sup_margins[fo_sup].append(m)
            else:
                confirmed_bookings += 1
                sup_bookings[best.supplier_id] += 1
                m = best.sell_price - best.net_cost - best.fees - best.cancel_loss
                kept_margin_sum += m
                kept_sell_sum += best.sell_price
                sup_margins[best.supplier_id].append(m)

    # Compute 4-pillar metrics for this seed
    p50 = float(np.percentile(e2e_latencies, 50)) if e2e_latencies else 0.0
    p95 = float(np.percentile(e2e_latencies, 95)) if e2e_latencies else 0.0
    p99 = float(np.percentile(e2e_latencies, 99)) if e2e_latencies else 0.0

    rl_snap = rate_limiter.snapshot()
    rpm_utils = [
        (s["live_rpm"] / max(1, s["rpm_limit"])) * 100.0 for s in rl_snap
    ]
    rpm_util_pct = float(np.mean(rpm_utils)) if rpm_utils else 0.0

    dup_precision = (tp_tot / (tp_tot + fp_tot)) if (tp_tot + fp_tot) > 0 else 1.0
    dup_recall = (tp_tot / (tp_tot + fn_tot)) if (tp_tot + fn_tot) > 0 else 1.0
    best_coverage = best_offer_hits / max(1, requests_per_seed)

    first_avg = float(np.mean(drift_first_half_scores)) if drift_first_half_scores else 0.0
    second_avg = float(np.mean(drift_second_half_scores)) if drift_second_half_scores else 0.0
    bandit_adaptation = (
        ((second_avg - first_avg) / max(1e-6, abs(first_avg))) * 100.0
        if drift_first_half_scores and drift_second_half_scores
        else 0.0
    )

    timeout_rate_pct = (total_timeouts / max(1, total_calls)) * 100.0
    circuit_trips = sum(st.circuit_open_count for st in router.stats.values())
    failover_recovery_rate_pct = (
        (failover_recoveries / primary_checkout_failures) * 100.0
        if primary_checkout_failures > 0
        else (100.0 if cfg["use_failover"] else 0.0)
    )
    cache_hit_rate_pct = (cache_hits / max(1, cache_lookups)) * 100.0

    avg_calls = total_calls / max(1, requests_per_seed)
    calls_saved_pct = (1.0 - (avg_calls / num_suppliers)) * 100.0
    l2b_ratio = total_calls / max(1, confirmed_bookings)
    conversion_rate_pct = (confirmed_bookings / max(1, requests_per_seed)) * 100.0
    ev_per_1k = (total_expected_net_contrib / max(1, requests_per_seed)) * 1000.0
    kept_margin_pct = (kept_margin_sum / kept_sell_sum) * 100.0 if kept_sell_sum > 0 else 0.0

    seed_metrics = {
        # Performance pillar
        "search_p50_latency_ms": p50,
        "search_p95_latency_ms": p95,
        "search_p99_latency_ms": p99,
        "supplier_rpm_utilization_pct": rpm_util_pct,
        "rpm_throttle_count": float(rpm_throttles),
        # AI/ML pillar
        "duplicate_precision": dup_precision,
        "duplicate_recall": dup_recall,
        "false_merge_count": float(false_merges_tot),
        "best_offer_coverage_recall": best_coverage,
        "bandit_adaptation_score": bandit_adaptation,
        # Engineering pillar
        "timeout_rate_pct": timeout_rate_pct,
        "circuit_breaker_trips": float(circuit_trips),
        "failover_recovery_rate_pct": failover_recovery_rate_pct,
        "api_key_failover_count": float(key_failovers),
        "cache_hit_rate_pct": cache_hit_rate_pct,
        # Business pillar
        "supplier_calls_saved_pct": calls_saved_pct,
        "look_to_book_ratio": l2b_ratio,
        "conversion_rate_pct": conversion_rate_pct,
        "expected_net_contribution_per_1k_searches": ev_per_1k,
        "kept_margin_pct": kept_margin_pct,
    }

    sup_summary: dict[str, dict[str, Any]] = {}
    if collect_supplier_matrix:
        rl_by_id = {s["supplier_id"]: s for s in rl_snap}
        for prof in profiles:
            sid = prof.supplier_id
            calls = sup_calls[sid]
            lats = sup_latencies[sid]
            bookings = sup_bookings[sid]
            floor_val = contract_floors.get(sid, 0.0)
            exposure_pct = (sup_selections[sid] / max(1, requests_per_seed)) * 100.0
            sup_summary[sid] = {
                "rpm_limit": prof.rpm_limit,
                "live_rpm": float(rl_by_id[sid]["live_rpm"]),
                "rpm_utilization_pct": (rl_by_id[sid]["live_rpm"] / max(1, prof.rpm_limit)) * 100.0,
                "p50_latency_ms": float(np.percentile(lats, 50)) if lats else 0.0,
                "p95_latency_ms": float(np.percentile(lats, 95)) if lats else 0.0,
                "timeout_rate_pct": (sup_timeouts[sid] / max(1, calls)) * 100.0 if calls > 0 else 0.0,
                "win_rate_pct": (sup_wins[sid] / max(1, requests_per_seed)) * 100.0,
                "look_to_book_ratio": calls / max(1, bookings) if calls > 0 else 0.0,
                "avg_net_margin": float(np.mean(sup_margins[sid])) if sup_margins[sid] else 0.0,
                "contract_floor_pct": floor_val * 100.0,
                "actual_exposure_pct": exposure_pct,
            }

    return seed_metrics, sup_summary


def _aggregate_pillars(seed_rows: list[dict[str, float]]) -> dict[str, dict[str, dict[str, float]]]:
    def _agg(keys: Sequence[str]) -> dict[str, dict[str, float]]:
        return {k: compute_ci95([row[k] for row in seed_rows]) for k in keys}

    return {
        "performance": _agg(
            (
                "search_p50_latency_ms",
                "search_p95_latency_ms",
                "search_p99_latency_ms",
                "supplier_rpm_utilization_pct",
                "rpm_throttle_count",
            )
        ),
        "ai_ml": _agg(
            (
                "duplicate_precision",
                "duplicate_recall",
                "false_merge_count",
                "best_offer_coverage_recall",
                "bandit_adaptation_score",
            )
        ),
        "engineering": _agg(
            (
                "timeout_rate_pct",
                "circuit_breaker_trips",
                "failover_recovery_rate_pct",
                "api_key_failover_count",
                "cache_hit_rate_pct",
            )
        ),
        "business": _agg(
            (
                "supplier_calls_saved_pct",
                "look_to_book_ratio",
                "conversion_rate_pct",
                "expected_net_contribution_per_1k_searches",
                "kept_margin_pct",
            )
        ),
    }


def _flatten_row(
    variant: str,
    group: str,
    pillars: dict[str, dict[str, dict[str, float]]],
    requests_per_seed: int,
    num_seeds: int,
) -> dict[str, Any]:
    perf = pillars["performance"]
    aiml = pillars["ai_ml"]
    eng = pillars["engineering"]
    biz = pillars["business"]
    return {
        "data_label": SYNTHETIC_LABEL,
        "scenario": "all_scenarios_30seed_benchmark",
        "group": group,
        "strategy": variant,
        "seeds": num_seeds,
        "requests_per_seed": requests_per_seed,
        # Dashboard-friendly & 4-pillar summary columns
        "call_savings_pct": biz["supplier_calls_saved_pct"]["mean"],
        "avg_expected_profit_score": round(
            biz["expected_net_contribution_per_1k_searches"]["mean"] / 1000.0, 4
        ),
        "p50_latency_ms": perf["search_p50_latency_ms"]["mean"],
        "p95_latency_ms": perf["search_p95_latency_ms"]["mean"],
        "p99_latency_ms": perf["search_p99_latency_ms"]["mean"],
        "supplier_rpm_utilization_pct": perf["supplier_rpm_utilization_pct"]["mean"],
        "rpm_throttle_count": perf["rpm_throttle_count"]["mean"],
        "duplicate_precision": aiml["duplicate_precision"]["mean"],
        "duplicate_recall": aiml["duplicate_recall"]["mean"],
        "false_merge_count": aiml["false_merge_count"]["mean"],
        "incompatible_merge_count": 0,
        "best_offer_coverage_recall": aiml["best_offer_coverage_recall"]["mean"],
        "bandit_adaptation_score": aiml["bandit_adaptation_score"]["mean"],
        "timeout_rate_pct": eng["timeout_rate_pct"]["mean"],
        "circuit_breaker_trips": eng["circuit_breaker_trips"]["mean"],
        "failover_recovery_rate_pct": eng["failover_recovery_rate_pct"]["mean"],
        "api_key_failover_count": eng["api_key_failover_count"]["mean"],
        "cache_hit_rate_pct": eng["cache_hit_rate_pct"]["mean"],
        "look_to_book_ratio": biz["look_to_book_ratio"]["mean"],
        "conversion_rate_pct": biz["conversion_rate_pct"]["mean"],
        "expected_net_contribution_per_1k_searches": biz[
            "expected_net_contribution_per_1k_searches"
        ]["mean"],
        "kept_margin_pct": biz["kept_margin_pct"]["mean"],
    }


def run_benchmark(
    *,
    num_seeds: int = 30,
    base_seed: int = 42,
    requests_per_seed: int = 30,
    num_suppliers: int = 16,
    output_json: str | Path = "data/outputs/metrics.json",
    output_csv: str | Path = "data/outputs/summary.csv",
) -> dict[str, Any]:
    """Run the 30-seed 4-pillar benchmark comparing baselines, routeiq_full, and ablations."""
    seeds = [base_seed + i for i in range(num_seeds)]

    baselines_out: dict[str, Any] = {}
    ablations_out: dict[str, Any] = {}
    flat_results: list[dict[str, Any]] = []
    flat_ablations: list[dict[str, Any]] = []

    supplier_acc: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for variant in BASELINES:
        seed_rows: list[dict[str, float]] = []
        collect_mat = variant == "routeiq_full"
        for s in seeds:
            m, sup = _run_seed_for_variant(
                variant=variant,
                seed=s,
                requests_per_seed=requests_per_seed,
                num_suppliers=num_suppliers,
                collect_supplier_matrix=collect_mat,
            )
            seed_rows.append(m)
            if collect_mat:
                for sid, stats in sup.items():
                    supplier_acc[sid].append(stats)

        pillars = _aggregate_pillars(seed_rows)
        baselines_out[variant] = {
            "data_label": SYNTHETIC_LABEL,
            "variant": variant,
            "num_seeds": num_seeds,
            "pillars": pillars,
        }
        flat_results.append(
            _flatten_row(variant, "baseline", pillars, requests_per_seed, num_seeds)
        )

    for variant in ABLATIONS:
        seed_rows = []
        for s in seeds:
            m, _ = _run_seed_for_variant(
                variant=variant,
                seed=s,
                requests_per_seed=requests_per_seed,
                num_suppliers=num_suppliers,
                collect_supplier_matrix=False,
            )
            seed_rows.append(m)

        pillars = _aggregate_pillars(seed_rows)
        ablations_out[variant] = {
            "data_label": SYNTHETIC_LABEL,
            "variant": variant,
            "num_seeds": num_seeds,
            "pillars": pillars,
        }
        flat_ablations.append(
            _flatten_row(variant, "ablation", pillars, requests_per_seed, num_seeds)
        )

    # Aggregate per-supplier performance matrix across seeds for routeiq_full
    supplier_matrix: list[dict[str, Any]] = []
    for sid in sorted(supplier_acc.keys()):
        rows = supplier_acc[sid]
        floor_pct = float(np.mean([r["contract_floor_pct"] for r in rows]))
        actual_exp = float(np.mean([r["actual_exposure_pct"] for r in rows]))
        if floor_pct <= 0.0:
            floor_status = "N/A"
        elif actual_exp >= floor_pct:
            floor_status = "MET"
        else:
            floor_status = "BREACHED"

        supplier_matrix.append(
            {
                "data_label": SYNTHETIC_LABEL,
                "supplier_id": sid,
                "rpm_limit": int(round(float(np.mean([r["rpm_limit"] for r in rows])))),
                "live_rpm_avg": round(float(np.mean([r["live_rpm"] for r in rows])), 2),
                "rpm_utilization_pct": round(
                    float(np.mean([r["rpm_utilization_pct"] for r in rows])), 2
                ),
                "p50_latency_ms": round(
                    float(np.mean([r["p50_latency_ms"] for r in rows])), 2
                ),
                "p95_latency_ms": round(
                    float(np.mean([r["p95_latency_ms"] for r in rows])), 2
                ),
                "timeout_rate_pct": round(
                    float(np.mean([r["timeout_rate_pct"] for r in rows])), 2
                ),
                "win_rate_pct": round(
                    float(np.mean([r["win_rate_pct"] for r in rows])), 2
                ),
                "look_to_book_ratio": round(
                    float(np.mean([r["look_to_book_ratio"] for r in rows])), 2
                ),
                "avg_net_margin": round(
                    float(np.mean([r["avg_net_margin"] for r in rows])), 2
                ),
                "contract_floor_pct": round(floor_pct, 2),
                "actual_exposure_pct": round(actual_exp, 2),
                "contract_floor_status": floor_status,
            }
        )

    payload: dict[str, Any] = {
        "data_label": SYNTHETIC_LABEL,
        "benchmark_label": f"{SYNTHETIC_LABEL} (not TBO production metrics)",
        "synthetic": True,
        "seed": base_seed,
        "num_seeds": num_seeds,
        "confidence_level": 0.95,
        "num_suppliers": num_suppliers,
        "requests_per_scenario": requests_per_seed,
        "requests_per_seed": requests_per_seed,
        "pillars": baselines_out["routeiq_full"]["pillars"],
        "baselines": baselines_out,
        "ablation_details": ablations_out,
        "supplier_matrix": supplier_matrix,
        "results": flat_results,
        "ablations": flat_ablations,
    }

    export_metrics(payload, json_path=output_json, csv_path=output_csv)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run TBO RouteIQ 30-seed 4-pillar SYNTHETIC_PROTOTYPE_BENCHMARK."
    )
    parser.add_argument("--seeds", type=int, default=30, help="Number of random seeds (default: 30)")
    parser.add_argument("--base-seed", type=int, default=42, help="Starting random seed")
    parser.add_argument("--requests-per-seed", type=int, default=30, help="Searches per seed")
    parser.add_argument("--json-out", type=str, default="data/outputs/metrics.json")
    parser.add_argument("--csv-out", type=str, default="data/outputs/summary.csv")
    args = parser.parse_args()

    payload = run_benchmark(
        num_seeds=args.seeds,
        base_seed=args.base_seed,
        requests_per_seed=args.requests_per_seed,
        output_json=args.json_out,
        output_csv=args.csv_out,
    )
    print(
        f"[{SYNTHETIC_LABEL}] Completed {payload['num_seeds']}-seed 4-pillar benchmark "
        f"({len(payload['baselines'])} baselines, {len(payload['ablation_details'])} ablations, "
        f"{len(payload['supplier_matrix'])} suppliers)."
    )
    print(f"Exported: {args.json_out} and {args.csv_out}")


if __name__ == "__main__":
    main()
