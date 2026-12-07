from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.history_matching import HistoryMatchEvaluation
from app.models.schemas import (
    HistoryMatchEvaluationItem,
    HistoryMatchExperimentResponse,
)

router = APIRouter(prefix="/api/v1/history-matching", tags=["Cotejo Histórico"])


@router.get(
    "/experiments/{experiment_name}",
    response_model=HistoryMatchExperimentResponse,
)
def get_experiment_convergence(experiment_name: str, db: Session = Depends(get_db)):
    """Return convergence trace and best parameters for a history matching experiment."""
    rows = (
        db.query(HistoryMatchEvaluation)
        .filter(HistoryMatchEvaluation.experiment_name == experiment_name)
        .order_by(HistoryMatchEvaluation.iteration.asc(), HistoryMatchEvaluation.id.asc())
        .all()
    )

    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"Experimento de cotejo histórico '{experiment_name}' no encontrado.",
        )

    initial_loss = float(rows[0].total_loss)
    best_row = min(rows, key=lambda r: float(r.total_loss))
    best_loss = float(best_row.total_loss)
    error_reduction_pct = (
        round(((initial_loss - best_loss) / initial_loss) * 100.0, 2)
        if initial_loss > 0
        else 0.0
    )

    return HistoryMatchExperimentResponse(
        experiment_name=experiment_name,
        total_iterations=len(rows),
        initial_loss=round(initial_loss, 6),
        best_evaluation=HistoryMatchEvaluationItem.model_validate(best_row),
        error_reduction_pct=error_reduction_pct,
        convergence_curve=[
            HistoryMatchEvaluationItem.model_validate(r) for r in rows
        ],
    )
