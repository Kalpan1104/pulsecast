from datetime import date

import pytest

from pulsecast import config as C
from pulsecast.data import check_actuals, history, visits


def test_history_is_complete_and_deterministic(hist):
    days = (date.fromisoformat(C.HISTORY_END) - date.fromisoformat(C.HISTORY_START)).days + 1
    assert len(hist) == days * len(C.HOSPITALS)
    assert hist.equals(history())
    assert (hist["visits"] > 0).all()


def test_weekly_and_seasonal_patterns(hist):
    h1 = hist[hist["hospital"] == "H1"].copy()
    h1["dow"] = [date.fromisoformat(d).weekday() for d in h1["date"]]
    h1["month"] = [int(d[5:7]) for d in h1["date"]]
    by_dow = h1.groupby("dow")["visits"].mean()
    assert by_dow[0] > by_dow[5]                          # Monday busier than Saturday
    by_month = h1.groupby("month")["visits"].mean()
    assert by_month[1] > by_month[7]                      # winter busier than summer


def test_scenarios_change_live_days_only():
    day, start = date(2026, 2, 1), date(2026, 1, 20)
    assert visits("H2", day, "new_clinic", start) < visits("H2", day, "normal", start) * 0.9
    assert visits("H2", date(2026, 1, 10), "new_clinic", start) == visits("H2", date(2026, 1, 10))
    assert visits("H1", day, "flu_outbreak", start) > visits("H1", day, "normal", start) * 1.15


LEVEL = {"H1": 200, "H2": 120, "H3": 260, "H4": 75}


@pytest.mark.parametrize("row, reason", [
    ({"hospital": "H9", "date": "2026-01-01", "visits": 50}, "unknown hospital"),
    ({"hospital": "H1", "date": "2026-01-01", "visits": -3}, "non-negative"),
    ({"hospital": "H1", "date": "2026-01-01", "visits": 12.5}, "non-negative"),
    ({"hospital": "H1", "date": "01/02/2026", "visits": 180}, "YYYY-MM-DD"),
    ({"hospital": "H1", "date": "2026-01-01", "visits": 2000}, "implausible"),
    ({"hospital": "H4", "date": "2026-01-01", "visits": 5}, "implausible"),
])
def test_quality_gate_quarantines_bad_records(row, reason):
    accepted, quarantined = check_actuals([row], LEVEL)
    assert not accepted and reason in quarantined[0]["reason"]


def test_quality_gate_accepts_good_and_rejects_duplicates():
    good = {"hospital": "H1", "date": "2026-01-01", "visits": 190}
    accepted, quarantined = check_actuals([good, dict(good)], LEVEL)
    assert accepted == [good] and quarantined[0]["reason"] == "duplicate hospital/date"
