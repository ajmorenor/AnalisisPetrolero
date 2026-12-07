from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.history_matching import router as history_matching_router
from app.api.simulations import router as simulations_router
from app.core.config import settings
from app.core.database import Base, engine, get_db
from app.models import history_matching, simulation  # noqa: F401
from app.services.proxy_service import ProxyModelService
from app.services.uncertainty_service import UncertaintyService


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure pgvector extension is created and database tables exist on startup
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
    Base.metadata.create_all(bind=engine)

    # Preload ProxyModelService and UncertaintyService once in app.state
    try:
        proxy_service = ProxyModelService(models_dir=settings.MODELS_DIR)
        uncertainty_service = UncertaintyService(proxy_service=proxy_service)
        app.state.proxy_service = proxy_service
        app.state.uncertainty_service = uncertainty_service
        app.state.model_load_error = None
    except Exception as exc:
        app.state.proxy_service = None
        app.state.uncertainty_service = None
        app.state.model_load_error = (
            f"Proxy Model no disponible ({settings.MODELS_DIR}): {exc}"
        )

    yield


app = FastAPI(title="Reservoir AI Platform API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
        "*",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(simulations_router)
app.include_router(history_matching_router)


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
            "proxy_loaded": getattr(app.state, "proxy_service", None) is not None,
        }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={"status": "error", "database": "disconnected", "error": str(e)},
        )
