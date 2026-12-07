from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sqlalchemy.orm import Session

from app.models.history_matching import ObservedProductionHistory

DEFAULT_WEIGHTS = {"oil_cum": 0.5, "water_cum": 0.3, "pressure": 0.2}


def _integrate_series(days: np.ndarray, rates: np.ndarray) -> np.ndarray:
    """Integrate rate series (STB/day) over days to obtain cumulative volume (STB)."""
    dt = np.diff(days, prepend=0.0)
    dt = np.maximum(dt, 0.0)
    return np.cumsum(rates * dt)


def load_full_summary_dataframe(smry_path: str | Path) -> tuple[pd.DataFrame, np.ndarray]:
    """Read full .SMSPEC/.UNSMRY dataframe and elapsed days array via ecl2df/resdata."""
    path = Path(smry_path)
    if not path.exists():
        raise FileNotFoundError(f"Summary file not found: {path}")

    df = pd.DataFrame()
    days_arr: np.ndarray | None = None

    try:
        from ecl.summary import EclSum
        import ecl2df.summary

        eclsum = EclSum(str(path))
        df = ecl2df.summary.df(eclsum)
        if not df.empty:
            days_arr = np.asarray(eclsum.days, dtype=float)
    except Exception:
        df = pd.DataFrame()

    if df.empty:
        from resdata.summary import Summary

        summary = Summary(str(path))
        days_arr = np.asarray(summary.days, dtype=float)
        data = {key: summary.numpy_vector(key) for key in summary.keys()}
        df = pd.DataFrame(data, index=pd.to_datetime(summary.dates))

    if days_arr is None or len(days_arr) != len(df):
        if "DAYS" in df.columns:
            days_arr = df["DAYS"].to_numpy(dtype=float)
        elif "YEARS" in df.columns:
            days_arr = df["YEARS"].to_numpy(dtype=float) * 365.25
        else:
            raise ValueError(f"Unable to determine elapsed days from {path}")

    df = df.copy()
    df["DAYS"] = days_arr
    df = df.sort_values("DAYS").reset_index(drop=True)
    return df, df["DAYS"].to_numpy(dtype=float)


def extract_simulation_entities(
    smry_path: str | Path,
    top_n_wells: int = 3,
    well_names: list[str] | None = None,
) -> pd.DataFrame:
    """Extract FIELD and key producer WELL series into normalized entity rows."""
    df, days = load_full_summary_dataframe(smry_path)
    cols = set(df.columns)

    rows: list[pd.DataFrame] = []

    # 1) FIELD level
    fopr = df["FOPR"].to_numpy(dtype=float) if "FOPR" in cols else None
    fwpr = df["FWPR"].to_numpy(dtype=float) if "FWPR" in cols else None

    if "FOPT" in cols and df["FOPT"].notna().any():
        fopt = df["FOPT"].to_numpy(dtype=float)
    elif fopr is not None:
        fopt = _integrate_series(days, fopr)
    else:
        fopt = np.full_like(days, np.nan)

    if "FWPT" in cols and df["FWPT"].notna().any():
        fwpt = df["FWPT"].to_numpy(dtype=float)
    elif fwpr is not None:
        fwpt = _integrate_series(days, fwpr)
    else:
        fwpt = np.full_like(days, np.nan)

    if "FPR" in cols and df["FPR"].notna().any():
        fpr = df["FPR"].to_numpy(dtype=float)
    elif "BPR:1,1,1" in cols and df["BPR:1,1,1"].notna().any():
        fpr = df["BPR:1,1,1"].to_numpy(dtype=float)
    else:
        fpr = np.full_like(days, np.nan)

    rows.append(
        pd.DataFrame(
            {
                "entity_type": "FIELD",
                "entity_name": "FIELD",
                "days": days,
                "oil_cum": fopt,
                "oil_rate": fopr if fopr is not None else np.nan,
                "water_cum": fwpt,
                "pressure": fpr,
            }
        )
    )

    # 2) WELL level (up to top_n_wells key oil producers)
    if well_names is None:
        wopr_cols = [
            c
            for c in df.columns
            if c.startswith("WOPR:") and not c.split(":", 1)[1].startswith("INJ")
        ]
        if wopr_cols and top_n_wells > 0:
            ranked = (
                df[wopr_cols].mean().sort_values(ascending=False).head(top_n_wells)
            )
            selected_wells = [c.split(":", 1)[1] for c in ranked.index]
        else:
            selected_wells = []
    else:
        selected_wells = well_names

    for well in selected_wells:
        wopr_col = f"WOPR:{well}"
        wopt_col = f"WOPT:{well}"
        wwpr_col = f"WWPR:{well}"
        wwpt_col = f"WWPT:{well}"
        wbhp_col = f"WBHP:{well}"

        wopr = df[wopr_col].to_numpy(dtype=float) if wopr_col in cols else None
        wwpr = df[wwpr_col].to_numpy(dtype=float) if wwpr_col in cols else None

        if wopt_col in cols and df[wopt_col].notna().any():
            wopt = df[wopt_col].to_numpy(dtype=float)
        elif wopr is not None:
            wopt = _integrate_series(days, wopr)
        else:
            wopt = np.full_like(days, np.nan)

        if wwpt_col in cols and df[wwpt_col].notna().any():
            wwpt = df[wwpt_col].to_numpy(dtype=float)
        elif wwpr is not None:
            wwpt = _integrate_series(days, wwpr)
        else:
            wwpt = np.full_like(days, np.nan)

        wbhp = (
            df[wbhp_col].to_numpy(dtype=float)
            if wbhp_col in cols
            else np.full_like(days, np.nan)
        )

        rows.append(
            pd.DataFrame(
                {
                    "entity_type": "WELL",
                    "entity_name": well,
                    "days": days,
                    "oil_cum": wopt,
                    "oil_rate": wopr if wopr is not None else np.nan,
                    "water_cum": wwpt,
                    "pressure": wbhp,
                }
            )
        )

    return pd.concat(rows, ignore_index=True)


class HistoryMatchingService:
    """Objective-function service comparing simulated runs against observed field/well history."""

    def __init__(
        self,
        observed_csv: str | Path | None = None,
        dataset_name: str = "spe9_observed_v1",
        db_session: Session | None = None,
    ):
        self.dataset_name = dataset_name
        self.observed_df = self._load_observed_data(
            observed_csv=observed_csv, dataset_name=dataset_name, db_session=db_session
        )

    @staticmethod
    def _load_observed_data(
        observed_csv: str | Path | None,
        dataset_name: str,
        db_session: Session | None,
    ) -> pd.DataFrame:
        if observed_csv is not None:
            csv_path = Path(observed_csv)
            if not csv_path.exists():
                raise FileNotFoundError(f"Observed history CSV not found: {csv_path}")
            df = pd.read_csv(csv_path)
            if df.empty:
                raise ValueError(f"Observed history CSV is empty: {csv_path}")
            return df

        if db_session is not None:
            rows = (
                db_session.query(ObservedProductionHistory)
                .filter(ObservedProductionHistory.dataset_name == dataset_name)
                .order_by(
                    ObservedProductionHistory.entity_type,
                    ObservedProductionHistory.entity_name,
                    ObservedProductionHistory.days,
                )
                .all()
            )
            if not rows:
                raise ValueError(
                    f"No observed records found in DB for dataset_name='{dataset_name}'."
                )
            return pd.DataFrame(
                [
                    {
                        "dataset_name": r.dataset_name,
                        "entity_type": r.entity_type,
                        "entity_name": r.entity_name,
                        "days": r.days,
                        "oil_cum": r.oil_cum,
                        "oil_rate": r.oil_rate,
                        "water_cum": r.water_cum,
                        "pressure": r.pressure,
                    }
                    for r in rows
                ]
            )

        default_csv = Path("data/datasets/observed_history_spe9.csv")
        if default_csv.exists():
            return pd.read_csv(default_csv)

        raise ValueError(
            "Either observed_csv or db_session with observed records must be provided."
        )

    @staticmethod
    def _compute_variable_metrics(
        obs_vals: np.ndarray, sim_interp: np.ndarray
    ) -> dict[str, float]:
        rmse = float(root_mean_squared_error(obs_vals, sim_interp))
        mae = float(mean_absolute_error(obs_vals, sim_interp))
        obs_std = max(float(np.std(obs_vals)), 1e-6)
        nrmse = float(rmse / obs_std)
        r2 = float(r2_score(obs_vals, sim_interp)) if len(obs_vals) >= 2 else 0.0
        return {
            "rmse": round(rmse, 4),
            "mae": round(mae, 4),
            "nrmse": round(nrmse, 6),
            "r2": round(r2, 6),
        }

    def evaluate_simulation(
        self,
        smry_path: str | Path,
        weights: dict[str, float] | None = None,
    ) -> dict:
        """Evaluate simulated .SMSPEC curves against observed history using linear interpolation."""
        active_weights = dict(DEFAULT_WEIGHTS if weights is None else weights)

        observed_wells = sorted(
            self.observed_df[self.observed_df["entity_type"] == "WELL"]["entity_name"]
            .unique()
            .tolist()
        )
        sim_df = extract_simulation_entities(
            smry_path=smry_path, well_names=observed_wells
        )

        metrics_by_variable: dict[str, dict[str, float]] = {}
        n_points_evaluated = 0

        # Evaluate FIELD level variables
        obs_field = (
            self.observed_df[self.observed_df["entity_type"] == "FIELD"]
            .sort_values("days")
        )
        sim_field = (
            sim_df[sim_df["entity_type"] == "FIELD"].sort_values("days")
        )

        if not obs_field.empty and not sim_field.empty:
            obs_days = obs_field["days"].to_numpy(dtype=float)
            sim_days = sim_field["days"].to_numpy(dtype=float)
            n_points_evaluated += len(obs_days)

            for var_name in ("oil_cum", "water_cum", "pressure", "oil_rate"):
                valid_obs = obs_field[var_name].notna()
                valid_sim = sim_field[var_name].notna()
                if valid_obs.sum() >= 2 and valid_sim.sum() >= 2:
                    obs_t = obs_field.loc[valid_obs, "days"].to_numpy(dtype=float)
                    obs_y = obs_field.loc[valid_obs, var_name].to_numpy(dtype=float)
                    sim_t = sim_field.loc[valid_sim, "days"].to_numpy(dtype=float)
                    sim_y = sim_field.loc[valid_sim, var_name].to_numpy(dtype=float)

                    sim_interp = np.interp(obs_t, sim_t, sim_y)
                    metrics_by_variable[var_name] = self._compute_variable_metrics(
                        obs_y, sim_interp
                    )

        # Evaluate WELL oil rates if present
        for well in observed_wells:
            obs_w = self.observed_df[
                (self.observed_df["entity_type"] == "WELL")
                & (self.observed_df["entity_name"] == well)
            ].sort_values("days")
            sim_w = sim_df[
                (sim_df["entity_type"] == "WELL") & (sim_df["entity_name"] == well)
            ].sort_values("days")

            if obs_w.empty or sim_w.empty:
                continue

            valid_obs = obs_w["oil_rate"].notna()
            valid_sim = sim_w["oil_rate"].notna()
            if valid_obs.sum() >= 2 and valid_sim.sum() >= 2:
                obs_t = obs_w.loc[valid_obs, "days"].to_numpy(dtype=float)
                obs_y = obs_w.loc[valid_obs, "oil_rate"].to_numpy(dtype=float)
                sim_t = sim_w.loc[valid_sim, "days"].to_numpy(dtype=float)
                sim_y = sim_w.loc[valid_sim, "oil_rate"].to_numpy(dtype=float)

                sim_interp = np.interp(obs_t, sim_t, sim_y)
                n_points_evaluated += len(obs_t)
                metrics_by_variable[f"well_{well}_oil_rate"] = (
                    self._compute_variable_metrics(obs_y, sim_interp)
                )

        # Weighted sum of NRMSEs across configured weighted variables
        total_loss = 0.0
        applied_weight_sum = 0.0
        for var_name, weight in active_weights.items():
            if var_name in metrics_by_variable:
                total_loss += float(weight) * metrics_by_variable[var_name]["nrmse"]
                applied_weight_sum += float(weight)

        if applied_weight_sum > 0 and abs(applied_weight_sum - 1.0) > 1e-6:
            total_loss = total_loss / applied_weight_sum

        return {
            "total_loss": round(float(total_loss), 6),
            "metrics_by_variable": metrics_by_variable,
            "n_points_evaluated": int(n_points_evaluated),
        }
