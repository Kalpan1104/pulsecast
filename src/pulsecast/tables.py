"""
Append-only tables and report files, local or on Google Cloud.

    jsonl:store/actuals.jsonl             local file
    bigquery:PROJECT.DATASET.TABLE        BigQuery
    reports / gs://bucket/reports         report folder
"""
import json
from pathlib import Path


class JsonlTable:
    def __init__(self, path):
        self.path = Path(path)

    def append(self, rows):
        if not rows:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            for r in rows:
                f.write(json.dumps(r, default=str) + "\n")

    def read_all(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]


class BigQueryTable:
    def __init__(self, table, client=None):
        if client is None:
            from google.cloud import bigquery
            client = bigquery.Client()
        self.client, self.table = client, table

    def append(self, rows):
        if not rows:
            return
        errors = self.client.insert_rows_json(self.table, rows)
        if errors:
            raise RuntimeError(f"BigQuery insert into {self.table} failed: {errors[:3]}")

    def read_all(self):
        out = []
        for row in self.client.query(f"SELECT * FROM `{self.table}`").result():
            r = dict(row.items())
            for k, v in r.items():
                if hasattr(v, "isoformat"):
                    r[k] = v.isoformat()
            out.append(r)
        return out


def open_table(spec, client=None):
    kind, _, target = spec.partition(":")
    if kind == "jsonl":
        return JsonlTable(target)
    if kind == "bigquery":
        return BigQueryTable(target, client)
    raise ValueError(f"unknown table '{spec}' (use jsonl:PATH or bigquery:PROJECT.DATASET.TABLE)")


def write_report(base, key, text, client=None):
    if base.startswith("gs://"):
        bucket, _, prefix = base[len("gs://"):].partition("/")
        if client is None:
            from google.cloud import storage
            client = storage.Client()
        name = f"{prefix.strip('/')}/{key}" if prefix else key
        client.bucket(bucket).blob(name).upload_from_string(text)
        return f"gs://{bucket}/{name}"
    path = Path(base) / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return str(path)
