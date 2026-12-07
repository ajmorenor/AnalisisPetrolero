#!/usr/bin/env python3
"""CLI runner for autonomous History Matching optimization."""

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
for candidate in (REPO_ROOT / "backend", Path("/app")):
    if (candidate / "app").is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from app.services.history_matching_agent import HistoryMatchingAgent  # noqa: E402


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run autonomous History Matching optimization for SPE9 PERMX/PERMY multipliers."
    )
    parser.add_argument(
        "--experiment-name",
        type=str,
        default="exp_spe9_auto_01",
        help="Unique experiment identifier (default: exp_spe9_auto_01)",
    )
    parser.add_argument(
        "--init-permx",
        type=float,
        default=0.45,
        help="Initial guess for PERMX multiplier (default: 0.45)",
    )
    parser.add_argument(
        "--init-permy",
        type=float,
        default=0.45,
        help="Initial guess for PERMY multiplier (default: 0.45)",
    )
    parser.add_argument(
        "--max-evals",
        type=int,
        default=15,
        help="Maximum OPM Flow evaluations (default: 15)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    agent = HistoryMatchingAgent()
    summary = agent.optimize(
        experiment_name=args.experiment_name,
        initial_guess=[args.init_permx, args.init_permy],
        bounds=[(0.2, 3.0), (0.2, 3.0)],
        max_evals=args.max_evals,
    )

    print("\n" + "=" * 74)
    print("                  HISTORY MATCHING CONVERGENCE REPORT                 ")
    print("=" * 74)
    print(f"Experiment         : {summary['experiment_name']}")
    print(f"Evaluations        : {summary['total_evaluations']}")
    print(f"Total Time         : {summary['total_elapsed_s']:.2f} s")
    print(f"Initial Loss       : {summary['initial_loss']:.6f}")
    print(f"Best Loss          : {summary['best_loss']:.6f} (Iter {summary['best_iteration']})")
    print(f"Error Reduction    : {summary['error_reduction_pct']:.2f}%")
    print(
        f"Best Multipliers   : PERMX={summary['best_parameters']['mult_permx']:.4f}, "
        f"PERMY={summary['best_parameters']['mult_permy']:.4f}"
    )
    print(f"Convergence CSV    : {summary['convergence_csv']}")
    print("=" * 74)


if __name__ == "__main__":
    main()
