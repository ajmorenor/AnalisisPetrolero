# Reservoir AI Platform - Registro de Etapas

Este documento mantiene el estado, historial y arquitectura de las 15 etapas de desarrollo de la plataforma.

---

## 📌 Estado General del Proyecto
- **Plataforma:** Reservoir AI Platform (`reservoir-ai-platform`)
- **Etapa actual completada:** **Etapa 3 de 15**
- **Siguiente etapa:** **Etapa 4 de 15**

---

## 🚀 Etapa 1: Scaffolding, Docker (PostgreSQL + pgvector) y FastAPI Base
**Estado:** ✅ Completada y verificada.

### Componentes Creados:
1. **Estructura del Proyecto:**
   - `backend/app/api/`: Módulos de endpoints API.
   - `backend/app/core/`: Configuración (`config.py`) y conexión a BD (`database.py`).
   - `backend/app/models/`: Modelos ORM / Schemas.
   - `backend/app/services/`: Lógica de negocio y servicios.
   - `simulation/`: Carpetas para modelos base (`base_models/`), ejecuciones (`runs/`) y scripts (`scripts/`).
   - `data/`: Ingesta de PDFs (`raw_pdfs/`) y datasets procesados (`datasets/`).

2. **Entorno Docker:**
   - Red dedicada: `reservoir-net`.
   - `db` (`pgvector/pgvector:pg16`): Puerto 5432, volumen `pgdata`, healthcheck con `pg_isready`.
   - `api` (`fastapi` sobre `python:3.11-slim`): Puerto 8000, hot-reload (`--reload`), dependencia `service_healthy`.

3. **Base de Datos y pgvector:**
   - Inicialización automática de la extensión `vector` al arranque de FastAPI (`lifespan`).
   - Driver configurado con SQLAlchemy (`postgresql+psycopg2://...`).
   - Endpoint `GET /health` responde `{"status": "ok", "database": "connected", "pgvector": true}`.

---

## 🚀 Etapa 2: Integración OPM Flow, Caso Base SPE 9 y Primera Simulación Numérica
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Modelo Base SPE 9:**
   - Carpeta: `simulation/base_models/spe9/`
   - Archivos descargados desde el repositorio oficial `OPM/opm-data`:
     - `SPE9.DATA` (Deck principal)
     - `TOPSVALUES.DATA` y `PERMVALUES.DATA` (Archivos incluidos de grilla y permeabilidades)
     - `SPE9.GRDECL`, `SPE9_CP.DATA`, `SPE9_CP_GROUP.DATA`, etc.

2. **Imagen Docker de OPM Flow:**
   - Imagen oficial descargada y verificada: `openporousmedia/opmreleases:latest` (etiquetada localmente como `opmopm/opm-flow:latest`).
   - Versión de OPM Flow: `2026.04`.

3. **Ejecutor Reutilizable (`simulation/scripts/run_opm.py`):**
   - Parámetros CLI con `argparse`: `--model-dir`, `--data-file`, `--run-name`, `--image`.
   - Aislamiento de ejecución: Copia el modelo base a una carpeta limpia en `simulation/runs/<run_name>/` antes de simular para preservar el modelo intacto.
   - Montaje de volumen con rutas absolutas multiplataforma (`pathlib.Path.resolve()`).
   - Comando ejecutado:
     `docker run --rm -v <ruta_absoluta>:/data opmopm/opm-flow flow /data/<data_file>`
   - Detección y verificación de archivos binarios y reportes clave (`.SMSPEC`, `.UNSMRY`, `.PRT`).

4. **Corrida de Prueba (`baseline_spe9`):**
   - Comando ejecutado: `python simulation/scripts/run_opm.py --run-name baseline_spe9`
   - Resultado: **SUCCESS** (Exit code: 0, convergencia total de 90 pasos en 20.71 s).
   - Archivos de salida verificados en `simulation/runs/baseline_spe9/`:
     - `SPE9.SMSPEC` (Resumen de especificación de salida)
     - `SPE9.UNSMRY` (Resultados de resumen no unificados)
     - `SPE9.PRT` (Reporte de impresión de simulación)
     - `SPE9.EGRID`, `SPE9.UNRST`, `SPE9.ESMRY`, `SPE9.DBG`.

---

## 🚀 Etapa 3: Modelo Relacional en PostgreSQL y Script ETL con `ecl2df`
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Dependencias y Volúmenes Docker:**
   - Agregados `ecl2df`, `resdata`, `pandas` y `python-dotenv` a `backend/requirements.txt`.
   - Reconstruido contenedor `api` (`reservoir_api`) con montaje de volúmenes `./simulation:/app/simulation`, `./data:/app/data` y `./.env:/app/.env:ro` en `docker-compose.yml`.

2. **Modelos SQLAlchemy (`backend/app/models/simulation.py`):**
   - `SimulationRun` (`simulation_runs`): `id`, `run_name` (único/indexado), `model_name`, `status`, `parameters` (`JSONB`), `created_at`.
   - `FieldProductionSeries` (`field_production_series`): `id`, `run_id` (`FK` con `ondelete="CASCADE"`), `sim_date`, `days`, `fopt`, `fopr`, `fwpt`, `fwpr`, `fgpt`, `fpr`.
   - Integración en `backend/app/main.py` (`lifespan`) con `Base.metadata.create_all(bind=engine)`.

3. **Script ETL (`simulation/scripts/extract_results.py`):**
   - CLI (`argparse`): `--run-name`, `--smry-path`, `--model-name`.
   - Lectura de `.SMSPEC`/`.UNSMRY` usando `ecl2df.summary.df` (con `EclSum`/`EclFiles`) y fallback seguro a `resdata.summary.Summary`.
   - Extracción tolerante a columnas faltantes (`None` si no existen en `.SMSPEC`).
   - Respaldo tabular exportado a `data/datasets/<run_name>_summary.csv`.
   - Carga idempotente (upsert en `simulation_runs` + inserción en lote con `bulk_insert_mappings` en `field_production_series`).

4. **Verificación en PostgreSQL (`baseline_spe9`):**
   - Ejecución dentro de `api`: `docker compose exec api python simulation/scripts/extract_results.py --run-name baseline_spe9`
   - Total de registros insertados: **93** (`2015-01-02` a `2017-06-19`).
   - Confirmada idempotencia en re-ejecución y verificación directa vía `psql`.
