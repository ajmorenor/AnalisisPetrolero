import json
from pathlib import Path
import shutil
import subprocess
import time

from jinja2 import Environment, FileSystemLoader, StrictUndefined
import pandas as pd
from scipy.optimize import minimize


class HistoryMatchingAgent:
    """Autonomous optimization agent tuning PERMX/PERMY multipliers against observed history."""

    def __init__(
        self,
        observed_csv: str = "data/datasets/observed_history_spe9.csv",
        base_dir: str = "simulation/base_models/spe9",
        template_name: str = "SPE9_HM.DATA.j2",
        runs_root: str = "simulation/runs/hm_experiments",
    ):
        self.repo_root = Path(__file__).resolve().parents[3]
        self.observed_csv = self._resolve_path(observed_csv)
        self.base_dir = self._resolve_path(base_dir)
        self.template_name = template_name
        self.runs_root = self._resolve_path(runs_root)

        if not self.observed_csv.exists():
            raise FileNotFoundError(f"Observed history CSV not found: {self.observed_csv}")
        if not (self.base_dir / self.template_name).exists():
            raise FileNotFoundError(
                f"History matching template not found: {self.base_dir / self.template_name}"
            )

        self._env = Environment(
            loader=FileSystemLoader(str(self.base_dir)),
            undefined=StrictUndefined,
            keep_trailing_newline=True,
        )
        self._template = self._env.get_template(self.template_name)

        excluded = {"SPE9.DATA", "SPE9.DATA.j2", "SPE9_HM.DATA.j2", self.template_name}
        self._aux_files = [
            f for f in self.base_dir.iterdir() if f.is_file() and f.name not in excluded
        ]

        # Per-optimization state
        self._experiment_name: str = ""
        self._max_evals: int = 15
        self._bounds: list[tuple[float, float]] = [(0.2, 3.0), (0.2, 3.0)]
        self._eval_count: int = 0
        self._history: list[dict] = []

    def _resolve_path(self, path_str: str | Path) -> Path:
        p = Path(path_str)
        if p.is_absolute():
            return p
        candidate = self.repo_root / p
        if candidate.exists() or p.parts[0] in ("simulation", "data", "backend"):
            return candidate
        return p.resolve()

    def _clear_experiment_db(self, experiment_name: str) -> None:
        try:
            from app.core.database import SessionLocal
            from app.models.history_matching import HistoryMatchEvaluation

            with SessionLocal() as session:
                session.query(HistoryMatchEvaluation).filter(
                    HistoryMatchEvaluation.experiment_name == experiment_name
                ).delete(synchronize_session=False)
                session.commit()
        except ImportError:
            script = (
                "from app.core.database import SessionLocal; "
                "from app.models.history_matching import HistoryMatchEvaluation; "
                f"s = SessionLocal(); "
                f"s.query(HistoryMatchEvaluation).filter(HistoryMatchEvaluation.experiment_name == {experiment_name!r}).delete(synchronize_session=False); "
                "s.commit(); s.close()"
            )
            res = subprocess.run(
                ["docker", "exec", "reservoir_api", "python", "-c", script],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                print(
                    f"[WARN] Could not clear prior DB evaluations: {res.stderr or res.stdout}",
                    flush=True,
                )

    def _evaluate_and_persist(
        self,
        smry_path: Path,
        experiment_name: str,
        iteration: int,
        run_name: str,
        parameters: dict,
        sim_failed: bool = False,
        error_msg: str | None = None,
    ) -> tuple[float, dict]:
        """Evaluate simulation via HistoryMatchingService and persist to history_match_evaluations."""
        try:
            from app.core.database import SessionLocal
            from app.models.history_matching import HistoryMatchEvaluation
            from app.services.history_matching_service import HistoryMatchingService

            if sim_failed:
                total_loss = 1e6
                metrics = {"error": error_msg or "OPM Flow simulation failed"}
            else:
                hm_service = HistoryMatchingService(observed_csv=self.observed_csv)
                eval_res = hm_service.evaluate_simulation(smry_path=smry_path)
                total_loss = float(eval_res["total_loss"])
                metrics = eval_res["metrics_by_variable"]

            with SessionLocal() as session:
                session.add(
                    HistoryMatchEvaluation(
                        experiment_name=experiment_name,
                        iteration=iteration,
                        run_name=run_name,
                        parameters=parameters,
                        total_loss=total_loss,
                        metrics=metrics,
                    )
                )
                session.commit()
            return total_loss, metrics

        except ImportError:
            # Delegate evaluation & DB persistence to reservoir_api container
            obs_rel = self.observed_csv.resolve().relative_to(self.repo_root.resolve()).as_posix()
            smry_rel = smry_path.resolve().relative_to(self.repo_root.resolve()).as_posix()
            payload = {
                "observed_csv": obs_rel,
                "smry_path": smry_rel,
                "experiment_name": experiment_name,
                "iteration": iteration,
                "run_name": run_name,
                "parameters": parameters,
                "sim_failed": sim_failed,
                "error_msg": error_msg,
            }
            script = "\n".join(
                [
                    "import json, sys",
                    "from app.core.database import SessionLocal",
                    "from app.models.history_matching import HistoryMatchEvaluation",
                    "from app.services.history_matching_service import HistoryMatchingService",
                    "p = json.loads(sys.argv[1])",
                    "if p['sim_failed']:",
                    "    total_loss = 1e6",
                    "    metrics = {'error': p['error_msg'] or 'OPM Flow simulation failed'}",
                    "else:",
                    "    res = HistoryMatchingService(observed_csv=p['observed_csv']).evaluate_simulation(p['smry_path'])",
                    "    total_loss = float(res['total_loss'])",
                    "    metrics = res['metrics_by_variable']",
                    "with SessionLocal() as s:",
                    "    s.add(HistoryMatchEvaluation(experiment_name=p['experiment_name'], iteration=p['iteration'], run_name=p['run_name'], parameters=p['parameters'], total_loss=total_loss, metrics=metrics))",
                    "    s.commit()",
                    "print(json.dumps({'total_loss': total_loss, 'metrics': metrics}))",
                ]
            )
            proc = subprocess.run(
                [
                    "docker",
                    "exec",
                    "reservoir_api",
                    "python",
                    "-c",
                    script,
                    json.dumps(payload),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Container evaluation failed (code {proc.returncode}):\n{proc.stderr or proc.stdout}"
                )
            out = json.loads(proc.stdout.strip().splitlines()[-1])
            return float(out["total_loss"]), out["metrics"]

    def _objective(self, x) -> float:
        if self._eval_count >= self._max_evals:
            return 1e6

        self._eval_count += 1
        iter_num = self._eval_count

        mult_permx = round(
            max(self._bounds[0][0], min(self._bounds[0][1], float(x[0]))), 4
        )
        mult_permy = round(
            max(self._bounds[1][0], min(self._bounds[1][1], float(x[1]))), 4
        )
        parameters = {"mult_permx": mult_permx, "mult_permy": mult_permy}

        run_name = f"{self._experiment_name}_iter_{iter_num:03d}"
        iter_dir = (self.runs_root / self._experiment_name / f"iter_{iter_num:03d}").resolve()
        if iter_dir.exists():
            shutil.rmtree(iter_dir)
        iter_dir.mkdir(parents=True, exist_ok=True)

        for aux_file in self._aux_files:
            shutil.copy2(aux_file, iter_dir / aux_file.name)

        rendered_deck = self._template.render(
            mult_permx=f"{mult_permx:.4f}",
            mult_permy=f"{mult_permy:.4f}",
        )
        (iter_dir / "SPE9.DATA").write_text(rendered_deck, encoding="utf-8")

        t0 = time.time()
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{str(iter_dir)}:/data",
            "opmopm/opm-flow",
            "flow",
            "/data/SPE9.DATA",
        ]
        proc = subprocess.run(docker_cmd, capture_output=True, text=True, check=False)
        elapsed_s = time.time() - t0

        smry_path = iter_dir / "SPE9.SMSPEC"
        sim_failed = (proc.returncode != 0) or (not smry_path.exists())
        err_msg = None
        if sim_failed:
            tail = (proc.stderr or proc.stdout or "")[-500:]
            err_msg = f"Exit code {proc.returncode}: {tail}"

        total_loss, _ = self._evaluate_and_persist(
            smry_path=smry_path,
            experiment_name=self._experiment_name,
            iteration=iter_num,
            run_name=run_name,
            parameters=parameters,
            sim_failed=sim_failed,
            error_msg=err_msg,
        )

        self._history.append(
            {
                "iteration": iter_num,
                "run_name": run_name,
                "mult_permx": mult_permx,
                "mult_permy": mult_permy,
                "total_loss": total_loss,
                "elapsed_s": round(elapsed_s, 2),
            }
        )

        print(
            f"[Iter {iter_num:02d}] PERMX={mult_permx:.4f} | PERMY={mult_permy:.4f} | "
            f"Loss={total_loss:.4f} | Tiempo={elapsed_s:.1f}s",
            flush=True,
        )
        return float(total_loss)

    def optimize(
        self,
        experiment_name: str,
        initial_guess: list[float] | None = None,
        bounds: list[tuple[float, float]] | None = None,
        max_evals: int = 15,
    ) -> dict:
        """Run iterative Powell optimization to match PERMX/PERMY against observed history."""
        if initial_guess is None:
            initial_guess = [0.45, 0.45]
        if bounds is None:
            bounds = [(0.2, 3.0), (0.2, 3.0)]

        self._experiment_name = experiment_name
        self._max_evals = int(max_evals)
        self._bounds = bounds
        self._eval_count = 0
        self._history = []

        self._clear_experiment_db(experiment_name)

        print("=" * 74)
        print("       AUTONOMOUS HISTORY MATCHING AGENT - POWELL OPTIMIZATION        ")
        print("=" * 74)
        print(f"Experiment     : {experiment_name}")
        print(f"Initial Guess  : PERMX={initial_guess[0]:.4f}, PERMY={initial_guess[1]:.4f}")
        print(f"Bounds         : {bounds}")
        print(f"Max Evals      : {max_evals}")
        print("-" * 74)

        opt_start = time.time()
        minimize(
            self._objective,
            x0=initial_guess,
            method="Powell",
            bounds=bounds,
            options={"maxfev": max_evals, "xtol": 1e-2, "ftol": 1e-2},
        )
        total_elapsed_s = time.time() - opt_start

        if not self._history:
            raise RuntimeError("No evaluations were recorded during optimization.")

        df_hist = pd.DataFrame(self._history)
        conv_csv = self.repo_root / "data/datasets" / f"hm_convergence_{experiment_name}.csv"
        conv_csv.parent.mkdir(parents=True, exist_ok=True)
        df_hist.to_csv(conv_csv, index=False)

        initial_loss = float(df_hist.iloc[0]["total_loss"])
        best_idx = df_hist["total_loss"].idxmin()
        best_row = df_hist.loc[best_idx]
        best_loss = float(best_row["total_loss"])
        error_reduction_pct = (
            ((initial_loss - best_loss) / initial_loss) * 100.0
            if initial_loss > 0
            else 0.0
        )

        return {
            "experiment_name": experiment_name,
            "total_evaluations": int(len(df_hist)),
            "total_elapsed_s": round(total_elapsed_s, 2),
            "initial_loss": round(initial_loss, 6),
            "best_loss": round(best_loss, 6),
            "best_iteration": int(best_row["iteration"]),
            "best_parameters": {
                "mult_permx": float(best_row["mult_permx"]),
                "mult_permy": float(best_row["mult_permy"]),
            },
            "error_reduction_pct": round(error_reduction_pct, 2),
            "convergence_csv": conv_csv.relative_to(self.repo_root).as_posix(),
            "history": self._history,
        }
