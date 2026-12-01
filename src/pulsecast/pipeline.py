"""
The daily batch pipeline (Cloud Run Job, run every morning by Cloud Scheduler).

  1. INGEST    take in the newest daily visit counts and quality-check them; bad records go to quarantine
  2. FORECAST  forecast the next 14 days for every hospital, with an 80% interval
  3. EVALUATE  score past forecasts (1-7 days ahead) against what actually happened; alert if off

In this project the "newest counts" are simulated, continuing the history day by day:

    python -m pulsecast.pipeline                         # advance 1 day
    python -m pulsecast.pipeline --days 7 --scenario flu_outbreak
    python -m pulsecast.pipeline --inject-bad            # include a few bad records to see the quarantine work
    python -m pulsecast.pipeline --days 0                # only forecast + evaluate

The same options can be set with SIMULATE_DAYS, SCENARIO and INJECT_BAD environment variables.
"""
import argparse
import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import joblib
import pandas as pd

from pulsecast import config as C
from pulsecast.data import check_actuals, history, visits
from pulsecast.features import as_iso, forecast_rows
from pulsecast.model import metrics, predict
from pulsecast.tables import open_table, write_report


def log(severity, message, **fields):
    print(json.dumps({"severity": severity, "message": message, **fields}, default=str), flush=True)


def scenario_start(actual_rows, scenario, first_new_day):
    """A scenario keeps its start date across runs, so a flu wave builds up over consecutive days."""
    rows = sorted(actual_rows, key=lambda r: r["date"])
    if not rows or rows[-1].get("scenario", "normal") != scenario:
        return first_new_day
    start = rows[-1]["date"]
    for r in reversed(rows):
        if r.get("scenario", "normal") != scenario:
            break
        start = r["date"]
    return date.fromisoformat(start)


def bad_records(day):
    """Typical feed problems: a negative count, an impossible spike, an unknown hospital."""
    d = day.isoformat()
    return [{"hospital": "H1", "date": d, "visits": -5}, {"hospital": "H3", "date": d, "visits": 9999},
            {"hospital": "H9", "date": d, "visits": 50}]


def evaluate(forecast_rows_all, series_df, latest):
    """Forecasts made 1-7 days ahead for the last MONITOR_DAYS days, against the actuals."""
    if not forecast_rows_all:
        return None
    f = pd.DataFrame(forecast_rows_all)
    since = (date.fromisoformat(latest) - timedelta(days=C.MONITOR_DAYS - 1)).isoformat()
    f = f[(f["horizon"] <= 7) & (f["target_date"] >= since) & (f["target_date"] <= latest)]
    if f.empty:
        return None
    f = f.merge(series_df.rename(columns={"date": "target_date"}), on=["hospital", "target_date"])
    if f.empty:
        return None
    overall = metrics(f["visits"], f["p50"], f["p10"], f["p90"])
    per_h = {h: metrics(g["visits"], g["p50"], g["p10"], g["p90"]) for h, g in f.groupby("hospital")}
    return {"overall": overall, "per_hospital": per_h, "since": since}


def alerts_for(ev):
    if ev is None:
        return [], None
    alerts = []
    for scope, m in [("all", ev["overall"]), *ev["per_hospital"].items()]:
        if m["n"] < C.MIN_EVAL_POINTS:          # too few pairs to judge: avoid false alarms
            continue
        if m["mape"] > C.ALERT_MAPE:
            alerts.append(f"{scope}: MAPE {m['mape']:.1%}")
        if m.get("coverage_80", 1) < C.ALERT_COVERAGE:
            alerts.append(f"{scope}: interval coverage {m['coverage_80']:.0%}")
        if abs(m["bias"]) > C.ALERT_BIAS:
            alerts.append(f"{scope}: bias {m['bias']:+.1%}")
    biases = sorted(((abs(m["bias"]), h) for h, m in ev["per_hospital"].items()), reverse=True)
    above = sum(m["bias"] > 0.03 for m in ev["per_hospital"].values())
    below = sum(m["bias"] < -0.03 for m in ev["per_hospital"].values())
    many = max(3, len(ev["per_hospital"]) - 1)
    standout = (len(biases) >= 2 and biases[0][0] > C.ALERT_BIAS and biases[0][0] >= 2 * biases[1][0])
    if not alerts:
        hint = None
    elif standout:
        h = biases[0][1]
        direction = "below" if ev["per_hospital"][h]["bias"] < 0 else "above"
        hint = (f"{h} is running {direction} forecast far more than any other hospital: likely a local change "
                f"(e.g. a new clinic nearby). Check with {h}; the weekly retrain will adapt.")
    elif above >= many:
        hint = ("Demand is running above forecast at almost every hospital: a system-wide surge (e.g. an outbreak). "
                "Plan extra staff now; the weekly retrain will learn the new level.")
    elif below >= many:
        hint = "Demand is running below forecast at almost every hospital. Check the data feed first, then let the weekly retrain adapt."
    else:
        hint = "Forecast accuracy has dropped. Check recent data quality and consider retraining."
    return alerts, hint


def to_markdown(summary):
    ev = summary["evaluation"]
    out = ["# PulseCast daily run", "",
           f"Run `{summary['run_id']}` · model `{summary['model_version']}` · latest actuals: **{summary['latest_actual']}**", "",
           "## 1. Incoming data", "",
           f"Accepted **{summary['accepted']}** daily counts ({summary['scenario']}); quarantined **{len(summary['quarantined'])}**."]
    out += [f"- {q['hospital']} {q['date']}: {q['reason']}" for q in summary["quarantined"]]
    out += ["", f"## 2. Forecast: {summary['forecast_from']} → {summary['forecast_to']}", "",
            "| Hospital | Tomorrow (80% range) | Next 7 days total | Busiest day |", "|---|---|---|---|"]
    for h, s in summary["forecast_summary"].items():
        out.append(f"| {h} | {s['tomorrow']:.0f} ({s['tomorrow_low']:.0f}–{s['tomorrow_high']:.0f}) | {s['week_total']:.0f} | {s['busiest']} |")
    out += ["", "## 3. Accuracy of past forecasts (1–7 days ahead)", ""]
    if ev is None:
        out.append("Not enough history of forecasts yet: run the pipeline on a few more days.")
    else:
        out += [f"Since {ev['since']} ({ev['overall']['n']} forecasts)", "",
                "| Scope | MAPE | Bias | 80% coverage |", "|---|---|---|---|"]
        for scope, m in [("all", ev["overall"]), *ev["per_hospital"].items()]:
            out.append(f"| {scope} | {m['mape']:.1%} | {m['bias']:+.1%} | {m['coverage_80']:.0%} |")
    out += ["", f"**🔴 {'; '.join(summary['alerts'])}.** {summary['hint']}" if summary["alerts"] else "**🟢 No action needed.**"]
    return "\n".join(out) + "\n"


def run(days=1, scenario="normal", inject_bad=False, model_path=None, actuals=None, forecasts=None,
        quarantine=None, reports_uri=None):
    bundle = joblib.load(model_path or C.MODEL_PATH)
    actuals = actuals or open_table(C.ACTUALS)
    forecasts = forecasts or open_table(C.FORECASTS)
    quarantine = quarantine or open_table(C.QUARANTINE)
    run_id = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # 1. INGEST
    act_rows = actuals.read_all()
    hist = history()
    last = max([r["date"] for r in act_rows], default=C.HISTORY_END)
    first_new = date.fromisoformat(last) + timedelta(days=1)
    start = scenario_start(act_rows, scenario, first_new)
    new = [{"hospital": h, "date": (first_new + timedelta(days=k)).isoformat(),
            "visits": visits(h, first_new + timedelta(days=k), scenario, start), "scenario": scenario, "ingested_at": now}
           for k in range(days) for h in C.HOSPITALS]
    if inject_bad and days > 0:
        new += [{**b, "scenario": scenario, "ingested_at": now} for b in bad_records(first_new)]
    known = pd.concat([hist, pd.DataFrame(act_rows, columns=["hospital", "date", "visits"])], ignore_index=True)
    known["visits"] = pd.to_numeric(known["visits"])
    recent = known[known["date"] > (date.fromisoformat(last) - timedelta(days=28)).isoformat()]
    level = recent.groupby("hospital")["visits"].median().to_dict()
    accepted, quarantined = check_actuals(new, level)
    actuals.append(accepted)
    quarantine.append([{**q, "run_id": run_id} for q in quarantined])

    # 2. FORECAST
    series_df = pd.concat([known, pd.DataFrame(accepted, columns=["hospital", "date", "visits"])], ignore_index=True)
    series_df = series_df.drop_duplicates(["hospital", "date"], keep="last")
    frows = forecast_rows(series_df)
    pred = predict(bundle, frows)
    latest = series_df["date"].max()
    out_rows = [{"run_id": run_id, "made_at": now, "origin_date": latest, "target_date": as_iso(r.target_date),
                 "hospital": r.hospital, "horizon": int(r.horizon), "p10": round(float(p.p10), 1),
                 "p50": round(float(p.p50), 1), "p90": round(float(p.p90), 1), "model_version": bundle["version"]}
                for r, p in zip(frows.itertuples(), pred.itertuples())]
    forecasts.append(out_rows)
    fdf = pd.DataFrame(out_rows)
    fsum = {}
    for h, g in fdf.groupby("hospital"):
        g = g.sort_values("horizon")
        week = g[g["horizon"] <= 7]
        busiest = week.loc[week["p50"].idxmax()]
        fsum[h] = {"tomorrow": float(g.iloc[0]["p50"]), "tomorrow_low": float(g.iloc[0]["p10"]),
                   "tomorrow_high": float(g.iloc[0]["p90"]), "week_total": float(week["p50"].sum()),
                   "busiest": f"{busiest['target_date']} ({busiest['p50']:.0f})"}

    # 3. EVALUATE
    ev = evaluate(forecasts.read_all(), series_df, latest)
    alerts, hint = alerts_for(ev)

    summary = {"run_id": run_id, "model_version": bundle["version"], "scenario": scenario, "latest_actual": latest,
               "accepted": len(accepted), "quarantined": quarantined, "forecast_from": fdf["target_date"].min(),
               "forecast_to": fdf["target_date"].max(), "forecast_summary": fsum, "evaluation": ev,
               "alerts": alerts, "hint": hint}
    base = reports_uri or C.REPORTS_URI
    md = to_markdown(summary)
    where = write_report(base, f"daily/{latest}_{run_id}.json", json.dumps(summary, indent=2, default=float))
    write_report(base, "daily/latest.md", md)
    log("WARNING" if alerts else "INFO", "pulsecast daily run", run_id=run_id, latest_actual=latest,
        accepted=len(accepted), quarantined=len(quarantined), alerts=alerts, report=where)
    print(md)
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=int(os.getenv("SIMULATE_DAYS", "1")))
    p.add_argument("--scenario", choices=["normal", "flu_outbreak", "new_clinic"], default=os.getenv("SCENARIO", "normal"))
    p.add_argument("--inject-bad", action="store_true", default=os.getenv("INJECT_BAD", "0") == "1")
    a = p.parse_args()
    run(a.days, a.scenario, a.inject_bad)
