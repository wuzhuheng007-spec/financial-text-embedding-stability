"""Register the market dates nobody has observed yet, for a forward test once the label scheme is frozen
(qqq-x-forward-register-v1). Nothing here reads a post, a label or a price; it only lays dates on the NYSE calendar.

  weekly  (qqq-x-weekly-oos-v1 timing)  signal week = Monday..Sunday; entry = first trading day after that Sunday;
          exit = the 10th trading day counted from the entry (weekly_oos.H). A week is registered when its posts were not
          in the S1 snapshot (week starts after LABELS_AS_OF) and its entry is after the last price day already read.
  daily   (forecast-v1 timing)  signal day t = trading day after the last price day read; outcome close[t+10] / open[t+1].
Rule written with the register: a registered date counts in the forward test only if (a) the label scheme and the
weekly / daily rules were frozen (commit + hash) before that date's posts were classified, and (b) nobody computed its
share, change or return before the freeze. Dates that fail (a) or (b) are dropped, never replaced.
  python -m scripts.qqq_x_10y.forward_register --out OUT.json [--weeks 13] [--days 60]"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from . import calendar_us as K
from . import weekly_oos as W

LABELS_AS_OF = date(2026, 11, 29)        # S1 FINAL snapshot: no post after this day was collected or labelled
LAST_PRICE_DAY = date(2026, 12, 3)       # last daily bar read for any result so far (oc_full US.QQQ / US.SPY)


def register(weeks: int = 13, days: int = 60) -> dict:
    td = K.trading_days(LAST_PRICE_DAY - timedelta(days=10), LAST_PRICE_DAY + timedelta(days=400))
    after = [d for d in td if d > LAST_PRICE_DAY]
    wk = []
    monday = LABELS_AS_OF + timedelta(days=(7 - LABELS_AS_OF.weekday()) % 7 or 7)
    while len(wk) < weeks:
        sunday = monday + timedelta(days=6)
        entry = next(d for d in after if d > sunday)
        exit_ = after[after.index(entry) + W.H - 1]
        if entry > LAST_PRICE_DAY and monday > LABELS_AS_OF:
            wk.append(dict(week=monday.isoformat(), posts_from=monday.isoformat(), posts_to=sunday.isoformat(),
                           entry=entry.isoformat(), exit=exit_.isoformat(), pair_with_previous=bool(wk)))
        monday += timedelta(days=7)
    dl = [dict(signal_day=t.isoformat(), entry_open=after[i + 1].isoformat(), exit_close=after[i + 10].isoformat())
          for i, t in enumerate(after[:days])]
    return dict(schema="qqq-x-forward-register-v1", labels_as_of=LABELS_AS_OF.isoformat(), last_price_day_read=LAST_PRICE_DAY.isoformat(),
                weekly_h=W.H, weekly=wk, adjacent_pairs=len(wk) - 1, daily=dl,
                holidays_in_window=sorted(h.isoformat() for y in (2026, 2027) for h in K.holidays(y)
                                          if LAST_PRICE_DAY < h <= max(date.fromisoformat(dl[-1]["exit_close"]), date.fromisoformat(wk[-1]["exit"]))),
                rule="A registered date counts only if the label scheme and the weekly / daily rules were frozen (commit + hash) "
                     "before its posts were classified, and nobody computed its share, change or return before the freeze; "
                     "dates failing either are dropped, never replaced.")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True); ap.add_argument("--weeks", type=int, default=13); ap.add_argument("--days", type=int, default=60)
    a = ap.parse_args(argv)
    r = register(a.weeks, a.days)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: v for k, v in r.items() if k != "daily"}, indent=1)); print("daily", r["daily"][0], "...", r["daily"][-1])


if __name__ == "__main__":
    main()
