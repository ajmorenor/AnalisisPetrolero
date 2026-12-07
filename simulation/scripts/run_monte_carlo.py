#!/usr/bin/env python3
"""Run vectorized Monte Carlo uncertainty analysis (P10/P50/P90) using the Proxy Model."""

import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
for candidate in (REPO_ROOT / "backend", Path("/app")):
    if (candidate / "app").is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from app.services.proxy_service import ProxyModelService  # noqa: E402
from app.services.uncertainty_service import UncertaintyService  # noqa: E402


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run vectorized Monte Carlo simulation for P10/P50/P90 curves."
    )
    parser.add_argument(
        "--n-simulations",
        type=int,
        default=1000,
        help="Number of Monte Carlo realizations (default: 1000)",
    )
    parser.add_argument("--inj-rate", type=float, default=5000.0, help="Mean injection rate (STB/d)")
    parser.add_argument("--inj-rate-std", type=float, default=800.0, help="Std dev of injection rate")
    parser.add_argument("--inj-bhp", type=float, default=4500.0, help="Mean injection BHP (psi)")
    parser.add_argument("--inj-bhp-std", type=float, default=300.0, help="Std dev of injection BHP")
    parser.add_argument("--prod-bhp", type=float, default=1100.0, help="Mean producer BHP (psi)")
    parser.add_argument("--prod-bhp-std", type=float, default=150.0, help="Std dev of producer BHP")
    parser.add_argument("--seed", type=int, default=42, help="Random seed (default: 42)")
    parser.add_argument(
        "--output",
        type=str,
        default="data/datasets/monte_carlo_p10_p50_p90.csv",
        help="Output CSV path (default: data/datasets/monte_carlo_p10_p50_p90.csv)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    days_grid = [float(d) for d in range(0, 901, 30)]

    proxy_service = ProxyModelService(models_dir="data/models")
    uncertainty_service = UncertaintyService(proxy_service=proxy_service)

    mc_result = uncertainty_service.run_monte_carlo(
        inj_rate_mean=args.inj_rate,
        inj_rate_std=args.inj_rate_std,
        inj_bhp_mean=args.inj_bhp,
        inj_bhp_std=args.inj_bhp_std,
        prod_bhp_mean=args.prod_bhp,
        prod_bhp_std=args.prod_bhp_std,
        days_grid=days_grid,
        n_simulations=args.n_simulations,
        seed=args.seed,
    )

    n_rows = len(days_grid)
    export_data: dict[str, list] = {"days": mc_result["days"]}
    for target in ("fopt", "fwpt", "fpr"):
        target_dict = mc_result.get(target)
        for pct in ("p90", "p50", "p10"):
            col_name = f"{target}_{pct}"
            if target_dict is not None:
                export_data[col_name] = target_dict[pct]
            else:
                export_data[col_name] = [np.nan] * n_rows

    df_out = pd.DataFrame(export_data)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    df_out.to_csv(output_path, index=False)

    # Validate SPE-PRMS monotonicity P90 <= P50 <= P10 across all timesteps for FOPT
    monotonic_ok = bool(
        (df_out["fopt_p90"] <= df_out["fopt_p50"]).all()
        and (df_out["fopt_p50"] <= df_out["fopt_p10"]).all()
    )

    final_row = df_out.iloc[-1]

    print("=" * 72)
    print("             MONTE CARLO UNCERTAINTY ENGINE - SUMMARY                 ")
    print("=" * 72)
    print(f"Simulations      : {mc_result['n_simulations']}")
    print(f"Time Grid Points : {len(days_grid)} (0 to 900 days, step 30d)")
    print(f"Elapsed Time     : {mc_result['elapsed_ms']:.3f} ms")
    print(f"Output CSV       : {output_path.as_posix()}")
    print(f"FOPT P90<=P50<=P10 (all steps) : {monotonic_ok}")
    print("-" * 72)
    print(f"Final Day ({int(final_row['days'])} days) Summary:")
    print(
        f"  FOPT (STB) -> P90: {final_row['fopt_p90']:,.2f} <= "
        f"P50: {final_row['fopt_p50']:,.2f} <= "
        f"P10: {final_row['fopt_p10']:,.2f}"
    )
    if not pd.isna(final_row["fwpt_p50"]):
        print(
            f"  FWPT (STB) -> P90: {final_row['fwpt_p90']:,.2f} <= "
            f"P50: {final_row['fwpt_p50']:,.2f} <= "
            f"P10: {final_row['fwpt_p10']:,.2f}"
        )
    if pd.isna(final_row["fpr_p50"]):
        print("  FPR (psia) -> N/A (modelo proxy_fpr no disponible)")
    else:
        print(
            f"  FPR (psia) -> P90: {final_row['fpr_p90']:,.2f} <= "
            f"P50: {final_row['fpr_p50']:,.2f} <= "
            f"P10: {final_row['fpr_p10']:,.2f}"
        )
    print("=" * 72)

    if not monotonic_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
