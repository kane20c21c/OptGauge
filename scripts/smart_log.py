#!/usr/bin/env python3
"""스마트머니 판정 채점 대장 — 매일 판정을 적고 5거래일 뒤 맞았는지 채운다 (2026-12-23 케인).

산출: output/smart_ledger.csv (git 제외). 한 번 적은 판정은 고치지 않는다 — 규칙이 나중에 바뀌어도 그날의 말이 남는다.
수익 = 보고 다음 거래일 시가 → 기준일에서 5거래일 뒤 종가 (scripts/eval_smart.py 와 같은 정의).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT_ROOT), str(PROJECT_ROOT / "scripts")]
from eval_smart import outcomes  # noqa: E402
from optgauge.data_access import load_gauge  # noqa: E402
from optgauge.smart import LEDGER, LEDGER_START  # noqa: E402

COLS = ["Date", "lean", "hedge20", "tail", "ret5"]


def update(df: pd.DataFrame, path: Path = LEDGER, start: str = LEDGER_START) -> pd.DataFrame:
    d = outcomes(df)
    d = d[(d.index >= pd.Timestamp(start)) & d["SM_lean"].notna()]
    new = pd.DataFrame({"Date": d.index, "lean": d["SM_lean"].values, "hedge20": d["SM_hedge20__P_roll250"].round(1).values,
                        "tail": d["VK_basis_adj__P_roll250"].round(1).values, "ret5": d["ret"].round(2).values})
    if path.exists():
        old = pd.read_csv(path, parse_dates=["Date"])
        new = pd.concat([old[["Date", "lean", "hedge20", "tail"]].merge(new[["Date", "ret5"]], on="Date", how="left"),
                         new[~new["Date"].isin(old["Date"])]])
    new = new[COLS].sort_values("Date")
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    new.to_csv(tmp, index=False)
    tmp.replace(path)
    return new


if __name__ == "__main__":
    r = update(load_gauge())
    print(f"스마트머니 채점 대장: {len(r)}일 · 결과 나온 날 {int(r['ret5'].notna().sum())}")
