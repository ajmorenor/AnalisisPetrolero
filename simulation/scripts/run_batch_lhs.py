#!/usr/bin/env python3
"""Batch orchestrator to run LHS simulation cases with OPM Flow, load results to PostgreSQL, and build the Proxy Model dataset."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
PRINT_LOCK = threading.Lock()


def log(message: str) -> None:
    with PRINT_LOCK:
        print(message, flush=True)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Execute LHS batch simulations via OPM Flow and build consolidated proxy training dataset."
    )
    parser.add_argument(
        "--manifest",
        type=str,
        default="data/datasets/lhs_design_matrix.csv",
        help="Path to LHS design matrix CSV (default: data/datasets/lhs_design_matrix.csv)",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=2,
        help="Maximum parallel OPM Flow workers (default: 2)",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip OPM Flow run if SPE9.SMSPEC already exists and go straight to extraction",
    )
    parser.add_argument(
        "--output-dataset",
        type=str,
        default="data/datasets/proxy_training_dataset.csv",
        help="Output CSV path for consolidated proxy training dataset (default: data/datasets/proxy_training_dataset.csv)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit to process only the first N cases",
    )
    return parser.parse_args()


def _extract_and_persist_in_process(
    smry_path: Path, run_name: str, parameters: dict, status: str
) -> pd.DataFrame | None:
    """Attempt direct Python import of extract_results (works inside api container or full Python env)."""
    for candidate in (REPO_ROOT, REPO_ROOT / "backend", Path("/app")):
        if (candidate / "app").is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))

    from simulation.scripts.extract_results import (
        load_summary_dataframe,
        persist_to_database,
    )

    if status == "FAILED":
        persist_to_database(
            df=None,
            run_name=run_name,
            model_name="SPE9",
            parameters=parameters,
            status="FAILED",
        )
        return None

    df = load_summary_dataframe(smry_path)
    datasets_dir = REPO_ROOT / "data/datasets"
    datasets_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(datasets_dir / f"{run_name}_summary.csv", index=False)

    persist_to_database(
        df=df,
        run_name=run_name,
        model_name="SPE9",
        parameters=parameters,
        status="SUCCESS",
    )
    return df


def _extract_and_persist_via_container(
    smry_rel_path: str, run_name: str, parameters: dict, status: str
) -> pd.DataFrame | None:
    """Delegate ETL extraction and DB persistence to reservoir_api container."""
    cmd = [
        "docker",
        "exec",
        "reservoir_api",
        "python",
        "simulation/scripts/extract_results.py",
        "--run-name",
        run_name,
        "--smry-path",
        smry_rel_path,
        "--model-name",
        "SPE9",
        "--status",
        status,
        "--parameters",
        json.dumps(parameters),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(
            f"ETL container execution failed (code {res.returncode}):\n{res.stderr or res.stdout}"
        )

    if status == "FAILED":
        return None

    csv_path = REPO_ROOT / "data/datasets" / f"{run_name}_summary.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"Expected summary CSV not found: {csv_path}")
    return pd.read_csv(csv_path)


def extract_and_persist(
    smry_path: Path, run_name: str, parameters: dict, status: str
) -> pd.DataFrame | None:
    """Extract results with ecl2df/resdata and persist to PostgreSQL."""
    try:
        return _extract_and_persist_in_process(smry_path, run_name, parameters, status)
    except ImportError:
        smry_rel = smry_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        return _extract_and_persist_via_container(
            smry_rel, run_name, parameters, status
        )


def process_single_case(row: dict, skip_existing: bool) -> dict:
    case_id = str(row["case_id"])
    run_name = str(row["run_name"])
    inj_rate = float(row["inj_rate"])
    inj_bhp = float(row["inj_bhp"])
    prod_bhp = float(row["prod_bhp"])

    data_path = (REPO_ROOT / str(row["data_path"])).resolve()
    case_dir = data_path.parent
    data_file = data_path.name
    smry_path = case_dir / f"{data_path.stem}.SMSPEC"

    parameters = {
        "inj_rate": inj_rate,
        "inj_bhp": inj_bhp,
        "prod_bhp": prod_bhp,
    }

    case_start = time.time()
    skipped_sim = False

    try:
        if skip_existing and smry_path.exists():
            skipped_sim = True
            log(f"[{case_id}] Found existing {smry_path.name}; skipping OPM Flow simulation.")
        else:
            if not data_path.exists():
                raise FileNotFoundError(f"Input deck not found: {data_path}")

            log(f"[{case_id}] Starting OPM Flow simulation ({run_name})...")
            docker_cmd = [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{str(case_dir)}:/data",
                "opmopm/opm-flow",
                "flow",
                f"/data/{data_file}",
            ]
            sim_proc = subprocess.run(
                docker_cmd, capture_output=True, text=True, check=False
            )
            if sim_proc.returncode != 0:
                tail_err = (sim_proc.stderr or sim_proc.stdout or "")[-800:]
                raise RuntimeError(
                    f"OPM Flow exited with code {sim_proc.returncode}. Output tail:\n{tail_err}"
                )

            if not smry_path.exists():
                raise FileNotFoundError(
                    f"Simulation finished with code 0 but {smry_path.name} was not generated."
                )

        # Extract time series and persist to PostgreSQL
        df_case = extract_and_persist(
            smry_path=smry_path,
            run_name=run_name,
            parameters=parameters,
            status="SUCCESS",
        )

        # Attach design parameters and case identifiers
        df_case["case_id"] = case_id
        df_case["run_name"] = run_name
        df_case["inj_rate"] = inj_rate
        df_case["inj_bhp"] = inj_bhp
        df_case["prod_bhp"] = prod_bhp

        ordered_cols = [
            "case_id",
            "run_name",
            "inj_rate",
            "inj_bhp",
            "prod_bhp",
            "DATE",
            "DAYS",
            "FOPT",
            "FOPR",
            "FWPT",
            "FWPR",
            "FGPT",
            "FPR",
        ]
        available_cols = [c for c in ordered_cols if c in df_case.columns]
        df_case = df_case[available_cols]

        elapsed = time.time() - case_start
        tag = "SKIPPED+EXTRACTED" if skipped_sim else "SUCCESS"
        log(f"[{case_id}] {tag} in {elapsed:.2f}s ({len(df_case)} time steps).")

        return {
            "case_id": case_id,
            "run_name": run_name,
            "status": "SUCCESS",
            "elapsed": elapsed,
            "df": df_case,
            "error": None,
        }

    except Exception as exc:
        elapsed = time.time() - case_start
        log(f"[{case_id}] FAILED after {elapsed:.2f}s: {exc}")
        try:
            extract_and_persist(
                smry_path=smry_path,
                run_name=run_name,
                parameters=parameters,
                status="FAILED",
            )
        except Exception as db_exc:
            log(f"[{case_id}] Warning: could not record FAILED status in DB: {db_exc}")

        return {
            "case_id": case_id,
            "run_name": run_name,
            "status": "FAILED",
            "elapsed": elapsed,
            "df": None,
            "error": str(exc),
        }


def main():
    args = parse_args()
    manifest_path = (REPO_ROOT / args.manifest).resolve() if not Path(args.manifest).is_absolute() else Path(args.manifest)
    output_dataset_path = (REPO_ROOT / args.output_dataset).resolve() if not Path(args.output_dataset).is_absolute() else Path(args.output_dataset)

    if not manifest_path.exists():
        print(f"[ERROR] Design matrix not found: {manifest_path}", file=sys.stderr)
        sys.exit(1)

    df_manifest = pd.read_csv(manifest_path)
    if args.limit is not None:
        df_manifest = df_manifest.head(args.limit)

    cases = df_manifest.to_dict(orient="records")
    total_cases = len(cases)
    if total_cases == 0:
        print("[ERROR] No cases found in design matrix.", file=sys.stderr)
        sys.exit(1)

    print("=" * 72)
    print("         OPM FLOW LHS BATCH ORCHESTRATOR - RESERVOIR AI PLATFORM      ")
    print("=" * 72)
    print(f"Manifest       : {manifest_path}")
    print(f"Cases to run   : {total_cases}")
    print(f"Max workers    : {args.max_workers}")
    print(f"Skip existing  : {args.skip_existing}")
    print(f"Output dataset : {output_dataset_path}")
    print("-" * 72)

    batch_start = time.time()
    results = []

    with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
        futures = {
            executor.submit(process_single_case, row, args.skip_existing): row["case_id"]
            for row in cases
        }
        for future in as_completed(futures):
            results.append(future.result())

    batch_elapsed = time.time() - batch_start

    success_results = [r for r in results if r["status"] == "SUCCESS" and r["df"] is not None]
    failed_results = [r for r in results if r["status"] == "FAILED"]

    dataset_shape = (0, 0)
    if success_results:
        consolidated_df = pd.concat([r["df"] for r in success_results], ignore_index=True)
        sort_cols = [c for c in ("case_id", "DAYS") if c in consolidated_df.columns]
        if sort_cols:
            consolidated_df = consolidated_df.sort_values(sort_cols).reset_index(drop=True)

        output_dataset_path.parent.mkdir(parents=True, exist_ok=True)
        consolidated_df.to_csv(output_dataset_path, index=False)
        dataset_shape = consolidated_df.shape

    print("\n" + "=" * 72)
    print("                        BATCH EXECUTION REPORT                        ")
    print("=" * 72)
    print(f"Total Cases Processed : {total_cases}")
    print(f"Succeeded             : {len(success_results)}")
    print(f"Failed                : {len(failed_results)}")
    print(f"Total Batch Time      : {batch_elapsed:.2f} seconds")
    print(f"Consolidated Dataset  : {output_dataset_path}")
    print(f"Dataset Shape         : {dataset_shape}")
    if failed_results:
        print("\nFailed Cases:")
        for fr in sorted(failed_results, key=lambda x: x["case_id"]):
            print(f"  - {fr['case_id']}: {fr['error']}")
    print("=" * 72)

    if len(success_results) == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
