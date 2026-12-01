"""
Synthetic daily emergency-department visits.

Every value is a deterministic function of (hospital, date, scenario), so history and the "live"
days simulated later join up seamlessly and runs are reproducible.

Patterns: weekly cycle (Monday busiest, weekend quieter), winter respiratory season, public holidays,
slow growth, and day-to-day noise.

Scenarios for live days:
  * normal        business as usual
  * flu_outbreak  a strong, early flu wave: +35% visits building over a week
  * new_clinic    an urgent-care clinic opens near H2: H2 drops 25% from the first live day
"""
import argparse
import hashlib
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from pulsecast import config as C

WEEKLY = np.array([1.12, 1.04, 1.0, 0.98, 1.0, 0.92, 0.94])     # Mon..Sun
HOLIDAYS = {(1, 1), (7, 4), (12, 25), (11, 27), (5, 26), (9, 1)}


def _noise(hospital, day):
    seed = int(hashlib.sha256(f"{hospital}{day.isoformat()}".encode()).hexdigest()[:8], 16)
    return np.random.default_rng(seed)


def visits(hospital, day, scenario="normal", live_start=None):
    base = C.HOSPITALS[hospital]
    doy = day.timetuple().tm_yday
    season = 1 + 0.18 * np.cos(2 * np.pi * (doy - 15) / 365.25)            # peaks mid-January
    trend = 1 + 0.03 * (day - date(2023, 1, 1)).days / 365.25
    holiday = 0.82 if (day.month, day.day) in HOLIDAYS else 1.0
    mean = base * WEEKLY[day.weekday()] * season * trend * holiday
    if live_start is not None and day >= live_start:
        k = (day - live_start).days
        if scenario == "flu_outbreak":
            mean *= 1 + 0.35 * min(1.0, (k + 1) / 7)
        elif scenario == "new_clinic" and hospital == "H2":
            mean *= 0.75
    rng = _noise(hospital, day)
    return int(rng.negative_binomial(250, 250 / (250 + mean)))             # counts, slightly overdispersed


def series(start, end, scenario="normal", live_start=None):
    days = pd.date_range(start, end, freq="D").date
    return pd.DataFrame([{"hospital": h, "date": d.isoformat(), "visits": visits(h, d, scenario, live_start)}
                         for d in days for h in C.HOSPITALS])


def history():
    return series(C.HISTORY_START, C.HISTORY_END)


def check_actuals(rows, recent_level):
    """
    Data-quality gate for incoming actuals. Returns (accepted, quarantined).
    recent_level: {hospital: typical daily visits lately} for the plausibility check.
    """
    accepted, quarantined, seen = [], [], set()
    for r in rows:
        reason = None
        if r.get("hospital") not in C.HOSPITALS:
            reason = "unknown hospital"
        elif not isinstance(r.get("visits"), int) or r["visits"] < 0:
            reason = "visits must be a non-negative integer"
        else:
            try:
                date.fromisoformat(r["date"])
            except (TypeError, ValueError):
                reason = "date is not YYYY-MM-DD"
        if reason is None:
            level = recent_level.get(r["hospital"])
            if level and not level / C.OUTLIER_FACTOR <= r["visits"] <= level * C.OUTLIER_FACTOR:
                reason = f"implausible: {r['visits']} vs recent level {level:.0f}"
            elif (r["hospital"], r["date"]) in seen:
                reason = "duplicate hospital/date"
        if reason:
            quarantined.append({**r, "reason": reason})
        else:
            seen.add((r["hospital"], r["date"]))
            accepted.append(r)
    return accepted, quarantined


def next_day(d):
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Write the training history to data/history.csv")
    p.add_argument("--out", default="data/history.csv")
    out = Path(p.parse_args().out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = history()
    df.to_csv(out, index=False)
    print(f"{len(df)} rows ({df['date'].min()} to {df['date'].max()}), mean visits by hospital:")
    print(df.groupby("hospital")["visits"].mean().round(1).to_dict())
