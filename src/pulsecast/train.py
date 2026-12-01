"""
Train, backtest and package the forecasting model.

    python -m pulsecast.train                                     # history only
    python -m pulsecast.train --actuals data/actuals.csv          # history + actuals collected in production

The release gate (rolling-origin backtest over the last 8 weeks) must pass, otherwise the command exits 1.
Inside the Docker build that means a model that isn't good enough can't be packaged.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import joblib
import pandas as pd

from pulsecast import config as C
from pulsecast.data import history
from pulsecast.features import training_rows
from pulsecast.model import backtest, calibrate, fit


def git_sha():
    for var in ("GIT_SHA", "GITHUB_SHA"):
        if os.getenv(var) and os.getenv(var) != "unknown":
            return os.environ[var][:12]
    try:
        return subprocess.check_output(["git", "rev-parse", "--short=12", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def load_data(actuals_path=None):
    df = history()
    n_actuals = 0
    if actuals_path and Path(actuals_path).exists():
        act = pd.read_csv(actuals_path, dtype={"hospital": str, "date": str})
        if not act.empty:
            n_actuals = len(act)
            df = pd.concat([df, act[["hospital", "date", "visits"]]]).drop_duplicates(["hospital", "date"], keep="last")
    return df.sort_values(["date", "hospital"]).reset_index(drop=True), n_actuals


def gate(bt):
    best_name = min(bt["baselines"], key=lambda k: bt["baselines"][k]["mae"])
    best = bt["baselines"][best_name]["mae"]
    improvement = 1 - bt["model"]["mae"] / best
    cov = bt["model"]["coverage_80"]
    worst_h = max(bt["per_hospital"], key=lambda h: bt["per_hospital"][h]["mape"])
    worst = bt["per_hospital"][worst_h]["mape"]
    lo, hi = C.COVERAGE_RANGE
    return [
        {"id": "G-1", "check": f"MAE beats the best naive baseline ({best_name}) by ≥ {C.MIN_IMPROVEMENT:.0%}",
         "actual": f"{improvement:.1%}", "passed": improvement >= C.MIN_IMPROVEMENT},
        {"id": "G-2", "check": f"80% interval covers {lo:.0%}–{hi:.0%} of actuals", "actual": f"{cov:.1%}",
         "passed": lo <= cov <= hi},
        {"id": "G-3", "check": f"Every hospital's MAPE ≤ {C.MAX_HOSPITAL_MAPE:.0%}", "actual": f"{worst_h}: {worst:.1%}",
         "passed": worst <= C.MAX_HOSPITAL_MAPE},
    ]


def report(version, info, bt, checks):
    ok = all(c["passed"] for c in checks)
    gate_rows = "\n".join(f"| {c['id']} | {c['check']} | {c['actual']} | {'✅' if c['passed'] else '❌'} |" for c in checks)
    m = bt["model"]
    base_rows = "\n".join(f"| {name} | {b['mae']} | {b['mape']:.1%} |" for name, b in bt["baselines"].items())
    hosp_rows = "\n".join(f"| {h} | {v['mae']} | {v['mape']:.1%} | {v['coverage_80']:.0%} |" for h, v in bt["per_hospital"].items())
    return f"""# PulseCast model {version}: {'✅ releasable' if ok else '❌ not releasable'}

Trained on {info['n_days']} days × {len(C.HOSPITALS)} hospitals ({info['first']} → {info['last']}),
including {info['n_actuals']} actuals collected in production. scikit-learn {info['sklearn']}, commit `{info['git_sha']}`.

## Release gate (rolling-origin backtest, {len(bt['origins'])} weekly origins from {bt['origins'][0]})
| ID | Check | Result | |
|---|---|---|---|
{gate_rows}

## Backtest: model vs naive baselines (14-day horizon)
| Forecast | MAE (visits/day) | MAPE |
|---|---|---|
| **PulseCast model** | **{m['mae']}** | **{m['mape']:.1%}** |
{base_rows}

80% interval coverage before calibration: {m['coverage_80']:.0%} · conformal widening factor applied in
production: ×{info['interval_scale']} · bias: {m['bias']:+.1%}

| Hospital | MAE | MAPE | Coverage |
|---|---|---|---|
{hosp_rows}
"""


def main(actuals_path=None, out="artifacts"):
    df, n_actuals = load_data(actuals_path)
    rows = training_rows(df)
    bt = backtest(rows)
    scale = calibrate(bt.pop("predictions"))
    checks = gate(bt)
    bundle = fit(rows)
    bundle["interval_scale"] = scale
    version = os.getenv("MODEL_VERSION", git_sha())
    info = {"n_days": df["date"].nunique(), "first": df["date"].min(), "last": df["date"].max(),
            "n_actuals": n_actuals, "sklearn": bundle["sklearn_version"], "git_sha": git_sha(), "interval_scale": scale}
    bundle.update(version=version, info=info)

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, out / "model.joblib")
    (out / "metrics.json").write_text(json.dumps({"version": version, "info": info, "backtest": bt, "gate": checks}, indent=2))
    text = report(version, info, bt, checks)
    (out / "backtest_report.md").write_text(text)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)
    for c in checks:
        print(f"{c['id']} {'PASS' if c['passed'] else 'FAIL'}  {c['check']}  ->  {c['actual']}")
    ok = all(c["passed"] for c in checks)
    print(f"\n{'RELEASABLE' if ok else 'NOT RELEASABLE'}: model {version} written to {out}/")
    if not ok:
        sys.exit(1)
    return bundle, bt


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--actuals", help="CSV of actuals collected in production (hospital,date,visits)")
    p.add_argument("--out", default="artifacts")
    a = p.parse_args()
    main(a.actuals, a.out)
