#!/usr/bin/env python3
"""CLI tool to evaluate and compare multiple simulation runs against observed production history."""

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
        "simulation/scripts/evaluate_history_match.py",
        *normalized_args,
    ]
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


try:
    from dotenv import load_dotenv
    import ecl2df.summary  # noqa: F401
    import pandas as pd
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base
    from app.models.history_matching import HistoryMatchEvaluation
    from app.models.simulation import SimulationRun
    from app.services.history_matching_service import HistoryMatchingService
except ImportError:
    if Path("/app").exists() and os.getcwd() == "/app":
        raise
    sys.exit(_delegate_to_container())


def parse_args():
    parser = argparse.ArgumentParser(
        description="Evaluate one or more simulation .SMSPEC files against observed history."
    )
    parser.add_argument(
        "--observed-csv",
        type=str,
        default="data/datasets/observed_history_spe9.csv",
        help="Path to observed history CSV (default: data/datasets/observed_history_spe9.csv)",
    )
    parser.add_argument(
        "--sim-paths",
        nargs="+",
        required=True,
        help="List of .SMSPEC paths to evaluate",
    )
    parser.add_argument(
        "--experiment-name",
        type=str,
        default="spe9_baseline_comparison",
        help="Experiment identifier in history_match_evaluations (default: spe9_baseline_comparison)",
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


def infer_run_name(smry_path: Path) -> str:
    parent_name = smry_path.parent.name
    if parent_name.startswith("case_"):
        return f"lhs_{parent_name}"
    return parent_name


def main():
    args = parse_args()

    hm_service = HistoryMatchingService(observed_csv=args.observed_csv)
    engine = create_engine(get_database_url(), echo=False)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    table_rows = []

    with SessionLocal() as session:
        # Clear prior evaluations for the same experiment_name for idempotency
        session.query(HistoryMatchEvaluation).filter(
            HistoryMatchEvaluation.experiment_name == args.experiment_name
        ).delete(synchronize_session=False)

        for idx, sim_path_str in enumerate(args.sim_paths):
            sim_path = Path(sim_path_str)
            run_name = infer_run_name(sim_path)

            eval_res = hm_service.evaluate_simulation(smry_path=sim_path)
            metrics = eval_res["metrics_by_variable"]

            sim_run = (
                session.query(SimulationRun)
                .filter(SimulationRun.run_name == run_name)
                .first()
            )
            params = sim_run.parameters if sim_run else None

            record = HistoryMatchEvaluation(
                experiment_name=args.experiment_name,
                iteration=idx,
                run_name=run_name,
                parameters=params,
                total_loss=eval_res["total_loss"],
                metrics=metrics,
            )
            session.add(record)

            def _fmt_nrmse(key: str) -> str:
                if key in metrics:
                    return f"{metrics[key]['nrmse']:.6f}"
                return "N/A"

            table_rows.append(
                {
                    "Run": run_name,
                    "Total Loss": f"{eval_res['total_loss']:.6f}",
                    "NRMSE FOPT": _fmt_nrmse("oil_cum"),
                    "NRMSE FWPT": _fmt_nrmse("water_cum"),
                    "NRMSE FPR": _fmt_nrmse("pressure"),
                }
            )

        session.commit()

    print("=" * 74)
    print("               HISTORY MATCHING COMPARATIVE EVALUATION                ")
    print("=" * 74)
    print(f"Experiment : {args.experiment_name}")
    print(f"Observed   : {args.observed_csv}")
    print("-" * 74)
    print(pd.DataFrame(table_rows).to_string(index=False))
    print("=" * 74)


if __name__ == "__main__":
    main()
