from sqlalchemy import Column, Date, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base


class SimulationRun(Base):
    __tablename__ = "simulation_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_name = Column(String, unique=True, index=True, nullable=False)
    model_name = Column(String, default="SPE9", nullable=False)
    status = Column(String, default="SUCCESS", nullable=False)
    parameters = Column(JSONB, nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    production_series = relationship(
        "FieldProductionSeries",
        back_populates="simulation_run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class FieldProductionSeries(Base):
    __tablename__ = "field_production_series"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(
        Integer,
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    sim_date = Column(Date, nullable=False)
    days = Column(Float, nullable=True)
    fopt = Column(Float, nullable=True)
    fopr = Column(Float, nullable=True)
    fwpt = Column(Float, nullable=True)
    fwpr = Column(Float, nullable=True)
    fgpt = Column(Float, nullable=True)
    fpr = Column(Float, nullable=True)

    simulation_run = relationship(
        "SimulationRun", back_populates="production_series"
    )
