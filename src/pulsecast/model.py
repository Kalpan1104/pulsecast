"""Quantile models, naive baselines, metrics and the rolling-origin backtest."""
import platform
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import HistGradientBoostingRegressor

from pulsecast import config as C
from pulsecast.features import FEATURES

SEED = 3


def fit(rows):
    """One gradient-boosted model per quantile, predicting visits relative to the recent level."""
    y = rows["target"] / rows["level28"]
    models = {}
    for q in C.QUANTILES:
        m = HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=300, learning_rate=0.05,
                                          max_leaf_nodes=15, min_samples_leaf=40, random_state=SEED)
        models[q] = m.fit(rows[FEATURES], y)
    return {"models": models, "sklearn_version": sklearn.__version__, "python_version": platform.python_version(),
            "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def predict(bundle, rows):
    out = {}
    for q, m in bundle["models"].items():
        out[q] = np.maximum(m.predict(rows[FEATURES]) * rows["level28"].to_numpy(), 0)
    lo, mid, hi = (out[q] for q in C.QUANTILES)
    lo, hi = np.minimum(lo, mid), np.maximum(hi, mid)             # keep intervals ordered
    s = bundle.get("interval_scale", 1.0)                         # conformal calibration (see calibrate)
    lo, hi = np.maximum(mid - s * (mid - lo), 0), mid + s * (hi - mid)
    return pd.DataFrame({"p10": lo, "p50": mid, "p90": hi}, index=rows.index)


def calibrate(predictions, target=0.80):
    """
    Split-conformal widening: the smallest factor on the interval half-widths that makes the held-out
    backtest intervals cover `target` of actuals. Quantile models usually come out a little too narrow.
    """
    for s in np.arange(1.0, 2.01, 0.02):
        lo = predictions["p50"] - s * (predictions["p50"] - predictions["p10"])
        hi = predictions["p50"] + s * (predictions["p90"] - predictions["p50"])
        if ((predictions["target"] >= lo) & (predictions["target"] <= hi)).mean() >= target:
            return round(float(s), 2)
    return 2.0


def metrics(actual, p50, p10=None, p90=None):
    actual, p50 = np.asarray(actual, float), np.asarray(p50, float)
    out = {"n": len(actual),
           "mae": round(float(np.mean(np.abs(actual - p50))), 2),
           "mape": round(float(np.mean(np.abs(actual - p50) / np.maximum(actual, 1))), 4),
           "bias": round(float(np.mean((actual - p50) / np.maximum(actual, 1))), 4)}
    if p10 is not None:
        inside = (actual >= np.asarray(p10)) & (actual <= np.asarray(p90))
        out["coverage_80"] = round(float(inside.mean()), 4)
    return out


def backtest(rows, n_origins=C.BACKTEST_ORIGINS):
    """
    Rolling-origin evaluation: for each of the last `n_origins` weekly origins, train only on rows whose
    target was already known at that origin, then forecast the next 14 days. Compared with two naive
    baselines a planner would otherwise use.
    """
    last_origin = rows["origin_date"].max() - pd.Timedelta(days=C.HORIZON - 1)
    origins = [last_origin - pd.Timedelta(weeks=k) for k in range(n_origins)][::-1]
    preds = []
    for o in origins:
        train = rows[rows["target_date"] <= o]
        test = rows[rows["origin_date"] == o]
        p = predict(fit(train), test)
        preds.append(pd.concat([test[["hospital", "horizon", "target", "seasonal_naive", "dow4_mean"]], p], axis=1))
    res = pd.concat(preds)
    model = metrics(res["target"], res["p50"], res["p10"], res["p90"])
    baselines = {"seasonal_naive": metrics(res["target"], res["seasonal_naive"]),
                 "same_weekday_4w_mean": metrics(res["target"], res["dow4_mean"])}
    per_hospital = {h: metrics(g["target"], g["p50"], g["p10"], g["p90"]) for h, g in res.groupby("hospital")}
    return {"origins": [o.date().isoformat() for o in origins], "model": model, "baselines": baselines,
            "per_hospital": per_hospital, "predictions": res}
