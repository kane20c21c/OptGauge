#!/usr/bin/env python3
"""발송 전 준비 대기 — run_daily.sh 가 narrate 앞에서 호출 (2026-12-11 Kane 승인).

종전 인라인 신선도 가드(게이지 < 옵션 parquet)를 대체한다. 판정은 optgauge.readiness.
  - 게이지가 '오늘 직전 거래일'에 도달하면 → 0 (발송 진행)
  - LLV 가 오늘 실행을 끝냈는데도 미도달        → 2 (즉시 실패 → run_daily ERR 알림)
  - 대기 한도 시각까지 미도달                  → 3 (실패 → 알림)
대기 중에는 POLL 간격으로 다시 확인한다 (KRX 지연 날 LLV 는 08:21~08:41 에 끝났다).

환경변수: OPTGAUGE_WAIT_UNTIL (HH:MM, 기본 10:00) · OPTGAUGE_POLL_SEC (기본 60)
옵션: --no-wait  한 번만 판정 (수동 실행용 — 미도달이면 3)
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from optgauge import readiness as rd  # noqa: E402
from optgauge.data_access import list_opt_dates, load_gauge  # noqa: E402

EXIT_READY, EXIT_STALE, EXIT_TIMEOUT = 0, 2, 3


def _deadline(now: datetime) -> datetime:
    hh, mm = os.getenv("OPTGAUGE_WAIT_UNTIL", "10:00").split(":")
    return now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)


def _gauge_last():
    """게이지 최신일 — LLV 가 쓰는 도중이면 읽기 실패할 수 있어 None (대기 계속)."""
    try:
        return load_gauge()["Date"].max().date()
    except Exception as e:  # noqa: BLE001
        print(f"  (게이지 읽기 실패 — 다음 확인에서 재시도: {e})")
        return None


def main(argv=None, now_fn=datetime.now, sleep=time.sleep) -> int:
    argv = sys.argv[1:] if argv is None else argv
    no_wait = "--no-wait" in argv
    poll = float(os.getenv("OPTGAUGE_POLL_SEC", "60"))
    cal = rd.load_calendar()
    if not cal:
        print(f"⚠ 거래일 캐시 없음({rd.CALENDAR_PATH}) — 주말만 제외하는 폴백 (공휴일 미반영)")

    start = now_fn()
    deadline = _deadline(start)
    n, announced, r = 0, False, None
    while True:
        now = now_fn()
        n += 1
        last = _gauge_last()
        if last is not None:
            r = rd.check(now.date(), last, cal, rd.llv_finished_today(now.date()))
            if r.status == "ready":
                waited = (now - start).total_seconds() / 60
                tail = f" (대기 {waited:.0f}분 · {n}회 확인)" if n > 1 else ""
                print(f"준비 완료: {r.detail}{tail}")
                return EXIT_READY
            if r.status == "stale":
                opts = list_opt_dates()
                print(f"게이지 stale: {r.detail} · 옵션 parquet 최신 "
                      f"{opts[-1] if opts else '없음'}")
                return EXIT_STALE
        if no_wait or now >= deadline:
            why = r.detail if r else "게이지 판독 불가"
            head = "미도달(--no-wait 1회 판정)" if no_wait else f"대기 한도 초과({deadline:%H:%M})"
            print(f"{head}: {why} — 보고 미발송")
            return EXIT_TIMEOUT
        if not announced and r is not None:
            print(f"대기 시작: {r.detail} — {poll:.0f}초 간격 재확인, 한도 {deadline:%H:%M}")
            announced = True
        sleep(poll)


if __name__ == "__main__":
    sys.exit(main())
