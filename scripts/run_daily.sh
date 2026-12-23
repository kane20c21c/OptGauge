#!/bin/zsh
# OptGauge 일일 보고 — launchd(com.stolab.optgauge.daily)가 매일 08:08 실행 (2026-12-15 08:20 → 08:08, 케인 — 준비 대기가 LLV 아침 단계 종료를 기다린다).
# [이관 2026-07-20] 게이지 산출·보관 = LLV (daily_update 08:01 → optgauge_gauge
#   → data/indicators/gauge_*.parquet). 검증 게이트(V1~V5)도 LLV 잡의 선행 게이트.
# 여기서는 소비만: 준비 대기(wait_ready) → narrate_daily → send_report (실패 시 에러 알림)
# [2026-08-06] 옵션 게이지는 **아침 체인 단독** — 저녁 잠정(19:00 LLV / 19:30 OptGauge)은 폐지.
set -euo pipefail
# 스크립트 위치 기준 저장소 루트로 이동 (머신 무관 — 미니/에어 공용)
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR/.."

PY=/usr/local/bin/python3
# MorningBrief 는 StoLab/ 아래 형제 저장소. scripts/ → OptGauge/ → StoLab/
STOLAB_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MB="$STOLAB_ROOT/MorningBrief/scripts"
LOG_DIR="output/logs"; mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/daily_$(date +%Y%m%d).log"

on_error() {
  # [2026-12-11] load_env() 누락으로 GMAIL_USER 미설정 → 알림 자체가 조용히 실패했다
  # (12-10 실측: "에러 알림 메일 발송 실패: 환경변수 GMAIL_USER ..."). send_report.py 는
  # 스스로 load_env() 를 부르지만 send_error_alert 는 부르지 않는다.
  # 로그 마지막 몇 줄(실패 사유)을 본문에 싣는다 — '<' 등은 HTML 이스케이프.
  "$PY" - "$MB" "$PWD/$LOG" <<'ALERT' || true
import html, sys
sys.path.insert(0, sys.argv[1])
from lib.env_loader import load_env
from lib.email_sender import send_error_alert
load_env()
log = sys.argv[2]
try:
    tail = [l.rstrip() for l in open(log, encoding="utf-8").read().splitlines()[-6:] if l.strip()]
except Exception:
    tail = []
send_error_alert("OptGauge 일일 파이프라인 실패",
                 [html.escape(f"단계별 로그: {log}")] + [html.escape(l) for l in tail])
ALERT
}
trap on_error ERR

{
  echo "=== OptGauge daily $(date '+%F %T') ==="
  # 준비 대기 (2026-12-11 Kane 승인 — 종전 '게이지 < 옵션 parquet' 가드 대체).
  # 기준 = 오늘 직전 거래일. LLV 08:01 배치가 KRX 지연으로 늦게 끝나는 날을 기다린다
  # (OPTGAUGE_WAIT_UNTIL 기본 10:00). 종전 가드는 둘이 똑같이 하루 늦으면 통과해
  # 12-11 아침에 12-09 보고가 나갔다. 상세: optgauge/readiness.py 머리 주석.
  # 미도달·stale 이면 비0 종료 → ERR trap → on_error 알림.
  "$PY" scripts/wait_ready.py
  "$PY" scripts/narrate_daily.py
  "$PY" scripts/send_report.py
  # [2026-08-25 Kane 승인] YZ 병행 관측 대장 (개선 8 W6 · 명세서 v0.3 §4-2).
  # 도입 시(2026-08-07) 배치에 안 엮여 소급 1회만 적재되고 그 뒤로 갱신이 멈춰 있었다.
  # ⚠ 발송 **뒤**에 두고 실패를 삼킨다 — 이건 병행 판정용 관측 자료이지 보고 체인의
  #    일부가 아니다. 여기서 죽어도 메일은 이미 나갔고, ERR trap 오알림도 막는다.
  #    전 기간 멱등 재계산이라 하루 걸러도 다음 실행이 복원한다 (fwd_* 는 시간이 채움).
  # ⚠ 한시적 — 병행 종료 판정(v0.3 §11-3) 후 이 블록과 스크립트를 함께 제거할 것.
  "$PY" scripts/yz_parallel_log.py \
    || echo "⚠ yz_parallel_log 실패 — 보고 체인 영향 없음 (다음 실행이 복원)"
  # 스마트머니 판정 채점 대장 (2026-12-23 케인) — 발송 뒤, 실패해도 보고 체인에 영향 없음
  "$PY" scripts/smart_log.py \
    || echo "⚠ smart_log 실패 — 보고 체인 영향 없음 (다음 실행이 복원)"
  # [2026-08-06 Kane 결정] 저녁 잠정 체인 폐지 — verify_provisional /
  # check_provisional_stale 단계 제거 (scripts/archive/ 로 이동).
  # 근거: 12거래일 실측에서 KIS 잠정 IV 가 KRX 확정과 계통적으로 달랐다
  # (ATM_IV 중앙 6.7%p·최대 26.8%p, TS_diff 12/12일 임계 초과, Skew 부호 반전 6일).
  # 정정 메일이 상시 발송되는 상태였고, OI·PCR 만 완전 일치였다.
  echo "=== 완료 $(date '+%F %T') ==="
} >> "$LOG" 2>&1
