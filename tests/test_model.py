import numpy as np
import pandas as pd

from pulsecast import config as C
from pulsecast.features import as_iso, forecast_rows, training_rows
from pulsecast.model import backtest, calibrate, metrics, predict
from pulsecast.train import gate


def test_features_never_use_the_future(hist):
    """Changing values after the origin must not change the features computed at that origin."""
    cut = hist[hist["date"] <= "2025-06-30"]
    future_changed = pd.concat([cut, hist[hist["date"] > "2025-06-30"].assign(visits=999)])
    a = training_rows(cut)
    b = training_rows(future_changed)
    origin = pd.Timestamp("2025-06-15")
    cols = ["ratio_7", "ratio_dow4", "ratio_last_year", "level28"]
    fa = a[a["origin_date"] == origin].sort_values(["hospital", "horizon"])[cols].to_numpy()
    fb = b[b["origin_date"] == origin].sort_values(["hospital", "horizon"])[cols].to_numpy()
    assert np.allclose(fa, fb)


def test_forecast_rows_cover_every_hospital_and_horizon(hist):
    f = forecast_rows(hist)
    assert len(f) == len(C.HOSPITALS) * C.HORIZON
    assert as_iso(f["target_date"].min()) == "2026-01-01" and as_iso(f["target_date"].max()) == "2026-01-14"


def test_predictions_are_ordered_and_positive(bundle, hist):
    p = predict(bundle, forecast_rows(hist))
    assert (p["p10"] <= p["p50"]).all() and (p["p50"] <= p["p90"]).all() and (p["p10"] >= 0).all()


def test_model_beats_naive_baselines_in_backtest(rows):
    bt = backtest(rows, n_origins=3)
    best = min(b["mae"] for b in bt["baselines"].values())
    assert bt["model"]["mae"] < best
    assert 0.5 < bt["model"]["coverage_80"] <= 1.0


def test_calibration_widens_too_narrow_intervals():
    rng = np.random.default_rng(0)
    target = rng.normal(100, 10, 2000)
    narrow = pd.DataFrame({"target": target, "p50": 100.0, "p10": 95.0, "p90": 105.0})
    assert calibrate(narrow) > 1.5
    wide = pd.DataFrame({"target": target, "p50": 100.0, "p10": 60.0, "p90": 140.0})
    assert calibrate(wide) == 1.0


def test_metrics():
    m = metrics([100, 200], [110, 180], [90, 150], [120, 190])
    assert m["mae"] == 15.0 and m["coverage_80"] == 0.5 and round(m["bias"], 3) == 0.0


def _bt(model_mae, coverage, worst):
    return {"model": {"mae": model_mae, "coverage_80": coverage},
            "baselines": {"seasonal_naive": {"mae": 20.0}, "same_weekday_4w_mean": {"mae": 18.0}},
            "per_hospital": {"H1": {"mape": 0.08}, "H2": {"mape": worst}}}


def test_release_gate():
    assert all(c["passed"] for c in gate(_bt(15.0, 0.78, 0.10)))
    results = {c["id"]: c["passed"] for c in gate(_bt(17.5, 0.50, 0.20))}
    assert results == {"G-1": False, "G-2": False, "G-3": False}
