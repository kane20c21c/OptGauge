"""발송 준비 판정 (readiness) — 2026-12-11 방어 수정 (Kane 승인).

사고 (2026-12-03 · 12-10 · 12-11): run_daily.sh 는 08:20 고정 실행이고 LLV 08:01 배치의
**완료를 확인하지 않았다**. KRX Open API 지연으로 LLV 가 08:21~08:41 에 끝난 날,
종전 가드(게이지 최신일 < 옵션 parquet 최신일)는 **둘이 똑같이 하루 늦으면 통과**했다.
  - 12-03: 게이지 12-01 → 이미 발송분이라 스킵 → 12-02 보고 영구 누락
  - 12-10: 옵션만 먼저 도착 → 가드 차단(정상) — 그러나 에러 알림이 env 미로드로 실패
  - 12-11: 게이지·옵션 둘 다 12-09 → 가드 통과 → 10일 대신 **12-09 보고 발송**

새 기준: 보고 기준일 = **오늘 직전 거래일**. 게이지가 그 날짜에 도달해야 발송한다.
거래일은 LLV 의 거래일 캐시(data/krx_trading_calendar.json)를 **읽기만** 한다 —
OptGauge 수집 로직 금지 원칙(CLAUDE.md). 캐시에 없는 날은 주말만 빼는 폴백
(공휴일 미반영 — 캐시가 약 2개월 앞까지 채워져 있어 실무상 드묾).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from .data_access import LLV_PATH, STOLAB_ROOT

CALENDAR_PATH = LLV_PATH / "data" / "krx_trading_calendar.json"
# run_batch.sh(StockPortfolio/scripts/infra)가 배치 **종료 시** 쓰는 상태 JSON.
STATUS_DIR = Path(os.getenv("STOLAB_STATUS_DIR") or str(STOLAB_ROOT / "_status")).expanduser()
LLV_STATUS_PATH = STATUS_DIR / "longlivevault-update.json"
MAX_LOOKBACK = 20  # 최장 연휴 + 여유 (달력일)

WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]


def load_calendar(path: Path | None = None) -> dict[str, bool]:
    """LLV 거래일 캐시 {"YYYYMMDD": 거래일여부} — 없거나 깨졌으면 빈 dict (폴백 판정)."""
    p = Path(path) if path else CALENDAR_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return {str(k): bool(v) for k, v in raw.items()}
    except Exception:
        return {}


def is_trading_day(d: date, cal: dict[str, bool]) -> bool:
    key = d.strftime("%Y%m%d")
    if key in cal:
        return cal[key]
    return d.weekday() < 5  # 폴백 — 공휴일 미반영


def expected_report_date(today: date, cal: dict[str, bool]) -> date:
    """오늘 아침 보고가 다뤄야 할 날 = 오늘 **직전** 거래일 (KRX 확정은 T+1 08:00 게시)."""
    d = today - timedelta(days=1)
    for _ in range(MAX_LOOKBACK):
        if is_trading_day(d, cal):
            return d
        d -= timedelta(days=1)
    raise RuntimeError(f"{today} 이전 {MAX_LOOKBACK}일 안에 거래일 없음 — 거래일 캐시 확인")


def trading_days_between(start: date, end: date, cal: dict[str, bool]) -> list[date]:
    """start 와 end 사이 거래일 (양끝 제외) — 미발송 보고 탐지용."""
    out, d = [], start + timedelta(days=1)
    while d < end:
        if is_trading_day(d, cal):
            out.append(d)
        d += timedelta(days=1)
    return out


def next_trading_day(d: date, cal: dict[str, bool]) -> date:
    """d 다음 거래일 = 그 종가 정보를 '보는 날' (케인 2026-12-27)."""
    n = d + timedelta(days=1)
    for _ in range(MAX_LOOKBACK):
        if is_trading_day(n, cal):
            break
        n += timedelta(days=1)
    return n


def date_line(basis: date, cal: dict[str, bool]) -> str:
    """본문 첫 줄 — '12월28일(월) 참고 · 12월24일(목) 종가 기준'."""
    f = lambda x: f"{x.month}월{x.day}일({WEEKDAY_KR[x.weekday()]})"  # noqa: E731
    return f"{f(next_trading_day(basis, cal))} 참고 · {f(basis)} 종가 기준"


def fmt_day(d: date) -> str:
    return f"{d:%m-%d} ({WEEKDAY_KR[d.weekday()]})"


def llv_finished_today(today: date, path: Path | None = None) -> bool | None:
    """LLV daily_update 가 오늘 실행을 **마쳤는가** (성공·실패 무관).

    상태 JSON 은 run_batch.sh 가 배치 종료 시에만 쓰므로 started_at 이 오늘이면 끝난 것.
    None = 상태 파일 없음/판독 불가 (에어 수동 실행 등) — 즉시 실패 판정에 쓰지 않는다.
    """
    p = Path(path) if path else LLV_STATUS_PATH
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
        started = datetime.strptime(str(st["started_at"])[:10], "%Y-%m-%d").date()
    except Exception:
        return None
    return started == today


@dataclass(frozen=True)
class Readiness:
    status: str            # "ready" | "stale" | "waiting"
    expected: date
    gauge_last: date
    llv_done: bool | None
    detail: str


def check(today: date, gauge_last: date, cal: dict[str, bool],
          llv_done: bool | None) -> Readiness:
    """판정 — ready: 발송 / stale: LLV 는 끝났는데 기준일 미도달(즉시 실패) / waiting: 대기."""
    exp = expected_report_date(today, cal)
    if gauge_last >= exp:
        return Readiness("ready", exp, gauge_last, llv_done,
                         f"게이지 {gauge_last} ≥ 기준일 {exp}")
    if llv_done:
        return Readiness("stale", exp, gauge_last, llv_done,
                         f"LLV 오늘 실행은 끝났으나 게이지 {gauge_last} < 기준일 {exp} "
                         "— LLV daily_update 로그(KRX 수집 실패 여부) 확인")
    state = "진행 중" if llv_done is False else "상태 불명"
    return Readiness("waiting", exp, gauge_last, llv_done,
                     f"게이지 {gauge_last} < 기준일 {exp} — LLV {state}")
