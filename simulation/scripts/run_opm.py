#!/usr/bin/env python3
"""Runner for OPM Flow reservoir simulations using Docker."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import time


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run OPM Flow reservoir simulation using Docker."
    )
    parser.add_argument(
        "--model-dir",
        type=str,
        default="simulation/base_models/spe9",
        help="Path to the base model directory (default: simulation/base_models/spe9)",
    )
    parser.add_argument(
        "--data-file",
        type=str,
        default="SPE9.DATA",
        help="Main simulation deck file (default: SPE9.DATA)",
    )
    parser.add_argument(
        "--run-name",
        type=str,
        default="baseline_spe9",
        help="Unique name for the simulation run (default: baseline_spe9)",
    )
    parser.add_argument(
        "--image",
        type=str,
        default="opmopm/opm-flow",
        help="Docker image for OPM Flow (default: opmopm/opm-flow)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    model_dir = Path(args.model_dir).resolve()
    if not model_dir.exists() or not model_dir.is_dir():
        print(f"[ERROR] Base model directory not found: {model_dir}", file=sys.stderr)
        sys.exit(1)

    input_data_path = model_dir / args.data_file
    if not input_data_path.exists():
        print(
            f"[ERROR] Data file '{args.data_file}' not found in {model_dir}",
            file=sys.stderr,
        )
        sys.exit(1)

    # Prepare run directory under simulation/runs/<run_name>
    runs_dir = Path("simulation/runs").resolve()
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_dir = (runs_dir / args.run_name).resolve()

    print("=" * 60)
    print("           RESERVOIR SIMULATION - OPM FLOW RUNNER           ")
    print("=" * 60)
    print(f"Base model : {model_dir}")
    print(f"Data file  : {args.data_file}")
    print(f"Run name   : {args.run_name}")
    print(f"Run target : {run_dir}")
    print(f"Docker img : {args.image}")
    print("-" * 60)

    # Clean and recreate run directory
    if run_dir.exists():
        print(f"Cleaning existing run directory: {run_dir}...")
        shutil.rmtree(run_dir)

    print(f"Copying base model files to {run_dir}...")
    shutil.copytree(model_dir, run_dir)

    # Form docker run command
    # Using resolved absolute path for volume mount
    abs_run_path_str = str(run_dir)
    docker_cmd = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{abs_run_path_str}:/data",
        args.image,
        "flow",
        f"/data/{args.data_file}",
    ]

    print("\nExecuting Docker command:")
    print(" ".join(docker_cmd))
    print("-" * 60)

    start_time = time.time()
    try:
        process = subprocess.run(docker_cmd, check=False)
        return_code = process.returncode
    except Exception as e:
        elapsed = time.time() - start_time
        print(f"\n[ERROR] Failed to execute Docker command: {e}", file=sys.stderr)
        sys.exit(1)

    elapsed_time = time.time() - start_time

    # Inspect output directory for key generated files
    key_extensions = [".SMSPEC", ".UNSMRY", ".PRT"]

    missing_key_files = []
    for ext in key_extensions:
        matches = list(run_dir.glob(f"*{ext}")) + list(run_dir.glob(f"*{ext.lower()}"))
        if not matches:
            missing_key_files.append(ext)

    generated_files = []
    for item in sorted(run_dir.iterdir()):
        if item.is_file():
            size_kb = item.stat().st_size / 1024.0
            generated_files.append((item.name, size_kb))

    is_success = (return_code == 0) and (len(missing_key_files) == 0)

    print("\n" + "=" * 60)
    print("                     EXECUTION SUMMARY                      ")
    print("=" * 60)
    status_str = "SUCCESS" if is_success else "ERROR"
    print(f"Status           : {status_str}")
    print(f"Return Code      : {return_code}")
    print(f"Elapsed Time     : {elapsed_time:.2f} seconds")
    print(f"Run Directory    : {run_dir}")

    if missing_key_files:
        print(f"Missing Files    : {', '.join(missing_key_files)}")

    print("\nGenerated Files:")
    for fname, size_kb in generated_files:
        print(f"  - {fname:<30} ({size_kb:8.1f} KB)")

    print("=" * 60)

    if not is_success:
        sys.exit(return_code if return_code != 0 else 1)


if __name__ == "__main__":
    main()
