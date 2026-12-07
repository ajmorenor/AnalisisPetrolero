import json
from pathlib import Path
import time

import pandas as pd
import xgboost as xgb


class ProxyModelService:
    """Inference service that loads trained XGBoost Proxy Models for fast curve prediction."""

    def __init__(self, models_dir: str | Path = "data/models"):
        self.models_dir = self._resolve_models_dir(models_dir)
        self.metadata_path = self.models_dir / "proxy_metadata.json"
        if not self.metadata_path.exists():
            raise FileNotFoundError(
                f"Proxy metadata file not found: {self.metadata_path}"
            )

        self.metadata = json.loads(self.metadata_path.read_text(encoding="utf-8"))
        self.features: list[str] = self.metadata["features"]
        self.targets: list[str] = self.metadata["targets"]
        self.models: dict[str, xgb.XGBRegressor] = {}

        for target in self.targets:
            model_file = self.metadata["metrics"][target].get(
                "model_file", f"proxy_{target}.json"
            )
            model_path = self.models_dir / model_file
            if not model_path.exists():
                raise FileNotFoundError(f"Proxy model file not found: {model_path}")

            model = xgb.XGBRegressor()
            model.load_model(str(model_path))
            self.models[target] = model

    @staticmethod
    def _resolve_models_dir(models_dir: str | Path) -> Path:
        candidate = Path(models_dir)
        if candidate.exists():
            return candidate.resolve()

        # Fallback relative to repository root or container /app
        repo_root = Path(__file__).resolve().parents[3]
        for root in (repo_root, Path("/app")):
            alt = root / models_dir
            if alt.exists():
                return alt.resolve()

        return candidate

    def predict_curve(
        self,
        inj_rate: float,
        inj_bhp: float,
        prod_bhp: float,
        days_grid: list[float],
    ) -> dict:
        """Predict production curves across days_grid in milliseconds."""
        if not days_grid:
            raise ValueError("days_grid must contain at least one time point.")

        start_time = time.perf_counter()

        input_df = pd.DataFrame(
            {
                "days": [float(d) for d in days_grid],
                "inj_rate": float(inj_rate),
                "inj_bhp": float(inj_bhp),
                "prod_bhp": float(prod_bhp),
            }
        )[self.features]

        predictions: dict[str, list[float] | None] = {}
        for target_name in ("fopt", "fwpt", "fpr"):
            if target_name in self.models:
                preds = self.models[target_name].predict(input_df)
                predictions[target_name] = [round(float(val), 2) for val in preds]
            else:
                predictions[target_name] = None

        elapsed_ms = (time.perf_counter() - start_time) * 1000.0

        return {
            "inputs": {
                "inj_rate": float(inj_rate),
                "inj_bhp": float(inj_bhp),
                "prod_bhp": float(prod_bhp),
            },
            "days": [float(d) for d in days_grid],
            "fopt": predictions["fopt"],
            "fwpt": predictions["fwpt"],
            "fpr": predictions["fpr"],
            "available_targets": list(self.models.keys()),
            "inference_time_ms": round(elapsed_ms, 3),
        }
