"""Multi-supplier router for TBO RouteIQ.

Supports:
- all_suppliers
- random_k
- static_top_k
- lgbm_epsilon_greedy (LightGBM + epsilon-greedy set-aware selection)

Includes failure cooldowns and decision reason codes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import numpy as np
import lightgbm as lgb

from routeiq.models import RoutingDecision, SearchRequest


@dataclass
class SupplierStats:
    supplier_id: str
    pulls: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    cooldown_remaining: int = 0
    avg_latency_ms: float = 150.0
    avg_profit: float = 40.0
    reliability_prior: float = 0.90

    def update(self, *, success: bool, latency_ms: float, profit: float, threshold: int, cooldown_steps: int) -> None:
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
        cooldown_failures_threshold: int = 2,
        cooldown_steps: int = 4,
        seed: int = 42,
        priors: dict[str, float] | None = None,
    ) -> None:
        self.supplier_ids = list(supplier_ids)
        self.top_k = max(1, min(top_k, len(self.supplier_ids)))
        self.epsilon = epsilon
        self.cooldown_failures_threshold = cooldown_failures_threshold
        self.cooldown_steps = cooldown_steps
        self.rng = np.random.default_rng(seed)

        self.stats: dict[str, SupplierStats] = {
            sid: SupplierStats(
                supplier_id=sid,
                reliability_prior=(priors or {}).get(sid, 0.90),
            )
            for sid in self.supplier_ids
        }
        self._static_order = sorted(
            self.supplier_ids,
            key=lambda s: (self.stats[s].reliability_prior, s),
            reverse=True,
        )
        self._feature_rows: list[list[float]] = []
        self._targets: list[float] = []
        self._model: lgb.Booster | None = None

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

    def select_suppliers(
        self,
        request: SearchRequest,
        *,
        strategy: str = "lgbm_epsilon_greedy",
        step_idx: int = 0,
        top_k: int | None = None,
        use_cooldown: bool = True,
    ) -> RoutingDecision:
        k = self.top_k if top_k is None else max(1, min(top_k, len(self.supplier_ids)))
        reason_codes: dict[str, list[str]] = {sid: [] for sid in self.supplier_ids}

        if strategy == "all_suppliers":
            for sid in self.supplier_ids:
                reason_codes[sid].append("BASELINE_ALL")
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
            return RoutingDecision(
                request_id=request.request_id,
                strategy=strategy,
                selected_suppliers=chosen,
                skipped_suppliers=[s for s in self.supplier_ids if s not in chosen],
                reason_codes=reason_codes,
                epsilon_used=0.0,
            )

        # LightGBM + epsilon-greedy set-aware selection
        eligible: list[str] = []
        on_cooldown: list[str] = []
        for sid in self.supplier_ids:
            if use_cooldown and self.stats[sid].cooldown_remaining > 0:
                on_cooldown.append(sid)
                reason_codes[sid].append("FAILURE_COOLDOWN")
            else:
                eligible.append(sid)

        if len(eligible) < k:
            eligible.extend(on_cooldown[: k - len(eligible)])
            for sid in eligible:
                if sid in on_cooldown:
                    reason_codes[sid].append("COOLDOWN_FALLBACK_MIN_K")

        if self._model is not None:
            X = np.asarray([self._featurize(sid, request, step_idx) for sid in eligible], dtype=np.float32)
            preds = self._model.predict(X)
            scored = {sid: float(pred) for sid, pred in zip(eligible, preds)}
            score_tag = "LGBM_EXPLOIT"
        else:
            scored = {
                sid: self.stats[sid].success_rate * self.stats[sid].avg_profit - 0.02 * self.stats[sid].avg_latency_ms
                for sid in eligible
            }
            score_tag = "PRIOR_WARMUP"

        ranked_eligible = sorted(eligible, key=lambda s: (scored[s], s), reverse=True)
        selected: list[str] = []
        if self.rng.random() < self.epsilon and len(ranked_eligible) > k:
            exploit_n = max(1, k - 1)
            selected.extend(ranked_eligible[:exploit_n])
            for sid in selected:
                reason_codes[sid].append(score_tag)
            explore_pool = ranked_eligible[exploit_n:]
            explore_sid = str(self.rng.choice(explore_pool))
            selected.append(explore_sid)
            reason_codes[explore_sid].append("EPSILON_EXPLORE")
        else:
            selected = ranked_eligible[:k]
            for sid in selected:
                reason_codes[sid].append(score_tag)

        skipped = [s for s in self.supplier_ids if s not in selected]
        for sid in skipped:
            if "FAILURE_COOLDOWN" not in reason_codes[sid]:
                reason_codes[sid].append("SET_AWARE_PRUNED")

        self._tick_cooldowns()
        return RoutingDecision(
            request_id=request.request_id,
            strategy=strategy,
            selected_suppliers=selected,
            skipped_suppliers=skipped,
            reason_codes=reason_codes,
            epsilon_used=self.epsilon,
        )
