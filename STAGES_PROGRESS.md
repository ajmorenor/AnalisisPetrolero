# Reservoir AI Platform - Registro de Etapas

Este documento mantiene el estado, historial y arquitectura de las 15 etapas de desarrollo de la plataforma.

---

## 📌 Estado General del Proyecto
- **Plataforma:** Reservoir AI Platform (`reservoir-ai-platform`)
- **Etapa actual completada:** **Etapa 10 de 15**
- **Siguiente etapa:** **Etapa 11 de 15**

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

---

## 🚀 Etapa 4: Generador Paramétrico con LHS y Jinja2
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Dependencias Actualizadas:**
   - Agregados `scipy` y `jinja2` en `backend/requirements.txt` (e instalados en entorno local Python).

2. **Plantilla Parametrizada (`simulation/base_models/spe9/SPE9.DATA.j2`):**
   - Creada a partir de `SPE9.DATA` manteniendo intacto el archivo original y la sintaxis Eclipse/OPM.
   - Variables Jinja2 inyectadas en el bloque `SCHEDULE`:
     - `WCONINJE`: `{{ inj_rate }}` (STB/día) y `{{ inj_bhp }}` (psi).
     - `WCONPROD` (en los 3 bloques del schedule): `{{ prod_bhp }}` (psi).

3. **Generador LHS (`simulation/scripts/generate_lhs_cases.py`):**
   - CLI (`argparse`): `--n-samples` (default 20), `--seed` (default 42), `--template`, `--base-dir`, `--output-dir`, `--manifest`.
   - Muestreo estratificado con `scipy.stats.qmc.LatinHypercube(d=3, seed=seed)` y `qmc.scale`:
     - `inj_rate`: `[2000.0, 8000.0]`
     - `inj_bhp`: `[3500.0, 5500.0]`
     - `prod_bhp`: `[800.0, 1500.0]`
   - Genera carpetas `simulation/runs/lhs_batch/case_001/`... con archivos auxiliares copiados y `SPE9.DATA` renderizado a 2 decimales.
   - Exporta matriz de diseño a `data/datasets/lhs_design_matrix.csv` (`case_id, run_name, inj_rate, inj_bhp, prod_bhp, data_path`).

4. **Validación (`--n-samples 10 --seed 42`):**
   - Se generaron 10 casos en `simulation/runs/lhs_batch/` y el manifiesto `data/datasets/lhs_design_matrix.csv`.
   - Verificado con `difflib` entre `case_001/SPE9.DATA` y `case_002/SPE9.DATA`: únicamente cambiaron los valores numéricos de `WCONINJE` y `WCONPROD`.

---

## 🚀 Etapa 5: Orquestador de Simulaciones en Lote y Dataset para Proxy Model
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Extensión de `simulation/scripts/extract_results.py`:**
   - Agregados `--parameters` (JSON string para `JSONB`) y `--status` (`SUCCESS` / `FAILED`) para persistencia completa de corridas paramétricas y registro aislado de fallos.

2. **Orquestador en Lote (`simulation/scripts/run_batch_lhs.py`):**
   - CLI (`argparse`): `--manifest`, `--max-workers`, `--skip-existing`, `--output-dataset`, `--limit`.
   - Ejecución paralela con `ThreadPoolExecutor` sobre los casos de `lhs_design_matrix.csv` usando contenedores `opmopm/opm-flow`.
   - Manejo de errores aislado por caso (`SUCCESS` / `FAILED`) y medición individual de tiempo.
   - Extracción automática (`ecl2df`/`resdata`) + persistencia idempotente en `simulation_runs` (con `parameters` JSONB) y `field_production_series`.
   - Consolidación de todas las series exitosas con sus variables de entrada (`case_id`, `run_name`, `inj_rate`, `inj_bhp`, `prod_bhp`) en `data/datasets/proxy_training_dataset.csv` ordenado por `case_id, DAYS`.

3. **Ejecución y Verificación (Lote de 10 casos LHS):**
   - Comando: `python simulation/scripts/run_batch_lhs.py --max-workers 2 --skip-existing`
   - Resultado: **10/10 exitosos, 0 fallidos** en **172.30 segundos**.
   - Dataset generado: `data/datasets/proxy_training_dataset.csv` con dimensiones **(941, 13)** y 10 casos únicos (`case_001` a `case_010`, 92–97 pasos por caso).
   - Verificado en PostgreSQL (`simulation_runs` y `field_production_series`): los 10 casos `lhs_case_001`..`lhs_case_010` registrados con `status = 'SUCCESS'` y sus parámetros en `JSONB`.

---

## 🚀 Etapa 6: Entrenamiento, Evaluación y Servicio del Proxy Model (XGBoost)
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Dependencias y Carpeta de Modelos:**
   - Agregados `xgboost` y `scikit-learn` a `backend/requirements.txt` e instalados en el entorno Python activo.
   - Creada la carpeta `data/models/` con `.gitkeep`.

2. **Pipeline de Entrenamiento (`simulation/scripts/train_proxy_model.py`):**
   - CLI (`argparse`): `--dataset`, `--models-dir`, `--test-size`, `--seed`.
   - Validación de features (`days`, `inj_rate`, `inj_bhp`, `prod_bhp`) y derivación automática de acumulados (`fopt` desde `fopr * dt` y `fwpt` desde `fwpr * dt`) cuando no vienen exportados en el `.SMSPEC`; `fpr` omitido de forma controlada por ser NaN en SPE 9.
   - División sin *data leakage* mediante `GroupShuffleSplit` agrupado por `case_id` (`Train`: 8 casos / 752 filas, `Test`: `case_002`, `case_009` / 189 filas).
   - Entrenamiento de `XGBRegressor` (`n_estimators=300`, `learning_rate=0.05`, `max_depth=5`, `subsample=0.8`).
   - Artefactos exportados:
     - `data/models/proxy_fopt.json` — RMSE: `99,464.21`, MAE: `67,750.75`, $R^2$: `0.999770`.
     - `data/models/proxy_fwpt.json` — RMSE: `1,251.33`, MAE: `834.83`, $R^2$: `0.996452`.
     - `data/models/proxy_metadata.json` — Features, targets, métricas, splits, rangos min/max e hiperparámetros.

3. **Servicio de Inferencia (`backend/app/services/proxy_service.py`):**
   - Implementada la clase `ProxyModelService` con carga de artefactos JSON y método `predict_curve(inj_rate, inj_bhp, prod_bhp, days_grid)`.
   - Verificación en escenario intermedio (`inj_rate=5000`, `inj_bhp=4500`, `prod_bhp=1100`, `days=[0, 100, 300, 600, 900]`):
     - `fopt`: `[4031.39, 3503901.5, 10177631.0, 17248862.0, 22435852.0]`
     - `fwpt`: `[156.61, 5276.76, 18238.54, 40143.79, 78326.5]`
     - Tiempo total de inferencia: **7.862 ms**.

---

## 🚀 Etapa 7: Motor Probabilístico Monte Carlo (P10 / P50 / P90)
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Servicio de Incertidumbre (`backend/app/services/uncertainty_service.py`):**
   - Implementada la clase `UncertaintyService` con el método vectorizado `run_monte_carlo(...)`.
   - Muestreo normal con `numpy.random.default_rng(seed).normal(...)` y acotado (`np.clip`) con los rangos `min`/`max` de `data/models/proxy_metadata.json`.
   - Inferencia vectorizada en un único batch de tamaño `(n_simulations * len(days_grid), 4)` por target (sin bucles `for` por simulación).
   - Cálculo de percentiles bajo convención petrolera SPE-PRMS (`p90` = percentil 10, `p50` = percentil 50, `p10` = percentil 90) y `mean`.

2. **Script CLI (`simulation/scripts/run_monte_carlo.py`):**
   - Grilla temporal de 0 a 900 días cada 30 días (31 puntos).
   - Exportación de resultados a `data/datasets/monte_carlo_p10_p50_p90.csv`.

3. **Ejecución y Validación (`--n-simulations 1000`):**
   - Tiempo total de cómputo: **127.018 ms** (< 500 ms).
   - Verificado `fopt_p90 <= fopt_p50 <= fopt_p10` en todos los 31 pasos de tiempo.
   - Resumen al día 900:
     - `FOPT` (STB): `P90 = 21,517,796.00` $\le$ `P50 = 22,401,278.00` $\le$ `P10 = 22,641,324.00`
     - `FWPT` (STB): `P90 = 64,672.88` $\le$ `P50 = 77,469.24` $\le$ `P10 = 82,634.52`

---

## 🚀 Etapa 8: Capa API REST en FastAPI (Proxy IA, Monte Carlo y PostgreSQL)
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Configuración y Volúmenes (`backend/app/core/config.py`, `docker-compose.yml`):**
   - Agregada variable `MODELS_DIR=data/models` en `Settings` (`.env` / `.env.example`) e inyectada en `ProxyModelService`.
   - Volumen `./data:/app/data` verificado en el contenedor `api`.
   - Añadido acotado no negativo (`>= 0.0`) a predicciones acumuladas (`fopt`, `fwpt`) y detección de advertencias fuera de rango en `ProxyModelService` y `UncertaintyService`.

2. **Esquemas Pydantic (`backend/app/models/schemas.py`):**
   - Implementados `DeterministicRequest`, `DeterministicResponse`, `MonteCarloRequest`, `PercentileCurves`, `MonteCarloResponse` y `SimulationRunSummary` (`from_attributes=True`) con validaciones estrictas de dominio.

3. **Router REST (`backend/app/api/simulations.py`) e Integración (`backend/app/main.py`):**
   - Precarga única de `ProxyModelService` y `UncertaintyService` en `app.state` dentro del `lifespan` de FastAPI.
   - Configurado `CORSMiddleware` para integraciones web locales.
   - Endpoints bajo `/api/v1/simulations`:
     - `GET /model-info`: Metadatos, métricas y rangos entrenados (HTTP 503 si no existen modelos).
     - `POST /predict`: Inferencia determinista con avisos de rango (`warnings`).
     - `POST /monte-carlo`: Bandas probabilísticas P90/P50/P10 y media.
     - `GET /runs`: Consulta de corridas en PostgreSQL ordenadas por `created_at` descendente.

4. **Validación en Vivo (`docker compose up -d --build api`):**
   - `GET /health` -> HTTP 200 (`proxy_loaded: true`)
   - `GET /api/v1/simulations/model-info` -> HTTP 200 (`31.06 ms`)
   - `GET /api/v1/simulations/runs` -> HTTP 200 (`18.57 ms`, 11 corridas)
   - `POST /api/v1/simulations/predict` -> HTTP 200 (`23.52 ms`, inferencia `13.234 ms`)
   - `POST /api/v1/simulations/monte-carlo` -> HTTP 200 (`70.62 ms`, motor `62.989 ms` para 1,000 simulaciones)

---

## 🚀 Etapa 9: Ingesta de Historia Observada y Función Objetivo de Cotejo Histórico
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Modelos SQLAlchemy (`backend/app/models/history_matching.py`):**
   - `ObservedProductionHistory` (`observed_production_history`): series históricas normalizadas para `FIELD` y `WELL`.
   - `HistoryMatchEvaluation` (`history_match_evaluations`): registro de evaluaciones, parámetros (`JSONB`), `total_loss` y desglose `metrics` (`JSONB`).
   - Registrados en `backend/app/main.py` para creación automática en `Base.metadata.create_all`.

2. **Generador e Ingestor de Historia Observada (`simulation/scripts/generate_observed_history.py`):**
   - Lee `.SMSPEC` con `ecl2df`/`resdata`, extrae nivel `FIELD` y detecta automáticamente los 3 pozos productores clave (`PRODU14`, `PRODU7`, `PRODU8`).
   - Integra acumulados (`oil_cum`, `water_cum`) y toma `BPR:1,1,1` como referencia de presión cuando `FOPT`/`FWPT`/`FPR` no están en el `.SMSPEC` base.
   - Aplica ruido gaussiano proporcional ($\pm 2\%$, día 0 sin ruido), exporta `data/datasets/observed_history_spe9.csv` y persiste idempotente **372 filas** en PostgreSQL (`spe9_observed_v1`).

3. **Servicio de Función Objetivo (`backend/app/services/history_matching_service.py`):**
   - `HistoryMatchingService`: alineación temporal mediante `numpy.interp`, métricas `RMSE`, `MAE`, `NRMSE` y `R²` por variable y pérdida ponderada `total_loss` (`0.5·NRMSE_oil_cum + 0.3·NRMSE_water_cum + 0.2·NRMSE_pressure`).

4. **Validación Comparativa (`simulation/scripts/evaluate_history_match.py`):**
   - `baseline_spe9`: `Total Loss = 0.048978` (`NRMSE FOPT = 0.029414`, `NRMSE FWPT = 0.035365`, `NRMSE FPR = 0.118308`).
   - `lhs_case_001`: `Total Loss = 0.197569` (`NRMSE FOPT = 0.106586`, `NRMSE FWPT = 0.346667`, `NRMSE FPR = 0.201380`).

---

## 🚀 Etapa 10: Agente Optimizador Autónomo de Cotejo Histórico (Powell + OPM Flow)
**Estado:** ✅ Completada y verificada.

### Componentes y Acciones Realizadas:
1. **Plantilla Parametrizada (`simulation/base_models/spe9/SPE9_HM.DATA.j2`):**
   - Bloque `MULTIPLY` insertado al final de `GRID` con dimensiones exactas (`1 24 1 25 1 15`) para escalar `PERMX` (`{{ mult_permx }}`) y `PERMY` (`{{ mult_permy }}`).
   - Validada sintaxis mediante `--enable-dry-run=true` en OPM Flow.

2. **Agente Optimizador (`backend/app/services/history_matching_agent.py`) y CLI (`simulation/scripts/run_history_matching.py`):**
   - Implementada la clase `HistoryMatchingAgent` con `scipy.optimize.minimize(..., method="Powell")` y control estricto de presupuesto (`max_evals`).
   - Aislamiento de cada iteración en `simulation/runs/hm_experiments/<experiment_name>/iter_NNN/`, manejo de fallos (`1e6`), evaluación con `HistoryMatchingService` y persistencia automática en `history_match_evaluations`.

3. **Trazabilidad API (`backend/app/api/history_matching.py`):**
   - Registrado router `/api/v1/history-matching` en `backend/app/main.py` con `GET /experiments/{experiment_name}`.

4. **Ejecución Autónoma y Validación (`exp_spe9_auto_01`):**
   - 15 evaluaciones ejecutadas en `417.54 s` desde `initial_guess = [0.45, 0.45]`.
   - **Pérdida inicial:** `0.489519` (Iter 1) $\rightarrow$ **Mejor pérdida:** `0.088789` (Iter 14).
   - **Reducción de error:** **`81.86%`** (`mult_permx = 1.5736`, `mult_permy = 0.4525`, $R^2_{\text{FOPT}} = 0.998842$).
   - Exportado historial en `data/datasets/hm_convergence_exp_spe9_auto_01.csv` y verificada consulta vía `GET /api/v1/history-matching/experiments/exp_spe9_auto_01`.
