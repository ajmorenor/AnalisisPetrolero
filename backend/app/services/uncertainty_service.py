import time

import numpy as np
import pandas as pd

from app.services.proxy_service import ProxyModelService


class UncertaintyService:
    """Vectorized Monte Carlo engine for P10/P50/P90 production uncertainty bands."""

    def __init__(self, proxy_service: ProxyModelService | None = None):
        self.proxy_service = proxy_service or ProxyModelService()

    def run_monte_carlo(
        self,
        inj_rate_mean: float,
        inj_rate_std: float,
        inj_bhp_mean: float,
        inj_bhp_std: float,
        prod_bhp_mean: float,
        prod_bhp_std: float,
        days_grid: list[float],
        n_simulations: int = 1000,
        seed: int = 42,
    ) -> dict:
        """Run vectorized Monte Carlo simulation and return SPE-PRMS P90/P50/P10 bands."""
        if n_simulations <= 0:
            raise ValueError("n_simulations must be a positive integer.")
        if not days_grid:
            raise ValueError("days_grid must contain at least one time point.")

        start_time = time.perf_counter()

        rng = np.random.default_rng(seed)
        ranges = self.proxy_service.metadata.get("feature_ranges", {})

        def _sample_and_clip(mean: float, std: float, feat_name: str) -> np.ndarray:
            samples = rng.normal(loc=float(mean), scale=max(0.0, float(std)), size=n_simulations)
            bounds = ranges.get(feat_name)
            if bounds is not None:
                samples = np.clip(samples, float(bounds["min"]), float(bounds["max"]))
            return samples

        inj_rate_samples = _sample_and_clip(inj_rate_mean, inj_rate_std, "inj_rate")
        inj_bhp_samples = _sample_and_clip(inj_bhp_mean, inj_bhp_std, "inj_bhp")
        prod_bhp_samples = _sample_and_clip(prod_bhp_mean, prod_bhp_std, "prod_bhp")

        days_arr = np.asarray(days_grid, dtype=float)
        n_days = len(days_arr)

        # Build a single vectorized input matrix of shape (n_simulations * n_days, 4)
        X_batch = pd.DataFrame(
            {
                "days": np.tile(days_arr, n_simulations),
                "inj_rate": np.repeat(inj_rate_samples, n_days),
                "inj_bhp": np.repeat(inj_bhp_samples, n_days),
                "prod_bhp": np.repeat(prod_bhp_samples, n_days),
            }
        )[self.proxy_service.features]

        target_results: dict[str, dict | None] = {}
        for target_name in ("fopt", "fwpt", "fpr"):
            model = self.proxy_service.models.get(target_name)
            if model is None:
                target_results[target_name] = None
                continue

            # Single vectorized prediction call per target
            preds_flat = model.predict(X_batch)
            matrix = preds_flat.reshape(n_simulations, n_days)
            if target_name in ("fopt", "fwpt"):
                matrix = np.maximum(matrix, 0.0)

            # SPE-PRMS convention: P90 = 10th percentile (conservative),
            # P50 = 50th percentile (expected), P10 = 90th percentile (optimistic)
            p90 = np.percentile(matrix, 10, axis=0)
            p50 = np.percentile(matrix, 50, axis=0)
            p10 = np.percentile(matrix, 90, axis=0)
            mean = np.mean(matrix, axis=0)

            target_results[target_name] = {
                "p90": [round(float(v), 2) for v in p90],
                "p50": [round(float(v), 2) for v in p50],
                "p10": [round(float(v), 2) for v in p10],
                "mean": [round(float(v), 2) for v in mean],
            }

        elapsed_ms = (time.perf_counter() - start_time) * 1000.0

        return {
            "days": [float(d) for d in days_arr],
            "n_simulations": int(n_simulations),
            "seed": int(seed),
            "elapsed_ms": round(elapsed_ms, 3),
            "available_targets": list(self.proxy_service.models.keys()),
            "fopt": target_results["fopt"],
            "fwpt": target_results["fwpt"],
            "fpr": target_results["fpr"],
        }
