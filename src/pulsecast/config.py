"""Hospitals, forecast settings, release gate and monitoring thresholds."""
import os

HOSPITALS = {          # id: average daily emergency-department visits
    "H1": 180, "H2": 120, "H3": 260, "H4": 75,
}
HISTORY_START = "2023-01-01"
HISTORY_END = "2025-12-31"
HORIZON = 14                       # days ahead
QUANTILES = (0.1, 0.5, 0.9)        # 80% prediction interval + median

# ---- release gate (rolling-origin backtest) ----
BACKTEST_ORIGINS = 8               # weekly forecast origins in the most recent weeks
MIN_IMPROVEMENT = 0.05             # must beat the best naive baseline's error (MAE) by 5%
COVERAGE_RANGE = (0.65, 0.95)      # share of actuals inside the 80% interval
MAX_HOSPITAL_MAPE = 0.15           # no hospital forecast may be worse than this

# ---- monitoring (forecasts vs actuals, horizons 1-7) ----
MONITOR_DAYS = 14
ALERT_MAPE = 0.15
ALERT_COVERAGE = 0.60
MIN_EVAL_POINTS = 40               # don't judge a hospital on fewer forecast/actual pairs than this
ALERT_BIAS = 0.15                  # actuals systematically above/below forecasts by 15%+

# ---- incoming data quality ----
OUTLIER_FACTOR = 3.0               # actual > 3x or < 1/3 of the recent level -> quarantined

# ---- where things go (local defaults; the cloud job overrides them) ----
ACTUALS = os.getenv("ACTUALS_TABLE", "jsonl:store/actuals.jsonl")
FORECASTS = os.getenv("FORECASTS_TABLE", "jsonl:store/forecasts.jsonl")
QUARANTINE = os.getenv("QUARANTINE_TABLE", "jsonl:store/quarantine.jsonl")
REPORTS_URI = os.getenv("REPORTS_URI", "reports")
MODEL_PATH = os.getenv("MODEL_PATH", "artifacts/model.joblib")
