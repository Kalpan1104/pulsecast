# One image = code + a model that passed the backtest gate. Built by GitHub Actions on every change
# and every week (retraining with the newest actuals exported from BigQuery into data/actuals.csv).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY pyproject.toml .
COPY src ./src
RUN pip install --no-deps .

ARG MODEL_VERSION=dev
ARG GIT_SHA=unknown
ENV MODEL_VERSION=${MODEL_VERSION} GIT_SHA=${GIT_SHA} MODEL_PATH=/app/artifacts/model.joblib
COPY data ./data
# Train + backtest gate during the build: a model that fails the gate makes the build fail.
RUN python -m pulsecast.train --actuals data/actuals.csv --out /app/artifacts

RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app
CMD ["python", "-m", "pulsecast.pipeline"]
