from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import Base, engine, get_db
from app.models import simulation  # noqa: F401


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure pgvector extension is created and database tables exist on startup
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Reservoir AI Platform API", lifespan=lifespan)


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    try:
        # Check database connectivity
        db.execute(text("SELECT 1"))

        # Verify pgvector extension installation
        result = db.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'vector';")
        ).scalar()
        pgvector_installed = bool(result)

        return {
            "status": "ok",
            "database": "connected",
            "pgvector": pgvector_installed,
        }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={"status": "error", "database": "disconnected", "error": str(e)},
        )
