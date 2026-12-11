"""V11 — 발송 준비 판정·결측 표시·미발송 고지 (2026-12-11 방어 수정).

재현 대상 (맥미니 실측 로그):
  - 12-10: LLV 08:21:33 종료 / OptGauge 08:20 — 게이지 12-08, 옵션 12-09 (가드 차단, 알림 실패)
  - 12-11: LLV 08:33:17 종료 / OptGauge 08:20 — 게이지·옵션 모두 12-09 → 12-09 보고 오발송
  - 12-03: LLV 08:41 종료 — 게이지 12-01 (이미 발송) → 12-02 보고 영구 누락
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from optgauge import readiness as rd
from optgauge.narrate import MISSING_PREFIX, missing_inputs

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))


def _cal(holidays=()):
    """2026-11-01 ~ 2027-01-31 — 주말 False, 지정 공휴일 False (LLV 캐시 형식)."""
    cal, d = {}, date(2026, 11, 1)
    while d <= date(2027, 1, 31):
        cal[d.strftime("%Y%m%d")] = d.weekday() < 5 and d not in holidays
        d += timedelta(days=1)
    return cal


CAL = _cal(holidays={date(2026, 12, 25), date(2026, 12, 31), date(2027, 1, 1)})


def _send_report():
    """send_report 는 MorningBrief·plotly 를 끌어온다. ⚠ 이 tests/ 는 LLV optgauge_gauge 의
    **산출 선행 게이트**로도 돈다 — 메일 쪽 의존성 import 실패가 게이지 산출을 막으면 안 되므로
    그 경우만 skip (계산 검증 V1~V5 와 성격이 다르다)."""
    return pytest.importorskip("send_report")


# ── 기준일 ─────────────────────────────────────────────────
@pytest.mark.parametrize("today, expected", [
    (date(2026, 12, 11), date(2026, 12, 10)),   # 금 → 목
    (date(2026, 12, 12), date(2026, 12, 11)),   # 토 → 금 (토요일 아침 금요일 보고 — 기존 운영과 동일)
    (date(2026, 12, 14), date(2026, 12, 11)),   # 월 → 금
    (date(2026, 12, 28), date(2026, 12, 24)),   # 성탄 연휴 건너뜀
    (date(2027, 1, 4), date(2026, 12, 30)),     # 연말 휴장·신정 건너뜀
])
def test_v11_1_expected_report_date(today, expected):
    assert rd.expected_report_date(today, CAL) == expected


def test_v11_2_calendar_fallback_weekends_only():
    assert rd.expected_report_date(date(2026, 12, 14), {}) == date(2026, 12, 11)
    assert rd.load_calendar(Path("/nonexistent/cal.json")) == {}


def test_v11_3_trading_days_between():
    assert rd.trading_days_between(date(2026, 12, 8), date(2026, 12, 11), CAL) == [
        date(2026, 12, 9), date(2026, 12, 10)]
    assert rd.trading_days_between(date(2026, 12, 11), date(2026, 12, 14), CAL) == []


# ── 판정 — 실측 사고 재현 ─────────────────────────────────────
def test_v11_4_dec11_both_stale_waits_instead_of_sending():
    """12-11 08:20: 게이지 12-09, LLV 진행 중 → 종전 가드는 통과했지만 이제는 대기."""
    r = rd.check(date(2026, 12, 11), date(2026, 12, 9), CAL, llv_done=False)
    assert r.status == "waiting" and r.expected == date(2026, 12, 10)


def test_v11_5_dec11_after_llv_finishes_is_ready():
    r = rd.check(date(2026, 12, 11), date(2026, 12, 10), CAL, llv_done=True)
    assert r.status == "ready"


def test_v11_6_llv_done_but_gauge_behind_fails_fast():
    """LLV 가 끝났는데 기준일 미도달(12-10 형) → 10:00 까지 기다리지 않고 즉시 실패."""
    r = rd.check(date(2026, 12, 10), date(2026, 12, 8), CAL, llv_done=True)
    assert r.status == "stale" and "LLV" in r.detail


def test_v11_7_unknown_llv_state_waits():
    r = rd.check(date(2026, 12, 11), date(2026, 12, 9), CAL, llv_done=None)
    assert r.status == "waiting"


def test_v11_8_weekend_already_current_is_ready():
    """일요일: 기준일 금요일 = 게이지 금요일 → ready (중복 발송은 .last_sent 가 막는다)."""
    assert rd.check(date(2026, 12, 13), date(2026, 12, 11), CAL, llv_done=True).status == "ready"


def test_v11_9_llv_finished_today(tmp_path):
    p = tmp_path / "longlivevault-update.json"
    p.write_text(json.dumps({"started_at": "2026-12-11T08:01:00+0900", "exit_code": 1}))
    assert rd.llv_finished_today(date(2026, 12, 11), p) is True      # 실패 종료도 '종료'
    assert rd.llv_finished_today(date(2026, 12, 12), p) is False     # 어제 실행 기록
    assert rd.llv_finished_today(date(2026, 12, 11), tmp_path / "x.json") is None


# ── wait_ready 루프 (가짜 시계·가짜 게이지) ────────────────────────
class _Clock:
    def __init__(self, start):
        self.t = start

    def now(self):
        return self.t

    def sleep(self, sec):
        self.t += timedelta(seconds=sec)


def _patch_wait(monkeypatch, gauge_seq, llv_seq, cal=CAL):
    import wait_ready as wr
    g, l = iter(gauge_seq), iter(llv_seq)
    monkeypatch.setattr(wr, "_gauge_last", lambda: next(g))
    monkeypatch.setattr(wr.rd, "llv_finished_today", lambda today: next(l))
    monkeypatch.setattr(wr.rd, "load_calendar", lambda: cal)
    monkeypatch.setattr(wr, "list_opt_dates", lambda: ["20261209"])
    monkeypatch.setenv("OPTGAUGE_POLL_SEC", "60")
    monkeypatch.setenv("OPTGAUGE_WAIT_UNTIL", "10:00")
    return wr


def test_v11_10_wait_until_llv_catches_up(monkeypatch, capsys):
    """12-11 재현: 08:20 게이지 12-09 → 13분 뒤 12-10 도달 → 발송 진행."""
    d9, d10 = date(2026, 12, 9), date(2026, 12, 10)
    wr = _patch_wait(monkeypatch, [d9] * 13 + [d10], [False] * 13 + [True])
    clk = _Clock(datetime(2026, 12, 11, 8, 20, 5))
    assert wr.main([], now_fn=clk.now, sleep=clk.sleep) == wr.EXIT_READY
    out = capsys.readouterr().out
    assert "대기 시작" in out and "준비 완료" in out and "14회 확인" in out


def test_v11_11_stale_exits_2(monkeypatch):
    wr = _patch_wait(monkeypatch, [date(2026, 12, 8)], [True])
    clk = _Clock(datetime(2026, 12, 10, 8, 20, 4))
    assert wr.main([], now_fn=clk.now, sleep=clk.sleep) == wr.EXIT_STALE


def test_v11_12_deadline_exits_3(monkeypatch):
    n = 200
    wr = _patch_wait(monkeypatch, [date(2026, 12, 9)] * n, [False] * n)
    clk = _Clock(datetime(2026, 12, 11, 8, 20, 0))
    assert wr.main([], now_fn=clk.now, sleep=clk.sleep) == wr.EXIT_TIMEOUT
    assert clk.t >= datetime(2026, 12, 11, 10, 0)


def test_v11_13_no_wait_single_check(monkeypatch):
    wr = _patch_wait(monkeypatch, [date(2026, 12, 9)], [None])
    clk = _Clock(datetime(2026, 12, 11, 12, 0))
    assert wr.main(["--no-wait"], now_fn=clk.now, sleep=clk.sleep) == wr.EXIT_TIMEOUT


def test_v11_14_unreadable_gauge_keeps_waiting(monkeypatch):
    """LLV 가 parquet 을 쓰는 도중(None) 이어도 죽지 않고 다음 확인으로 넘어간다."""
    wr = _patch_wait(monkeypatch, [None, date(2026, 12, 10)], [False, True])
    clk = _Clock(datetime(2026, 12, 11, 8, 30))
    assert wr.main([], now_fn=clk.now, sleep=clk.sleep) == wr.EXIT_READY


# ── 결측 표시 ─────────────────────────────────────────────
def test_v11_15_missing_inputs_core_only():
    row = pd.Series({"S": 823.9, "ATM_IV": 42.85, "VK": np.nan, "PCR_OI_all": 1.2,
                     "BF_blend30": np.nan})       # 설계상 결측(BF_blend30)은 무시
    assert missing_inputs(row) == ["VKOSPI"]
    assert missing_inputs(pd.Series({"S": 1.0, "ATM_IV": 1.0, "VK": 1.0, "PCR_OI_all": 1.0})) == []


def test_v11_16_subject_tags_missing():
    sr = _send_report()
    md = ("# OptGauge 일일 보고 — 2026-12-10 (목)\n\n## 요약\n- KOSPI200 823.90\n"
          "- 플래그: 플래그 없음\n"
          f"- {MISSING_PREFIX}VKOSPI — LLV 수집 실패, 관련 게이지 판정 보류 (재수집 후 재생성 필요)\n")
    assert sr.subject_for(md, "2026-12-10") == "[OptGauge] 일일 보고 2026-12-10 · 결측(VKOSPI)"
    md2 = md.replace("플래그 없음", "CPgap_front HIGH").replace(f"- {MISSING_PREFIX}", "- x")
    assert sr.subject_for(md2, "2026-12-10") == "[OptGauge] 일일 보고 2026-12-10 · CPgap_front HIGH"


# ── 미발송 고지 ────────────────────────────────────────────
def test_v11_17_missed_days_notice():
    sr = _send_report()
    # 12-11 실제 흐름에 새 코드를 적용했다면: 직전 발송 12-08 → 이번 12-10 → 12-09 누락 고지
    days = sr.missed_days("2026-12-08", "2026-12-10", CAL)
    assert days == [date(2026, 12, 9)]
    assert "12-09 (수)" in sr.missed_notice_html(days)
    assert sr.missed_days("2026-12-11", "2026-12-14", CAL) == []   # 주말만 끼면 고지 없음
    assert sr.missed_days(None, "2026-12-10", CAL) == []
    assert sr.missed_notice_html([]) == ""
