from sqlalchemy import Column, DateTime, Float, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.core.database import Base


class ObservedProductionHistory(Base):
    __tablename__ = "observed_production_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    dataset_name = Column(String, index=True, nullable=False)
    entity_type = Column(String, nullable=False)  # "FIELD" or "WELL"
    entity_name = Column(String, nullable=False)  # "FIELD" or well name
    days = Column(Float, nullable=False)
    oil_cum = Column(Float, nullable=True)
    oil_rate = Column(Float, nullable=True)
    water_cum = Column(Float, nullable=True)
    pressure = Column(Float, nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class HistoryMatchEvaluation(Base):
    __tablename__ = "history_match_evaluations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    experiment_name = Column(String, index=True, nullable=False)
    iteration = Column(Integer, default=0, nullable=False)
    run_name = Column(String, nullable=False)
    parameters = Column(JSONB, nullable=True)
    total_loss = Column(Float, nullable=False)
    metrics = Column(JSONB, nullable=False)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
