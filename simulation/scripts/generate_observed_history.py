#!/usr/bin/env python3
"""Generate noisy synthetic observed field/well history from a reference .SMSPEC and persist to PostgreSQL."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

SCRIPT_PATH = Path(__file__).resolve()
REPO_ROOT = SCRIPT_PATH.parents[2]
for candidate in (REPO_ROOT, REPO_ROOT / "backend", Path("/app")):
    if (candidate / "app").is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))


def _delegate_to_container() -> int:
    """Delegate execution to reservoir_api container when ecl2df/sqlalchemy are absent on host."""
    normalized_args = [arg.replace("\\", "/") for arg in sys.argv[1:]]
    cmd = [
        "docker",
        "exec",
        "reservoir_api",
        "python",
        "simulation/scripts/generate_observed_history.py",
        *normalized_args,
    ]
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


try:
    from dotenv import load_dotenv
    import ecl2df.summary  # noqa: F401
    import numpy as np
    import pandas as pd
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base
    from app.models.history_matching import ObservedProductionHistory
    from app.services.history_matching_service import extract_simulation_entities
except ImportError:
    if Path("/app").exists() and os.getcwd() == "/app":
        raise
    sys.exit(_delegate_to_container())


def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate observed production history with Gaussian noise and ingest to PostgreSQL."
    )
    parser.add_argument(
        "--smry-path",
        type=str,
        default="simulation/runs/baseline_spe9/SPE9.SMSPEC",
        help="Path to reference .SMSPEC file (default: simulation/runs/baseline_spe9/SPE9.SMSPEC)",
    )
    parser.add_argument(
        "--dataset-name",
        type=str,
        default="spe9_observed_v1",
        help="Dataset identifier in PostgreSQL (default: spe9_observed_v1)",
    )
    parser.add_argument(
        "--noise-std",
        type=float,
        default=0.02,
        help="Relative Gaussian noise standard deviation (default: 0.02 for +-2%%)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducible noise (default: 42)",
    )
    parser.add_argument(
        "--output-csv",
        type=str,
        default="data/datasets/observed_history_spe9.csv",
        help="Output CSV path (default: data/datasets/observed_history_spe9.csv)",
    )
    return parser.parse_args()


def get_database_url() -> str:
    for env_path in (REPO_ROOT / ".env", Path(".env"), Path("/app/.env")):
        if env_path.exists():
            load_dotenv(env_path)
            break

    user = os.getenv("POSTGRES_USER", "postgres")
    password = os.getenv("POSTGRES_PASSWORD", "postgres")
    db = os.getenv("POSTGRES_DB", "reservoir_db")
    host = os.getenv("POSTGRES_HOST", "db")
    port = os.getenv("POSTGRES_PORT", "5432")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


def apply_proportional_noise(
    df: pd.DataFrame, noise_std: float, seed: int
) -> pd.DataFrame:
    """Apply proportional Gaussian noise val * (1 + N(0, noise_std)) >= 0, keeping day 0 untouched."""
    rng = np.random.default_rng(seed)
    noisy_df = df.copy()
    mask_nonzero_day = noisy_df["days"] > 0.0

    for col in ("oil_cum", "oil_rate", "water_cum", "pressure"):
        valid = mask_nonzero_day & noisy_df[col].notna()
        if valid.any() and noise_std > 0:
            vals = noisy_df.loc[valid, col].to_numpy(dtype=float)
            multipliers = 1.0 + rng.normal(loc=0.0, scale=noise_std, size=len(vals))
            noisy_df.loc[valid, col] = np.maximum(0.0, vals * multipliers)

    return noisy_df


def _to_float_or_none(val):
    if val is None or pd.isna(val):
        return None
    return float(val)


def main():
    args = parse_args()
    smry_path = Path(args.smry_path)

    raw_df = extract_simulation_entities(smry_path=smry_path, top_n_wells=3)
    observed_df = apply_proportional_noise(
        raw_df, noise_std=args.noise_std, seed=args.seed
    )
    observed_df.insert(0, "dataset_name", args.dataset_name)

    output_csv = Path(args.output_csv)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    observed_df.to_csv(output_csv, index=False)

    # Persist idempotently in PostgreSQL
    engine = create_engine(get_database_url(), echo=False)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    records = [
        {
            "dataset_name": args.dataset_name,
            "entity_type": str(row["entity_type"]),
            "entity_name": str(row["entity_name"]),
            "days": float(row["days"]),
            "oil_cum": _to_float_or_none(row["oil_cum"]),
            "oil_rate": _to_float_or_none(row["oil_rate"]),
            "water_cum": _to_float_or_none(row["water_cum"]),
            "pressure": _to_float_or_none(row["pressure"]),
        }
        for _, row in observed_df.iterrows()
    ]

    with SessionLocal() as session:
        session.query(ObservedProductionHistory).filter(
            ObservedProductionHistory.dataset_name == args.dataset_name
        ).delete(synchronize_session=False)
        session.bulk_insert_mappings(ObservedProductionHistory, records)
        session.commit()

    wells = sorted(
        observed_df[observed_df["entity_type"] == "WELL"]["entity_name"]
        .unique()
        .tolist()
    )

    print("=" * 72)
    print("          OBSERVED HISTORY GENERATOR & INGESTION SUMMARY              ")
    print("=" * 72)
    print(f"Dataset Name   : {args.dataset_name}")
    print(f"Source SMSPEC  : {smry_path}")
    print(f"Noise Std      : {args.noise_std * 100:.1f}%")
    print(f"Entities       : FIELD + {len(wells)} wells {wells}")
    print(f"Rows Persisted : {len(records)}")
    print(f"Exported CSV   : {output_csv.as_posix()}")
    print("=" * 72)


if __name__ == "__main__":
    main()
