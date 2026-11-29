"""Monthly bear-share sidecar: the reader contract on a synthetic fixture. The regression on the delivered snapshot
lives in the private folder with the snapshot itself; no real monthly figure is in the public tree."""
import json
from pathlib import Path

import pytest

from scripts.x_stance_v1.bear_history import months
from scripts.x_stance_v1.bear_history_read import read

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "qqq_bear_history_synthetic.json"


def _write(tmp_path, payload):
    p = tmp_path / "qqq_bear_history.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def test_window_is_driven_by_the_as_of_date():
    assert months("2026-11-29")[0] == "2024-12" and months("2026-11-29")[-1] == "2026-11" and len(months("2026-11-29")) == 24
    assert months("2027-01-03")[0] == "2025-02" and months("2027-01-03")[-1] == "2027-01"


def test_synthetic_sidecar_reads_with_its_edge_cases():
    d = read(FIXTURE)
    rows = {r["month"]: r for r in d["months"]}
    assert len(d["months"]) == 24 and d["method"] == "s1-bare-author-month-text-review-v1"
    assert rows["2025-03"]["bull"] + rows["2025-03"]["bear"] + rows["2025-03"]["neutral"] == 0     # no eligible author: kept, not dropped
    assert rows["2025-06"]["close"] is None and rows["2025-06"]["priceDate"] is None               # no eligible price: kept empty, no neighbour
    assert (rows["2026-10"]["bear"], rows["2026-11"]["bear"]) == (4, 0)


@pytest.mark.parametrize("damage", [
    lambda p: p["months"].pop(5),                                                        # a missing month
    lambda p: p["months"][-1].update(close=10.0, priceDate="2026-11-30"),                 # price after the as-of day
    lambda p: p["months"][3].update(priceDate="2025-04-01"),                              # price dated in another month
    lambda p: p["months"][-1].update(neutral=-1),                                         # negative count
    lambda p: p["months"][2].update(bull=17),                                             # more votes than the 16 drawn
    lambda p: p.update(method="something-else"),                                         # unknown method
    lambda p: p["months"][0].update(close=float("nan")),                                  # not a finite price
])
def test_damaged_sidecar_is_refused(tmp_path, damage):
    payload = json.loads(FIXTURE.read_bytes())
    damage(payload)
    assert read(_write(tmp_path, payload)) is None


def test_unreadable_or_oversized_sidecar_is_refused(tmp_path):
    p = tmp_path / "qqq_bear_history.json"
    p.write_text("{not json", encoding="utf-8")
    assert read(p) is None
    p.write_text(" " * 100_001, encoding="utf-8")
    assert read(p) is None
    assert read(tmp_path / "absent.json") is None


def test_display_closes_stay_inside_the_window():
    d = read(FIXTURE)
    assert all("2024-12" <= day[:7] and day <= d["asOf"] for day in d["displayCloses"])
