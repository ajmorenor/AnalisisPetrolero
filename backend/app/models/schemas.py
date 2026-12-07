from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_days_grid(values: list[float]) -> list[float]:
    if not values:
        raise ValueError("days_grid cannot be empty.")
    if any(v < 0 for v in values):
        raise ValueError("days_grid cannot contain negative values.")
    return [float(v) for v in values]


class DeterministicRequest(BaseModel):
    inj_rate: float = Field(..., gt=0, description="Water injection rate (STB/day)")
    inj_bhp: float = Field(..., gt=0, description="Maximum injection BHP (psia)")
    prod_bhp: float = Field(..., gt=0, description="Minimum producer BHP (psia)")
    days_grid: list[float] = Field(
        default_factory=lambda: [0.0, 100.0, 200.0, 300.0, 450.0, 600.0, 750.0, 900.0],
        description="Simulation time points in days",
    )

    @field_validator("days_grid")
    @classmethod
    def check_days_grid(cls, v: list[float]) -> list[float]:
        return _validate_days_grid(v)


class DeterministicResponse(BaseModel):
    days: list[float]
    fopt: list[float] | None = None
    fwpt: list[float] | None = None
    fpr: list[float] | None = None
    elapsed_ms: float
    warnings: list[str] = Field(default_factory=list)


class MonteCarloRequest(BaseModel):
    inj_rate_mean: float = Field(..., gt=0)
    inj_rate_std: float = Field(..., ge=0)
    inj_bhp_mean: float = Field(..., gt=0)
    inj_bhp_std: float = Field(..., ge=0)
    prod_bhp_mean: float = Field(..., gt=0)
    prod_bhp_std: float = Field(..., ge=0)
    days_grid: list[float] = Field(
        default_factory=lambda: [float(d) for d in range(0, 901, 30)],
        description="Simulation time points in days (default: 0 to 900 every 30 days)",
    )
    n_simulations: int = Field(default=1000, ge=100, le=10000)
    seed: int = 42

    @field_validator("days_grid")
    @classmethod
    def check_days_grid(cls, v: list[float]) -> list[float]:
        return _validate_days_grid(v)


class PercentileCurves(BaseModel):
    p90: list[float]
    p50: list[float]
    p10: list[float]
    mean: list[float]


class MonteCarloResponse(BaseModel):
    days: list[float]
    n_simulations: int
    elapsed_ms: float
    fopt: PercentileCurves | None = None
    fwpt: PercentileCurves | None = None
    fpr: PercentileCurves | None = None


class SimulationRunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_name: str
    model_name: str
    status: str
    parameters: dict[str, Any] | None = None
    created_at: datetime


class HistoryMatchEvaluationItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    experiment_name: str
    iteration: int
    run_name: str
    parameters: dict[str, Any] | None = None
    total_loss: float
    metrics: dict[str, Any]
    created_at: datetime


class HistoryMatchExperimentResponse(BaseModel):
    experiment_name: str
    total_iterations: int
    initial_loss: float
    best_evaluation: HistoryMatchEvaluationItem
    error_reduction_pct: float
    convergence_curve: list[HistoryMatchEvaluationItem]
