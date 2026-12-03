#!/usr/bin/env python3
"""Parametric SPE9 .DATA generator using Latin Hypercube Sampling (LHS) and Jinja2."""

import argparse
from pathlib import Path
import shutil
import sys

from jinja2 import Environment, FileSystemLoader, StrictUndefined
import pandas as pd
from scipy.stats import qmc


PARAM_BOUNDS = {
    "inj_rate": (2000.0, 8000.0),
    "inj_bhp": (3500.0, 5500.0),
    "prod_bhp": (800.0, 1500.0),
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate parametric OPM Flow simulation decks via Latin Hypercube Sampling."
    )
    parser.add_argument(
        "--n-samples",
        type=int,
        default=20,
        help="Number of LHS samples to generate (default: 20)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducible LHS sampling (default: 42)",
    )
    parser.add_argument(
        "--template",
        type=str,
        default="simulation/base_models/spe9/SPE9.DATA.j2",
        help="Path to the Jinja2 .DATA template (default: simulation/base_models/spe9/SPE9.DATA.j2)",
    )
    parser.add_argument(
        "--base-dir",
        type=str,
        default="simulation/base_models/spe9",
        help="Path to the base model directory containing auxiliary files (default: simulation/base_models/spe9)",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="simulation/runs/lhs_batch",
        help="Output batch directory for generated cases (default: simulation/runs/lhs_batch)",
    )
    parser.add_argument(
        "--manifest",
        type=str,
        default="data/datasets/lhs_design_matrix.csv",
        help="Output CSV path for the LHS design matrix (default: data/datasets/lhs_design_matrix.csv)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    if args.n_samples <= 0:
        print("[ERROR] --n-samples must be a positive integer.", file=sys.stderr)
        sys.exit(1)

    template_path = Path(args.template)
    base_dir = Path(args.base_dir)
    output_dir = Path(args.output_dir)
    manifest_path = Path(args.manifest)

    if not template_path.exists():
        print(f"[ERROR] Template file not found: {template_path}", file=sys.stderr)
        sys.exit(1)
    if not base_dir.exists() or not base_dir.is_dir():
        print(f"[ERROR] Base model directory not found: {base_dir}", file=sys.stderr)
        sys.exit(1)

    # Configure Jinja2 template environment
    env = Environment(
        loader=FileSystemLoader(str(template_path.parent)),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    template = env.get_template(template_path.name)

    # Sample parameters using Latin Hypercube Sampling (d=3)
    sampler = qmc.LatinHypercube(d=3, seed=args.seed)
    unit_samples = sampler.random(n=args.n_samples)

    l_bounds = [
        PARAM_BOUNDS["inj_rate"][0],
        PARAM_BOUNDS["inj_bhp"][0],
        PARAM_BOUNDS["prod_bhp"][0],
    ]
    u_bounds = [
        PARAM_BOUNDS["inj_rate"][1],
        PARAM_BOUNDS["inj_bhp"][1],
        PARAM_BOUNDS["prod_bhp"][1],
    ]
    scaled_samples = qmc.scale(unit_samples, l_bounds, u_bounds)

    # Prepare output directories
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    # Identify auxiliary files to copy (excluding SPE9.DATA and SPE9.DATA.j2)
    excluded_names = {"SPE9.DATA", "SPE9.DATA.j2", template_path.name}
    aux_files = [
        f for f in base_dir.iterdir() if f.is_file() and f.name not in excluded_names
    ]

    records = []
    for idx, sample in enumerate(scaled_samples, start=1):
        case_id = f"case_{idx:03d}"
        run_name = f"lhs_{case_id}"

        inj_rate = round(float(sample[0]), 2)
        inj_bhp = round(float(sample[1]), 2)
        prod_bhp = round(float(sample[2]), 2)

        case_dir = output_dir / case_id
        if case_dir.exists():
            shutil.rmtree(case_dir)
        case_dir.mkdir(parents=True, exist_ok=True)

        # Copy auxiliary files
        for aux_file in aux_files:
            shutil.copy2(aux_file, case_dir / aux_file.name)

        # Render and write SPE9.DATA
        rendered_deck = template.render(
            inj_rate=f"{inj_rate:.2f}",
            inj_bhp=f"{inj_bhp:.2f}",
            prod_bhp=f"{prod_bhp:.2f}",
        )
        data_file_path = case_dir / "SPE9.DATA"
        data_file_path.write_text(rendered_deck, encoding="utf-8")

        records.append(
            {
                "case_id": case_id,
                "run_name": run_name,
                "inj_rate": inj_rate,
                "inj_bhp": inj_bhp,
                "prod_bhp": prod_bhp,
                "data_path": data_file_path.as_posix(),
            }
        )

    df_manifest = pd.DataFrame(records)
    df_manifest.to_csv(manifest_path, index=False)

    print("=" * 72)
    print("             LHS PARAMETRIC CASE GENERATOR - SUMMARY                  ")
    print("=" * 72)
    print(f"Total Cases Generated : {len(df_manifest)}")
    print(f"Random Seed           : {args.seed}")
    print(f"Output Batch Dir      : {output_dir.as_posix()}")
    print(f"Design Matrix CSV     : {manifest_path.as_posix()}")
    print("-" * 72)
    print("First 5 rows of the design matrix:")
    print(df_manifest.head(5).to_string(index=False))
    print("=" * 72)


if __name__ == "__main__":
    main()
