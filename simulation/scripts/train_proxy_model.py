#!/usr/bin/env python3
"""Train XGBoost Proxy Models on LHS reservoir simulation results."""

import argparse
import json
from pathlib import Path
import sys
import time

import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import GroupShuffleSplit
import xgboost as xgb

FEATURES = ["days", "inj_rate", "inj_bhp", "prod_bhp"]
CANDIDATE_TARGETS = ["fopt", "fwpt", "fpr"]


def parse_args():
    parser = argparse.ArgumentParser(
        description="Train XGBoost surrogate (Proxy) models for reservoir production curves."
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default="data/datasets/proxy_training_dataset.csv",
        help="Path to consolidated proxy training CSV (default: data/datasets/proxy_training_dataset.csv)",
    )
    parser.add_argument(
        "--models-dir",
        type=str,
        default="data/models",
        help="Directory to save trained XGBoost JSON models and metadata (default: data/models)",
    )
    parser.add_argument(
        "--test-size",
        type=float,
        default=0.2,
        help="Fraction of simulation cases reserved for test split (default: 0.2)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducible splitting and training (default: 42)",
    )
    return parser.parse_args()


def _integrate_rate_to_cumulative(df: pd.DataFrame, rate_col: str) -> pd.Series:
    """Compute cumulative production per case_id by integrating rate over days."""
    df_sorted = df.sort_values(["case_id", "days"]).copy()
    cum_values = pd.Series(index=df_sorted.index, dtype=float)

    for _, group in df_sorted.groupby("case_id", sort=False):
        days = group["days"].to_numpy(dtype=float)
        rates = group[rate_col].to_numpy(dtype=float)
        dt = np.diff(days, prepend=0.0)
        dt = np.maximum(dt, 0.0)
        cum_values.loc[group.index] = np.cumsum(rates * dt)

    return cum_values.reindex(df.index)


def load_and_prepare_dataset(dataset_path: Path) -> tuple[pd.DataFrame, dict[str, str]]:
    if not dataset_path.exists():
        raise FileNotFoundError(f"Training dataset not found: {dataset_path}")

    df = pd.read_csv(dataset_path)
    df.columns = [c.strip().lower() for c in df.columns]

    required_cols = ["case_id"] + FEATURES
    missing_inputs = [c for c in required_cols if c not in df.columns]
    if missing_inputs:
        raise ValueError(f"Missing required input columns: {missing_inputs}")

    if df[FEATURES].isna().any().any():
        raise ValueError("Input feature columns contain NaN values.")

    derived_targets: dict[str, str] = {}

    # Derive cumulative targets if missing/all-NaN and corresponding rate exists
    rate_fallbacks = {"fopt": "fopr", "fwpt": "fwpr"}
    for target_col, rate_col in rate_fallbacks.items():
        has_valid_target = target_col in df.columns and df[target_col].notna().any()
        if not has_valid_target and rate_col in df.columns and df[rate_col].notna().any():
            print(
                f"[INFO] '{target_col}' not populated in dataset; deriving via time integration of '{rate_col}'."
            )
            df[target_col] = _integrate_rate_to_cumulative(df, rate_col)
            derived_targets[target_col] = f"Integrated from {rate_col} * dt"

    return df, derived_targets


def main():
    args = parse_args()
    dataset_path = Path(args.dataset)
    models_dir = Path(args.models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    df, derived_targets = load_and_prepare_dataset(dataset_path)

    available_targets: list[str] = []
    skipped_targets: dict[str, str] = {}
    for target in CANDIDATE_TARGETS:
        if target in df.columns and df[target].notna().sum() > 0:
            available_targets.append(target)
        else:
            skipped_targets[target] = "Column missing or all values are NaN in dataset"

    if not available_targets:
        raise ValueError(
            f"None of the target columns {CANDIDATE_TARGETS} have valid non-null values in {dataset_path}."
        )

    # Group split by case_id to prevent data leakage across timesteps of the same run
    splitter = GroupShuffleSplit(
        n_splits=1, test_size=args.test_size, random_state=args.seed
    )
    train_idx, test_idx = next(splitter.split(df, groups=df["case_id"]))

    train_df = df.iloc[train_idx].copy()
    test_df = df.iloc[test_idx].copy()

    train_case_ids = sorted(train_df["case_id"].unique().tolist())
    test_case_ids = sorted(test_df["case_id"].unique().tolist())

    feature_ranges = {
        feat: {
            "min": round(float(train_df[feat].min()), 4),
            "max": round(float(train_df[feat].max()), 4),
        }
        for feat in FEATURES
    }

    xgb_params = {
        "n_estimators": 300,
        "learning_rate": 0.05,
        "max_depth": 5,
        "subsample": 0.8,
        "colsample_bytree": 0.9,
        "random_state": args.seed,
        "n_jobs": -1,
    }

    metrics: dict[str, dict] = {}
    summary_rows: list[dict] = []

    print("=" * 78)
    print("               PROXY MODEL TRAINING PIPELINE (XGBOOST)                ")
    print("=" * 78)
    print(f"Dataset          : {dataset_path}")
    print(f"Total Rows       : {len(df)} (Train: {len(train_df)}, Test: {len(test_df)})")
    print(f"Train Case IDs   : {train_case_ids}")
    print(f"Test Case IDs    : {test_case_ids}")
    print(f"Features         : {FEATURES}")
    print(f"Targets to Train : {available_targets}")
    if skipped_targets:
        print(f"Skipped Targets  : {skipped_targets}")
    print("-" * 78)

    for target in available_targets:
        train_sub = train_df.dropna(subset=[target])
        test_sub = test_df.dropna(subset=[target])

        X_train = train_sub[FEATURES]
        y_train = train_sub[target]
        X_test = test_sub[FEATURES]
        y_test = test_sub[target]

        model = xgb.XGBRegressor(**xgb_params)
        model.fit(X_train, y_train)

        # Evaluate test predictions and measure average inference latency
        y_pred = model.predict(X_test)
        n_bench = 20
        t0 = time.perf_counter()
        for _ in range(n_bench):
            _ = model.predict(X_test)
        avg_inf_ms = ((time.perf_counter() - t0) / n_bench) * 1000.0

        rmse = float(root_mean_squared_error(y_test, y_pred))
        mae = float(mean_absolute_error(y_test, y_pred))
        r2 = float(r2_score(y_test, y_pred))

        model_filename = f"proxy_{target}.json"
        model_path = models_dir / model_filename
        model.save_model(str(model_path))

        metrics[target] = {
            "rmse": round(rmse, 4),
            "mae": round(mae, 4),
            "r2": round(r2, 6),
            "avg_inference_ms": round(avg_inf_ms, 4),
            "model_file": model_filename,
        }

        summary_rows.append(
            {
                "Target": target.upper(),
                "RMSE": f"{rmse:,.2f}",
                "MAE": f"{mae:,.2f}",
                "R2": f"{r2:.6f}",
                "Archivo": model_path.as_posix(),
            }
        )

    metadata = {
        "features": FEATURES,
        "targets": available_targets,
        "skipped_targets": skipped_targets,
        "derived_targets": derived_targets,
        "metrics": metrics,
        "train_case_ids": train_case_ids,
        "test_case_ids": test_case_ids,
        "feature_ranges": feature_ranges,
        "hyperparameters": xgb_params,
        "dataset_path": dataset_path.as_posix(),
        "n_train_rows": int(len(train_df)),
        "n_test_rows": int(len(test_df)),
        "test_size": args.test_size,
        "seed": args.seed,
    }

    metadata_path = models_dir / "proxy_metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    print("\n" + "=" * 78)
    print("                         EVALUATION SUMMARY                           ")
    print("=" * 78)
    print(pd.DataFrame(summary_rows).to_string(index=False))
    print("-" * 78)
    print(f"Metadata saved to: {metadata_path.as_posix()}")
    print("=" * 78)


if __name__ == "__main__":
    main()
