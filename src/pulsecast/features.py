"""
Features for "forecast day t+h, standing at day t" (a global direct model for all hospitals and horizons).

Everything is computed only from values on or before the origin t, so training rows never peek at the
future. Targets are expressed relative to the hospital's recent level (last 28 days), which makes one
model work for small and large hospitals and lets forecasts follow level shifts quickly.
"""
import numpy as np
import pandas as pd

from pulsecast import config as C
from pulsecast.data import HOLIDAYS

FEATURES = ["horizon", "dow", "doy_sin", "doy_cos", "holiday", "ratio_7", "ratio_dow4", "ratio_last_year",
            "ratio_trend", "log_level"]
MIN_HISTORY = 371          # need a year (+ a week) of history for last-year features


def to_matrix(df):
    """Long table -> (dates, {hospital: np.array of visits}) with a complete daily index."""
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df["visits"] = pd.to_numeric(df["visits"], errors="coerce")      # empty frames can arrive as object dtype
    wide = df.pivot_table(index="date", columns="hospital", values="visits", aggfunc="last")
    wide = wide.reindex(pd.date_range(wide.index.min(), wide.index.max(), freq="D")).interpolate(limit_direction="both")
    return wide.index, {h: wide[h].to_numpy(dtype=float) for h in wide.columns}


def _calendar(dates):
    doy = dates.dayofyear.to_numpy()
    return {
        "dow": dates.dayofweek.to_numpy(),
        "doy_sin": np.sin(2 * np.pi * doy / 365.25),
        "doy_cos": np.cos(2 * np.pi * doy / 365.25),
        "holiday": np.array([(d.month, d.day) in HOLIDAYS for d in dates], dtype=float),
    }


def _rows_for(values, dates, origins, h):
    """Feature rows for target = origin + h, using only values[: origin + 1]."""
    o = np.asarray(origins)
    csum = np.concatenate([[0.0], np.cumsum(values)])
    level28 = (csum[o + 1] - csum[o - 27]) / 28
    mean7 = (csum[o + 1] - csum[o - 6]) / 7
    mean7_prev = (csum[o - 27] - csum[o - 34]) / 7
    m = -(-h // 7)                                             # ceil(h / 7): same weekday, on or before origin
    dow4 = np.mean([values[o + h - 7 * (m + k)] for k in range(4)], axis=0)
    last_year = values[o + h - 364]
    target_dates = dates[o + h]
    cal = _calendar(target_dates)
    return {
        "horizon": np.full(len(o), h, dtype=float), **cal,
        "ratio_7": mean7 / level28, "ratio_dow4": dow4 / level28, "ratio_last_year": last_year / level28,
        "ratio_trend": mean7 / np.maximum(mean7_prev, 1.0),
        "log_level": np.log(level28),          # small hospitals are relatively noisier: lets intervals widen
        "level28": level28, "seasonal_naive": values[o + h - 7 * m], "dow4_mean": dow4,
        "target_date": target_dates, "origin_idx": o,
    }


def training_rows(df):
    """All (hospital, origin, horizon) rows whose target is known, for training and backtesting."""
    dates, mats = to_matrix(df)
    frames = []
    for hosp, values in mats.items():
        n = len(values)
        for h in range(1, C.HORIZON + 1):
            origins = np.arange(MIN_HISTORY, n - h)
            if len(origins) == 0:
                continue
            f = _rows_for(values, dates, origins, h)
            f["target"] = values[origins + h]
            f["hospital"] = hosp
            frames.append(pd.DataFrame(f))
    out = pd.concat(frames, ignore_index=True)
    out["origin_date"] = dates[out["origin_idx"].to_numpy()]
    return out


def forecast_rows(df):
    """Rows to forecast the next HORIZON days after the last date in `df`."""
    dates, mats = to_matrix(df)
    future = pd.date_range(dates[-1] + pd.Timedelta(days=1), periods=C.HORIZON, freq="D")
    all_dates = dates.append(future)
    frames = []
    for hosp, values in mats.items():
        padded = np.concatenate([values, np.full(C.HORIZON, np.nan)])
        origin = len(values) - 1
        for h in range(1, C.HORIZON + 1):
            f = _rows_for(padded, all_dates, [origin], h)
            f["hospital"] = hosp
            frames.append(pd.DataFrame(f))
    out = pd.concat(frames, ignore_index=True)
    out["origin_date"] = dates[-1]
    return out


def as_iso(d):
    """Always YYYY-MM-DD (a pandas Timestamp is also a `date`, but its isoformat() includes a time)."""
    return pd.Timestamp(d).date().isoformat()
