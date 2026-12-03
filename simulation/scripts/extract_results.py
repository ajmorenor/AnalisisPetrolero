#!/usr/bin/env python3
"""ETL script to extract OPM Flow summary curves and persist them to PostgreSQL."""

import argparse
import json
import os
from pathlib import Path
import sys

from dotenv import load_dotenv
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Ensure backend `app` package is importable whether running inside container (/app)
# or from the repository root on the host.
SCRIPT_PATH = Path(__file__).resolve()
REPO_ROOT = SCRIPT_PATH.parents[2]
for candidate in (REPO_ROOT, REPO_ROOT / "backend", Path("/app")):
    if (candidate / "app").is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from app.core.database import Base  # noqa: E402
from app.models.simulation import FieldProductionSeries, SimulationRun  # noqa: E402


TARGET_COLUMNS = ["FOPT", "FOPR", "FWPT", "FWPR", "FGPT", "FPR"]


def parse_args():
    parser = argparse.ArgumentParser(
        description="Extract OPM Flow summary results and load them into PostgreSQL."
    )
    parser.add_argument(
        "--run-name",
        type=str,
        default="baseline_spe9",
        help="Unique simulation run name (default: baseline_spe9)",
    )
    parser.add_argument(
        "--smry-path",
        type=str,
        default="simulation/runs/baseline_spe9/SPE9.SMSPEC",
        help="Path to the .SMSPEC summary file (default: simulation/runs/baseline_spe9/SPE9.SMSPEC)",
    )
    parser.add_argument(
        "--model-name",
        type=str,
        default="SPE9",
        help="Reservoir model name (default: SPE9)",
    )
    parser.add_argument(
        "--parameters",
        type=str,
        default=None,
        help="Optional JSON string with run parameters (e.g. '{\"inj_rate\": 5000}')",
    )
    parser.add_argument(
        "--status",
        type=str,
        default="SUCCESS",
        choices=["SUCCESS", "FAILED"],
        help="Simulation status to record (default: SUCCESS)",
    )
    return parser.parse_args()


def load_summary_dataframe(smry_path: Path) -> pd.DataFrame:
    """Read summary data via ecl2df.summary.df with fallback to resdata.summary.Summary."""
    if not smry_path.exists():
        raise FileNotFoundError(f"Summary file not found: {smry_path}")

    days_series = None
    df = pd.DataFrame()

    # 1) Primary method: ecl2df.summary.df
    try:
        from ecl.summary import EclSum
        import ecl2df.summary

        eclsum = EclSum(str(smry_path))
        df = ecl2df.summary.df(eclsum)
        if not df.empty:
            days_series = list(eclsum.days) if len(eclsum.days) == len(df) else None
    except Exception as exc:
        print(f"[WARN] ecl2df via EclSum failed ({exc}); trying EclFiles/resdata fallback...")
        df = pd.DataFrame()

    # Fallback attempt with EclFiles if .DATA is adjacent
    if df.empty:
        try:
            from ecl2df.eclfiles import EclFiles
            import ecl2df.summary

            data_candidate = smry_path.with_suffix(".DATA")
            if data_candidate.exists():
                eclfiles = EclFiles(str(data_candidate))
                df = ecl2df.summary.df(eclfiles)
        except Exception as exc:
            print(f"[WARN] ecl2df via EclFiles failed ({exc}); falling back to resdata...")
            df = pd.DataFrame()

    # 2) Fallback method: resdata.summary.Summary
    if df.empty:
        from resdata.summary import Summary

        summary = Summary(str(smry_path))
        data = {"DATE": pd.to_datetime(summary.dates), "DAYS": list(summary.days)}
        available_keys = set(summary.keys())
        for col in ["YEARS"] + TARGET_COLUMNS:
            if col in available_keys:
                data[col] = summary.numpy_vector(col)
        df = pd.DataFrame(data)
    else:
        df = df.reset_index()
        if "DATE" not in df.columns and "index" in df.columns:
            df = df.rename(columns={"index": "DATE"})
        df["DATE"] = pd.to_datetime(df["DATE"])

    # Normalize DAYS column safely
    if "DAYS" not in df.columns:
        if days_series is not None:
            df["DAYS"] = days_series
        elif "YEARS" in df.columns:
            df["DAYS"] = df["YEARS"] * 365.25
        else:
            df["DAYS"] = None

    # Build clean output DataFrame keeping DATE, DAYS, optional YEARS, and target columns
    ordered_cols = ["DATE", "DAYS"]
    if "YEARS" in df.columns:
        ordered_cols.append("YEARS")

    for col in TARGET_COLUMNS:
        if col not in df.columns:
            df[col] = None
        ordered_cols.append(col)

    return df[ordered_cols].copy()


def _to_float_or_none(value):
    if value is None or pd.isna(value):
        return None
    return float(value)


def get_database_url() -> str:
    # Load .env from repo root or current working directory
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


def persist_to_database(
    df: pd.DataFrame | None,
    run_name: str,
    model_name: str,
    parameters: dict | None = None,
    status: str = "SUCCESS",
) -> tuple[int, int]:
    """Upsert simulation_runs and bulk-insert field_production_series."""
    db_url = get_database_url()
    engine = create_engine(db_url, echo=False)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    records = []
    if df is not None and not df.empty:
        for _, row in df.iterrows():
            sim_date = pd.Timestamp(row["DATE"]).date()
            records.append(
                {
                    "sim_date": sim_date,
                    "days": _to_float_or_none(row.get("DAYS")),
                    "fopt": _to_float_or_none(row.get("FOPT")),
                    "fopr": _to_float_or_none(row.get("FOPR")),
                    "fwpt": _to_float_or_none(row.get("FWPT")),
                    "fwpr": _to_float_or_none(row.get("FWPR")),
                    "fgpt": _to_float_or_none(row.get("FGPT")),
                    "fpr": _to_float_or_none(row.get("FPR")),
                }
            )

    with SessionLocal() as session:
        existing_run = (
            session.query(SimulationRun)
            .filter(SimulationRun.run_name == run_name)
            .first()
        )
        if existing_run:
            existing_run.model_name = model_name
            existing_run.status = status
            if parameters is not None:
                existing_run.parameters = parameters
            session.query(FieldProductionSeries).filter(
                FieldProductionSeries.run_id == existing_run.id
            ).delete(synchronize_session=False)
            session.flush()
            run_id = existing_run.id
        else:
            new_run = SimulationRun(
                run_name=run_name,
                model_name=model_name,
                status=status,
                parameters=parameters,
            )
            session.add(new_run)
            session.flush()
            run_id = new_run.id

        if records:
            for rec in records:
                rec["run_id"] = run_id
            session.bulk_insert_mappings(FieldProductionSeries, records)

        session.commit()

    return run_id, len(records)


def main():
    args = parse_args()
    smry_path = Path(args.smry_path)
    parameters = json.loads(args.parameters) if args.parameters else None

    print("=" * 60)
    print("         RESERVOIR SIMULATION - ETL RESULTS LOADER          ")
    print("=" * 60)
    print(f"Run Name   : {args.run_name}")
    print(f"Model Name : {args.model_name}")
    print(f"Status     : {args.status}")
    print(f"SMSPEC     : {smry_path}")
    print("-" * 60)

    if args.status == "FAILED":
        run_id, total_inserted = persist_to_database(
            df=None,
            run_name=args.run_name,
            model_name=args.model_name,
            parameters=parameters,
            status="FAILED",
        )
        print(f"Recorded FAILED run in DB (Simulation Run ID: {run_id}).")
        return

    df = load_summary_dataframe(smry_path)

    # Export CSV backup
    datasets_dir = Path("data/datasets")
    datasets_dir.mkdir(parents=True, exist_ok=True)
    csv_path = datasets_dir / f"{args.run_name}_summary.csv"
    df.to_csv(csv_path, index=False)
    print(f"CSV backup exported to: {csv_path}")

    # Persist in PostgreSQL
    run_id, total_inserted = persist_to_database(
        df=df,
        run_name=args.run_name,
        model_name=args.model_name,
        parameters=parameters,
        status=args.status,
    )

    min_date = pd.Timestamp(df["DATE"].min()).date() if not df.empty else None
    max_date = pd.Timestamp(df["DATE"].max()).date() if not df.empty else None

    fopt_series = df["FOPT"].dropna() if "FOPT" in df.columns else pd.Series(dtype=float)
    fwpt_series = df["FWPT"].dropna() if "FWPT" in df.columns else pd.Series(dtype=float)
    final_fopt = f"{float(fopt_series.iloc[-1]):,.2f}" if not fopt_series.empty else "N/A (no presente en .SMSPEC)"
    final_fwpt = f"{float(fwpt_series.iloc[-1]):,.2f}" if not fwpt_series.empty else "N/A (no presente en .SMSPEC)"

    print("\n" + "=" * 60)
    print("                        ETL SUMMARY                         ")
    print("=" * 60)
    print(f"Simulation Run ID  : {run_id}")
    print(f"Records Inserted   : {total_inserted}")
    print(f"Date Range         : {min_date} -> {max_date}")
    print(f"Final FOPT         : {final_fopt}")
    print(f"Final FWPT         : {final_fwpt}")
    print("=" * 60)


if __name__ == "__main__":
    main()
