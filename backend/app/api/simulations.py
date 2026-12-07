from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.schemas import (
    DeterministicRequest,
    DeterministicResponse,
    MonteCarloRequest,
    MonteCarloResponse,
    SimulationRunSummary,
)
from app.models.simulation import SimulationRun
from app.services.proxy_service import ProxyModelService
from app.services.uncertainty_service import UncertaintyService

router = APIRouter(prefix="/api/v1/simulations", tags=["Simulación & Proxy IA"])


def _get_proxy_service(request: Request) -> ProxyModelService:
    service = getattr(request.app.state, "proxy_service", None)
    if service is None:
        detail = getattr(
            request.app.state,
            "model_load_error",
            "Los artefactos del Proxy Model no están disponibles en el servidor.",
        )
        raise HTTPException(status_code=503, detail=detail)
    return service


def _get_uncertainty_service(request: Request) -> UncertaintyService:
    service = getattr(request.app.state, "uncertainty_service", None)
    if service is None:
        detail = getattr(
            request.app.state,
            "model_load_error",
            "El servicio Monte Carlo no está disponible porque faltan los artefactos del Proxy Model.",
        )
        raise HTTPException(status_code=503, detail=detail)
    return service


@router.get("/model-info")
def get_model_info(request: Request):
    """Return metadata, metrics, features and trained bounds from proxy_metadata.json."""
    proxy_service = _get_proxy_service(request)
    return proxy_service.metadata


@router.post("/predict", response_model=DeterministicResponse)
def predict_deterministic(payload: DeterministicRequest, request: Request):
    """Predict deterministic production curves in milliseconds using XGBoost Proxy Models."""
    proxy_service = _get_proxy_service(request)
    result = proxy_service.predict_curve(
        inj_rate=payload.inj_rate,
        inj_bhp=payload.inj_bhp,
        prod_bhp=payload.prod_bhp,
        days_grid=payload.days_grid,
    )
    return DeterministicResponse(
        days=result["days"],
        fopt=result["fopt"],
        fwpt=result["fwpt"],
        fpr=result["fpr"],
        elapsed_ms=result["elapsed_ms"],
        warnings=result["warnings"],
    )


@router.post("/monte-carlo", response_model=MonteCarloResponse)
def run_monte_carlo(payload: MonteCarloRequest, request: Request):
    """Run vectorized Monte Carlo uncertainty simulation (P90/P50/P10)."""
    uncertainty_service = _get_uncertainty_service(request)
    result = uncertainty_service.run_monte_carlo(
        inj_rate_mean=payload.inj_rate_mean,
        inj_rate_std=payload.inj_rate_std,
        inj_bhp_mean=payload.inj_bhp_mean,
        inj_bhp_std=payload.inj_bhp_std,
        prod_bhp_mean=payload.prod_bhp_mean,
        prod_bhp_std=payload.prod_bhp_std,
        days_grid=payload.days_grid,
        n_simulations=payload.n_simulations,
        seed=payload.seed,
    )
    return MonteCarloResponse(
        days=result["days"],
        n_simulations=result["n_simulations"],
        elapsed_ms=result["elapsed_ms"],
        fopt=result["fopt"],
        fwpt=result["fwpt"],
        fpr=result["fpr"],
    )


@router.get("/runs", response_model=list[SimulationRunSummary])
def list_simulation_runs(db: Session = Depends(get_db)):
    """List registered numerical simulation runs ordered by newest first."""
    runs = (
        db.query(SimulationRun)
        .order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
        .all()
    )
    return runs
