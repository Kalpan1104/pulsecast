"""The daily batch pipeline end to end, with local tables."""
from pulsecast import pipeline
from pulsecast.tables import BigQueryTable, JsonlTable, open_table


def tables(tmp_path):
    return {k: JsonlTable(tmp_path / f"{k}.jsonl") for k in ("actuals", "forecasts", "quarantine")}


def run(tmp_path, model_path, **kw):
    return pipeline.run(model_path=model_path, reports_uri=str(tmp_path / "reports"), **tables(tmp_path), **kw)


def test_first_run_ingests_quarantines_and_forecasts(tmp_path, model_path):
    s = run(tmp_path, model_path, days=1, inject_bad=True)
    assert s["accepted"] == 4 and len(s["quarantined"]) == 3
    reasons = " ".join(q["reason"] for q in s["quarantined"])
    assert "non-negative" in reasons and "implausible" in reasons and "unknown hospital" in reasons
    assert s["latest_actual"] == "2026-01-01" and s["forecast_from"] == "2026-01-02"
    assert len(JsonlTable(tmp_path / "forecasts.jsonl").read_all()) == 4 * 14
    assert (tmp_path / "reports" / "daily" / "latest.md").exists()


def test_days_continue_and_evaluation_appears(tmp_path, model_path):
    run(tmp_path, model_path, days=14)
    for _ in range(10):
        s = run(tmp_path, model_path, days=1)
    assert s["latest_actual"] == "2026-01-24"
    assert s["evaluation"]["overall"]["n"] >= 40
    assert s["alerts"] == []


def test_new_clinic_is_detected_as_a_local_change(tmp_path, model_path):
    run(tmp_path, model_path, days=14)
    for _ in range(10):
        run(tmp_path, model_path, days=1)
    for _ in range(10):
        s = run(tmp_path, model_path, days=1, scenario="new_clinic")
    assert any(a.startswith("H2") for a in s["alerts"])
    assert "H2" in s["hint"] and "local change" in s["hint"]


def test_scenario_start_persists_across_runs():
    rows = [{"date": "2026-01-01", "scenario": "normal"}, {"date": "2026-01-02", "scenario": "flu_outbreak"},
            {"date": "2026-01-03", "scenario": "flu_outbreak"}]
    from datetime import date
    assert pipeline.scenario_start(rows, "flu_outbreak", date(2026, 1, 4)) == date(2026, 1, 2)
    assert pipeline.scenario_start(rows, "normal", date(2026, 1, 4)) == date(2026, 1, 4)


class FakeBQ:
    def __init__(self):
        self.rows = []

    def insert_rows_json(self, table, rows):
        self.table = table
        self.rows += rows
        return []


def test_bigquery_table_appends():
    client = FakeBQ()
    t = open_table("bigquery:p.d.actuals", client=client)
    assert isinstance(t, BigQueryTable)
    t.append([{"hospital": "H1", "date": "2026-01-01", "visits": 10}])
    t.append([])
    assert client.table == "p.d.actuals" and len(client.rows) == 1
