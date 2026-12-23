"""Multi-supplier router for TBO RouteIQ.

Supports:
- all_suppliers
- random_k
- static_top_k
- lgbm_epsilon_greedy (LightGBM + bounded epsilon-greedy set-aware selection)

Respects supplier circuit breakers, per-supplier RPM limits, and contractual
minimum exposure floors while emitting structured decision reason codes.
"""

from __future__ import annotations

from dataclasses import dataclass
import lightgbm as lgb
import numpy as np

from routeiq.models import RoutingDecision, SearchRequest
from routeiq.rate_limiter import SupplierRateLimiter


@dataclass
class SupplierStats:
    supplier_id: str
    pulls: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    cooldown_remaining: int = 0
    circuit_open_count: int = 0
    avg_latency_ms: float = 150.0
    avg_profit: float = 40.0
    reliability_prior: float = 0.90

    def update(
        self,
        *,
        success: bool,
        latency_ms: float,
        profit: float,
        threshold: int,
        cooldown_steps: int,
    ) -> None:
        self.pulls += 1
        alpha = 0.15
        self.avg_latency_ms = (1.0 - alpha) * self.avg_latency_ms + alpha * latency_ms
        self.avg_profit = (1.0 - alpha) * self.avg_profit + alpha * profit
        if success:
            self.successes += 1
            self.consecutive_failures = 0
        else:
            self.failures += 1
            self.consecutive_failures += 1
            if self.consecutive_failures >= threshold:
                self.cooldown_remaining = cooldown_steps
                self.circuit_open_count += 1
                self.consecutive_failures = 0

    @property
    def success_rate(self) -> float:
        if self.pulls == 0:
            return self.reliability_prior
        return (self.successes + 2.0 * self.reliability_prior) / (self.pulls + 2.0)


class SupplierRouter:
    """Routes each search request to a subset of suppliers with reason codes."""

    def __init__(
        self,
        supplier_ids: list[str],
        *,
        top_k: int = 5,
        epsilon: float = 0.12,
        min_epsilon: float = 0.0,
        max_epsilon: float = 0.35,
        epsilon_decay: float = 1.0,
        epsilon_floor: float = 0.02,
        cooldown_failures_threshold: int = 2,
        cooldown_steps: int = 4,
        seed: int = 42,
        priors: dict[str, float] | None = None,
        static_order: list[str] | None = None,
        rate_limiter: SupplierRateLimiter | None = None,
        min_exposure_floors: dict[str, float] | None = None,
    ) -> None:
        self.supplier_ids = list(supplier_ids)
        self.top_k = max(1, min(top_k, len(self.supplier_ids)))
        self.min_epsilon = max(0.0, min(1.0, float(min_epsilon)))
        self.max_epsilon = max(self.min_epsilon, min(1.0, float(max_epsilon)))
        self.epsilon = float(np.clip(epsilon, self.min_epsilon, self.max_epsilon))
        self.epsilon_decay = max(0.0, min(1.0, float(epsilon_decay)))
        self.epsilon_floor = float(np.clip(epsilon_floor, self.min_epsilon, self.max_epsilon))
        self.cooldown_failures_threshold = cooldown_failures_threshold
        self.cooldown_steps = cooldown_steps
        self.rng = np.random.default_rng(seed)
        self.rate_limiter = rate_limiter
        self.min_exposure_floors: dict[str, float] = {
            sid: max(0.0, min(1.0, float(floor)))
            for sid, floor in (min_exposure_floors or {}).items()
            if sid in self.supplier_ids
        }
        self._total_decisions: int = 0
        self._selection_counts: dict[str, int] = {sid: 0 for sid in self.supplier_ids}

        self.stats: dict[str, SupplierStats] = {
            sid: SupplierStats(
                supplier_id=sid,
                reliability_prior=(priors or {}).get(sid, 0.90),
            )
            for sid in self.supplier_ids
        }
        if static_order is not None:
            valid = [s for s in static_order if s in self.supplier_ids]
            missing = [s for s in self.supplier_ids if s not in valid]
            self._static_order = valid + missing
        else:
            self._static_order = sorted(
                self.supplier_ids,
                key=lambda s: (self.stats[s].reliability_prior, s),
                reverse=True,
            )
        self._feature_rows: list[list[float]] = []
        self._targets: list[float] = []
        self._model: lgb.Booster | None = None

    def current_epsilon(self) -> float:
        """Return effective exploration rate (fixed when epsilon_decay==1.0, decaying with floor otherwise)."""
        if self.epsilon_decay >= 1.0:
            return self.epsilon
        decayed = self.epsilon * (self.epsilon_decay ** self._total_decisions)
        return float(np.clip(max(self.epsilon_floor, decayed), self.min_epsilon, self.max_epsilon))

    def open_circuit(self, supplier_id: str, steps: int | None = None) -> None:
        """Manually trip the circuit breaker for a supplier."""
        st = self.stats[supplier_id]
        st.cooldown_remaining = max(st.cooldown_remaining, steps or self.cooldown_steps)
        st.circuit_open_count += 1

    def is_circuit_open(self, supplier_id: str) -> bool:
        return self.stats[supplier_id].cooldown_remaining > 0

    def _featurize(self, sid: str, request: SearchRequest, step_idx: int) -> list[float]:
        st = self.stats[sid]
        is_peak = 1.0 if "peak" in request.scenario else 0.0
        is_drift = 1.0 if "drift" in request.scenario else 0.0
        is_chaos = 1.0 if "chaos" in request.scenario else 0.0
        return [
            st.success_rate,
            st.avg_latency_ms / 1000.0,
            st.avg_profit / 100.0,
            float(st.pulls) / 100.0,
            float(st.cooldown_remaining),
            float(request.adults),
            float(len(request.children_ages)),
            is_peak,
            is_drift,
            is_chaos,
            float(step_idx % 24) / 24.0,
        ]

    def _fit_model_if_ready(self) -> None:
        if len(self._targets) < 60:
            return
        X = np.asarray(self._feature_rows[-600:], dtype=np.float32)
        y = np.asarray(self._targets[-600:], dtype=np.float32)
        ds = lgb.Dataset(X, label=y, free_raw_data=True)
        params = {
            "objective": "regression",
            "learning_rate": 0.08,
            "num_leaves": 7,
            "min_data_in_leaf": 8,
            "num_threads": 1,
            "seed": 42,
            "verbose": -1,
        }
        self._model = lgb.train(params, ds, num_boost_round=24)

    def record_outcome(
        self,
        request: SearchRequest,
        supplier_id: str,
        *,
        success: bool,
        latency_ms: float,
        profit: float,
        step_idx: int = 0,
    ) -> None:
        feat = self._featurize(supplier_id, request, step_idx)
        target = (profit if success else -20.0) - 0.02 * latency_ms
        self._feature_rows.append(feat)
        self._targets.append(target)
        self.stats[supplier_id].update(
            success=success,
            latency_ms=latency_ms,
            profit=profit,
            threshold=self.cooldown_failures_threshold,
            cooldown_steps=self.cooldown_steps,
        )
        if len(self._targets) % 40 == 0:
            self._fit_model_if_ready()

    def _tick_cooldowns(self) -> None:
        for st in self.stats.values():
            if st.cooldown_remaining > 0:
                st.cooldown_remaining -= 1

    def _record_selection_counts(self, selected: list[str], *, consume_rpm: bool) -> None:
        self._total_decisions += 1
        for sid in selected:
            self._selection_counts[sid] += 1
            if consume_rpm and self.rate_limiter is not None:
                self.rate_limiter.allow(sid)

    def _find_floor_due_suppliers(self, eligible: list[str], max_slots: int) -> list[str]:
        if not self.min_exposure_floors or max_slots <= 0:
            return []
        next_total = self._total_decisions + 1
        deficits: list[tuple[float, str]] = []
        for sid in eligible:
            floor = self.min_exposure_floors.get(sid, 0.0)
            if floor <= 0.0:
                continue
            current_share = self._selection_counts[sid] / next_total
            if current_share < floor:
                deficits.append((floor - current_share, sid))
        deficits.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
        return [sid for _, sid in deficits[:max_slots]]

    def select_suppliers(
        self,
        request: SearchRequest,
        *,
        strategy: str = "lgbm_epsilon_greedy",
        step_idx: int = 0,
        top_k: int | None = None,
        use_cooldown: bool = True,
        respect_rpm: bool = True,
        consume_rpm: bool = True,
    ) -> RoutingDecision:
        k = self.top_k if top_k is None else max(1, min(top_k, len(self.supplier_ids)))
        reason_codes: dict[str, list[str]] = {sid: [] for sid in self.supplier_ids}

        if strategy == "all_suppliers":
            for sid in self.supplier_ids:
                reason_codes[sid].append("BASELINE_ALL")
            self._record_selection_counts(self.supplier_ids, consume_rpm=False)
            return RoutingDecision(
                request_id=request.request_id,
                strategy=strategy,
                selected_suppliers=list(self.supplier_ids),
                skipped_suppliers=[],
                reason_codes=reason_codes,
                epsilon_used=0.0,
            )

        if strategy == "random_k":
            chosen = list(self.rng.choice(self.supplier_ids, size=k, replace=False))
            for sid in self.supplier_ids:
                reason_codes[sid].append("BASELINE_RANDOM_K" if sid in chosen else "SKIPPED_RANDOM")
            self._record_selection_counts(chosen, consume_rpm=False)
            return RoutingDecision(
                request_id=request.request_id,
                strategy=strategy,
                selected_suppliers=chosen,
                skipped_suppliers=[s for s in self.supplier_ids if s not in chosen],
                reason_codes=reason_codes,
                epsilon_used=1.0,
            )

        if strategy == "static_top_k":
            chosen = list(self._static_order[:k])
            for sid in self.supplier_ids:
                reason_codes[sid].append("BASELINE_STATIC_TOP_K" if sid in chosen else "SKIPPED_STATIC_RANK")
            self._record_selection_counts(chosen, consume_rpm=False)
            return RoutingDecision(
                request_id=request.request_id,
                strategy=strategy,
                selected_suppliers=chosen,
                skipped_suppliers=[s for s in self.supplier_ids if s not in chosen],
                reason_codes=reason_codes,
                epsilon_used=0.0,
            )

        # LightGBM + bounded epsilon-greedy set-aware selection
        eligible: list[str] = []
        circuit_open: list[str] = []
        throttled: list[str] = []

        for sid in self.supplier_ids:
            blocked = False
            if use_cooldown and self.stats[sid].cooldown_remaining > 0:
                circuit_open.append(sid)
                reason_codes[sid].append("CIRCUIT_BREAKER_OPEN")
                reason_codes[sid].append("FAILURE_COOLDOWN")
                blocked = True
            if respect_rpm and self.rate_limiter is not None and not self.rate_limiter.has_quota(sid):
                throttled.append(sid)
                reason_codes[sid].append("RPM_THROTTLED")
                blocked = True
            if not blocked:
                eligible.append(sid)

        # Fallback to cooldown suppliers only if non-throttled eligible pool is below k
        if len(eligible) < k:
            for sid in circuit_open:
                if len(eligible) >= k:
                    break
                if sid not in throttled:
                    eligible.append(sid)
                    reason_codes[sid].append("COOLDOWN_FALLBACK_MIN_K")

        if self._model is not None and eligible:
            X = np.asarray(
                [self._featurize(sid, request, step_idx) for sid in eligible],
                dtype=np.float32,
            )
            preds = self._model.predict(X)
            scored = {sid: float(pred) for sid, pred in zip(eligible, preds)}
            score_tag = "LGBM_EXPLOIT"
        else:
            scored = {
                sid: self.stats[sid].success_rate * self.stats[sid].avg_profit
                - 0.02 * self.stats[sid].avg_latency_ms
                for sid in eligible
            }
            score_tag = "PRIOR_WARMUP"

        ranked_eligible = sorted(eligible, key=lambda s: (scored[s], s), reverse=True)
        effective_k = min(k, len(ranked_eligible))

        # 1) Contractual minimum exposure floor reservations among eligible suppliers
        contract_reserved = self._find_floor_due_suppliers(ranked_eligible, max_slots=effective_k)
        selected: list[str] = list(contract_reserved)
        for sid in contract_reserved:
            reason_codes[sid].append("CONTRACT_MIN_EXPOSURE_FLOOR")

        remaining_pool = [sid for sid in ranked_eligible if sid not in selected]
        remaining_slots = effective_k - len(selected)

        # 2) Bounded epsilon-greedy set-aware selection for remaining slots
        eff_epsilon = self.current_epsilon()
        if remaining_slots > 0:
            if (
                eff_epsilon > 0.0
                and self.rng.random() < eff_epsilon
                and len(remaining_pool) > remaining_slots
            ):
                exploit_n = max(0, remaining_slots - 1)
                exploit_picks = remaining_pool[:exploit_n]
                for sid in exploit_picks:
                    selected.append(sid)
                    reason_codes[sid].append(score_tag)
                explore_pool = remaining_pool[exploit_n:]
                explore_sid = str(self.rng.choice(explore_pool))
                selected.append(explore_sid)
                reason_codes[explore_sid].append("EPSILON_EXPLORE")
            else:
                for sid in remaining_pool[:remaining_slots]:
                    selected.append(sid)
                    reason_codes[sid].append(score_tag)

        skipped = [s for s in self.supplier_ids if s not in selected]
        for sid in skipped:
            if not any(
                code in reason_codes[sid]
                for code in ("CIRCUIT_BREAKER_OPEN", "FAILURE_COOLDOWN", "RPM_THROTTLED")
            ):
                reason_codes[sid].append("SET_AWARE_PRUNED")

        self._record_selection_counts(selected, consume_rpm=consume_rpm)
        self._tick_cooldowns()
        return RoutingDecision(
            request_id=request.request_id,
            strategy=strategy,
            selected_suppliers=selected,
            skipped_suppliers=skipped,
            throttled_suppliers=throttled,
            circuit_open_suppliers=circuit_open,
            contract_floor_suppliers=contract_reserved,
            reason_codes=reason_codes,
            epsilon_used=eff_epsilon,
        )
