#!/usr/bin/env python3
"""스마트머니 판정의 과거 성적 — optgauge.smart.STATS 의 근거 (2026-12-23).

사용: python scripts/eval_smart.py [gauge_layer_b.parquet 경로]
성적 = 보고 다음 거래일 시가 → 기준일에서 5거래일 뒤 종가 (KOSPI200). 거래 비용은 빼지 않았다.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from optgauge.data_access import load_gauge, load_index  # noqa: E402
from optgauge.smart import LEANS  # noqa: E402

SPLIT = pd.Timestamp("2021-07-01")


def outcomes(df: pd.DataFrame, h: int = 5) -> pd.DataFrame:
    k = load_index("KOSPI200").drop_duplicates("Date").set_index("Date")
    c, o, lo = k["Close"].astype(float), k["Open"].astype(float).where(lambda x: x > 0), k["Low"].astype(float)
    f = pd.DataFrame({"ret": (c.shift(-h) / o.shift(-1) - 1) * 100,
                      "dd": (pd.concat([lo.shift(-i) for i in range(1, h + 1)], axis=1).min(axis=1) / c - 1) * 100})
    f.loc[c.shift(-h).isna(), "dd"] = np.nan
    return df.set_index("Date").join(f, how="left")


def table(d: pd.DataFrame) -> pd.DataFrame:
    d = d.dropna(subset=["SM_lean", "ret"])
    rows = []
    for lab, q in [("전체", d)] + [(x, d[d["SM_lean"] == x]) for x in LEANS]:
        a, b = q[q.index < SPLIT], q[q.index >= SPLIT]
        rows.append(dict(판정=lab, 일수=len(q), 상승=(q.ret > 0).mean() * 100, 앞=(a.ret > 0).mean() * 100,
                         뒤=(b.ret > 0).mean() * 100, 평균=q.ret.mean(), 급락=(q.dd <= -3).mean() * 100))
    return pd.DataFrame(rows)


def main() -> None:
    df = pd.read_parquet(sys.argv[1]) if len(sys.argv) > 1 else load_gauge()
    d = outcomes(df)
    pd.set_option("display.unicode.east_asian_width", True)
    v = d.dropna(subset=["SM_lean", "ret"])
    print(f"{v.index[0].date()} ~ {v.index[-1].date()}"); print(table(d).round(1).to_string(index=False))
    n = v[~v.index.year.isin([2025, 2026])]
    print("\n2025~26 제외"); print(table(n).round(1).to_string(index=False))


if __name__ == "__main__":
    main()
