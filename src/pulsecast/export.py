"""
Export the actuals collected in production, for retraining.

    ACTUALS_TABLE=bigquery:PROJECT.pulsecast.actuals python -m pulsecast.export --out data/actuals.csv
"""
import argparse
from pathlib import Path

import pandas as pd

from pulsecast import config as C
from pulsecast.tables import open_table


def main(out="data/actuals.csv"):
    rows = open_table(C.ACTUALS).read_all()
    df = pd.DataFrame(rows, columns=["hospital", "date", "visits"])
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    df.drop_duplicates(["hospital", "date"], keep="last").sort_values(["date", "hospital"]).to_csv(out, index=False)
    print(f"exported {len(df)} actuals to {out}" + (f" ({df['date'].min()} to {df['date'].max()})" if len(df) else ""))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="data/actuals.csv")
    main(p.parse_args().out)
