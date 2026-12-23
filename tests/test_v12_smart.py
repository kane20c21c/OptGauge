"""V12 — 스마트머니 판정 (2026-12-23 케인). 합성 자료만 쓴다 (LLV 선행 게이트에서 돈다)."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from optgauge import report_layout as rl
from optgauge import smart as sm
from tests.conftest import make_chain

T = date(2026, 6, 22)          # 202607 만기까지 17일 · 202608 까지 52일


def _shift(raw, typ, d):
    r = raw.copy()
    m = (r["Type"] == typ) & (r["IV"] > 0)
    r.loc[m, "IV"] += d
    return r


def _chain():
    return make_chain(S=545.0, strikes=[545.0 + d for d in np.arange(-80, 82.5, 2.5)], base_iv=25.0)


def test_flow_separates_put_and_call():
    a = _chain()
    out = sm.flow_day(sm.contracts(a), sm.contracts(_shift(a, "PUT", 2.0)), 545.0, T)
    assert out["SM_put_near_dIV"] == pytest.approx(2.0) and out["SM_put_tail_dIV"] == pytest.approx(2.0)
    assert out["SM_call_near_dIV"] == pytest.approx(0.0) and out["SM_DTE"] == 17


def test_flow_first_day_and_bad_index_are_nan():
    a = sm.contracts(_chain())
    for prev, s in ((None, 545.0), (a, float("nan"))):
        assert np.isnan(sm.flow_day(prev, a, s, T)["SM_put_near_dIV"])


def _frame(n=1100, seed=3):
    g = np.random.default_rng(seed)
    ret = g.normal(0, 1, n)
    d = pd.DataFrame({"Date": pd.bdate_range("2019-01-02", periods=n), "S": 300 * np.exp(np.cumsum(ret) / 100),
                      "ATM_IV": 20 + g.normal(0, .5, n), "SM_DTE": g.integers(7, 35, n).astype(float),
                      "VK": 21 - ret * .6 + g.normal(0, .3, n), "VK_basis_adj__P_roll250": g.uniform(0, 100, n)})
    for s, k in (("put", -.8), ("call", -.5)):
        for b in ("near", "tail"):
            d[f"SM_{s}_{b}_dIV"] = k * ret + g.normal(0, .5, n)
    return d


def test_no_repaint():
    """뒤 자료가 더 붙어도 과거 값이 바뀌지 않는다."""
    d = _frame()
    a, b = sm.add_smart(d.iloc[:1000].copy()), sm.add_smart(d)
    for c in ("SM_put", "SM_call", "SM_hedge20", "SM_hedge20__P_roll250", "SM_dVK_mech"):
        np.testing.assert_allclose(a[c], b[c].iloc[:1000], equal_nan=True)
    assert a["SM_lean"].equals(b["SM_lean"].iloc[:1000]) and a["SM_lean"].notna().sum() > 100


def test_mechanical_part_is_removed():
    d = sm.add_smart(_frame())
    r = d["S"].pct_change()
    raw = d["SM_put_near_dIV"].corr(r)
    assert raw < -.7 and abs(d["SM_put"].corr(r)) < .2


@pytest.mark.parametrize("h,t,want", [(80, 80, "상승 쪽"), (85, 10, "약한 상승 쪽"), (10, 85, "약한 상승 쪽"),
                                      (50, 50, "중립"), (19, 49, "경계"), (19, 50, "중립"), (20, 10, "중립"),
                                      (np.nan, 50, None)])
def test_lean(h, t, want):
    assert sm.lean_of(h, t) == want


def test_headline_never_contradicts_flows():
    assert "늘리는" in sm.headline(80, 50) and "거는 중" in sm.headline(20, 80)
    assert "걷는 중" in sm.headline(20, 20) and "함께 사는" in sm.headline(80, 80)


def _row(**k):
    return pd.Series({"SM_lean": "상승 쪽", "SM_hedge20__P_roll250": 91.0, "VK_basis_adj__P_roll250": 88.0,
                      "SM_put10__P_roll250": 80.0, "SM_call10__P_roll250": 40.0, "Skew__P_roll250": 70.0,
                      "VK": 42.3, "dVK": -1.9, "SM_dVK_mech": -1.2, **k})


def test_report_lines_and_box(tmp_path):
    L = sm.section_lines(_row())
    assert [x for x in L if x.startswith("- ")][1].startswith("- 헤지") and "68% (평소 55% · 137일)" in "".join(L)
    md = ("# OptGauge 일일 보고 — 2026-12-21 (월)\n\n## 요약\n- KOSPI200 800\n" + "\n".join(sm.summary_lines(_row()))
          + "\n- 가드: 해당 없음\n\n" + "\n".join(L) + "\n## 게이지 상세\n### G1 — IV (설명)\n- ATM IV **30%**\n\n---\n_원칙_")
    rep = rl.parse_report(md)
    assert rep.summary == ["KOSPI200 800"] and rep.guards == ["해당 없음"] and len(rep.smart) == 5
    for compact in (True, False):
        h = rl.build_body(rep, rl.parse_easy(None), {}, compact=compact)
        assert h.count("스마트머니는 지금") == 1 and "#ef5350" in h and h.index("헤지:") < h.index("베팅:") < h.index("무게: 상승 쪽")


def test_report_has_no_internal_rule_numbers():
    """본문에 내부 규칙 번호·개발 메모를 싣지 않는다 (2026-12-23 케인)."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "optgauge" / "narrate.py").read_text(encoding="utf-8")
    body = [x for x in re.findall(r'f?"((?:[^"\\\\]|\\\\.)*)"', re.sub(r'(?s)""".*?"""', "", re.sub(r"(?m)#.*$", "", src)))]
    assert not [x for x in body if re.search(r"함정 ?[\dⓐ-ⓩ]|개선 \d|명세서 G|초안|정본\.", x)]


def test_repeated_tags_are_joined():
    out = rl.easy_bullets("[팩트] 하나. [해석] 둘. [팩트] 셋.", rl.Footnotes())
    assert len(out) == 2 and "하나. 셋." in out[0]


def test_missing_data_is_said_plainly():
    assert "보류" in "".join(sm.section_lines(_row(SM_lean=None, SM_put10__P_roll250=np.nan)))
    assert sm.section_lines(pd.Series({"S": 1.0})) == [] and sm.summary_lines(pd.Series({"S": 1.0})) == []


def test_ledger_line_needs_enough_results(tmp_path):
    p = tmp_path / "l.csv"
    pd.DataFrame({"lean": ["상승 쪽"] * 9, "ret5": [1.0] * 9}).to_csv(p, index=False)
    assert sm.ledger_line(_row(), p) == [] and sm.ledger_line(_row(), tmp_path / "none.csv") == []
    pd.DataFrame({"lean": ["상승 쪽"] * 10, "ret5": [1.0] * 6 + [-1.0] * 4}).to_csv(p, index=False)
    assert "10일 중 5거래일 상승 60%" in sm.ledger_line(_row(), p)[0]


def test_ledger_keeps_first_verdict(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import smart_log
    d = pd.DataFrame({"Date": pd.bdate_range("2026-12-22", periods=3), "SM_lean": ["중립", "경계", "중립"],
                      "SM_hedge20__P_roll250": 50.0, "VK_basis_adj__P_roll250": 50.0})
    monkeypatch.setattr(smart_log, "outcomes", lambda x: x.assign(ret=x["ret"] if "ret" in x else np.nan).set_index("Date"))
    p = tmp_path / "l.csv"
    smart_log.update(d.iloc[:2], p)
    r = smart_log.update(d.assign(SM_lean="상승 쪽", ret=[1.5, np.nan, np.nan]), p)
    assert list(r["lean"]) == ["중립", "경계", "상승 쪽"] and r["ret5"].iloc[0] == 1.5 and len(r) == 3
