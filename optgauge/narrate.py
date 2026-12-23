"""Layer C — 서술 (지표명세서 §7).

원칙 (2026-12-23 케인): 스마트머니가 시장을 어떻게 보는지로 읽고, 과거 성적으로 확인된 만큼만 방향에 무게를 싣는다
(optgauge.smart — 헤지 → 베팅 → 기계적 → 무게). 게이지 상세는 관측 사실만 적는다.
채점한 적 없는 '방향 가설 ①②③' 나열은 뺐다. 매매 권고는 하지 않는다.
이 모듈은 해석노트 함정 1~13 을 자동 가드로 번역한 규칙 엔진이다 —
각 가드의 근거는 docs/해석노트.md 의 해당 함정 번호를 따른다.
(함정 11 = 잠정본 잔존은 서술이 아니라 scripts/check_provisional_stale.py 담당,
 함정 12 = 비율 지표의 분모 이동은 설계 규율이라 특정 가드가 아닌 지표 정의에 반영됨)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from optgauge.metrics import CPGAP_NEXT_GATE, second_thursday
from optgauge import smart

# ── 가드 임계 (해석노트 근거) ─────────────────────────────
ROLL_GUARD_DAYS = 5    # 함정 1: 롤/만기 전후 ±5거래일 OI 계열 왜곡 후보
OI_DGAP_NOTE = 5.0     # G4: |Δ(OI 중심 괴리)| ≥ 5%p → 스팟 주도여도 경고 병기 (실측 상위 2.1%).
                       # 평상시 |Δ괴리| 중앙 0.64%p · 90%ile 2.13%p (2026-07-29, n=2,7xx)
DTE_GUARD = 7          # 함정 5: 잔존 ≤7일 TS 는 만기근접 왜곡 후보
TS_COND_DIVERGE = 15.0  # G3: 조건부 vs 무조건부 백분위 괴리 임계 (2026-07-29 신설).
                        # 실측 분포(n=2,752): 중앙 2.2 · 90%ile 9.5 · 최대 22.3 → 15 에서 5.8% 발화.
                        # 더 중요한 것은 **플래그 경계를 사이에 두고 갈리는 경우**(4.4%) — 별도 처리.
FLAG_LO, FLAG_HI = 5.0, 95.0  # normalize 플래그 경계 미러 (판정 갈림 감지용)
SHOCK_LOOKBACK = 20    # 함정 7: 직전 20거래일(=RV20 윈도) 내 쇼크 → 후행 잔상
SHOCK_RET = 3.0        # 함정 7: 쇼크 판정 — 지수 일간 |수익률| ≥ 3%
YZ_NARR_WINDOW = 20    # 개선 8: YZ 창 (metrics.YZ_WINDOW 와 동일해야 함 — 창 이탈 고지용)
YZ_EXIT_RET = 5.0      # 창 이탈 고지 임계 — |일간 수익률| ≥ 5% (명세서 v0.3 함정 ⓑ).
                       # SHOCK_RET(3%)보다 높게 잡은 이유: 3% 는 2026 레짐에서 너무 흔해
                       # 매일 고지가 뜬다 ("매일 말하는 게이지는 노이즈 발생기").
SHOCK_DIV = 10.0       # 함정 7: 쇼크 판정 — |ΔATM_IV| ≥ 10%p
REGIME_SAT = 95.0      # §6: P_full ≥ 95 → 레짐 포화, 해석 주축 = 롤60·Z
CPGAP_GATE = 8.0       # 함정 8: 차월 ATM C/P 괴리 ≥ 8%p → 저유동 산출 왜곡 후보 (초안 임계 —
                       # 실측: 정상 근월 1~4%p, 2026-07-10 왜곡일 차월 18.4%p. 백필 후 분포로 조정)
BASIS_NOTE = 5.0       # G5: |VK−ATM| ≥ 5%p → 스마일 프리미엄 관측 병기 (초안 임계).
                       # 개선 1 이후로는 백분위가 주(主), 이 절대 임계는 백분위 미가용 시 폴백.
BF_BASIS_DIVERGE = 45.0  # G2: BF vs basis 롤60 백분위 괴리 임계 (초안).
                         # 실측 분포(2026-07-29, n=1,719)의 80%ile = 46.7 → 45 채택.
                         # ⚠ 두 지표의 백분위 상관은 +0.27 에 불과해 **평상시에도 25%ile포인트쯤은
                         # 벌어진다**(중앙값 22.7). 임계를 낮게 잡으면 매일 울리는 노이즈가 된다 —
                         # "오늘 특기사항 없음이 가장 흔해야 한다"(CLAUDE.md) 원칙 위배.
DIV_SPIKE = 10.0       # G5: |ΔATM_IV| ≥ 10%p 인 날은 basis 가 기계적으로 눌린다 —
                       # 실측(2026-07-29, n=14): ΔATM_IV>+10%p 구간의 basis 롤60 중앙 5.8%ile,
                       # 음수비율 50% vs 평상시(|ΔATM|≤2%p) 중앙 48%ile·음수 1.6%.
                       # corr(ΔATM_IV, basis) = −0.33. 무조건부 백분위만으로 판정 금지.
                       # ⚠ 2026-07-21 을 KIS 잠정 → KRX 확정본으로 교체 후 재측정한 값
                       # (교체 전 n=15·중앙 5.0%ile·음수 53% 는 오염 수치 — 해석노트 함정 11)
BASIS_GUARD_PCT = 20.0  # G5: basis 조건부 가드 발화 문턱 (롤60 하위) — DIV_SPIKE 와 AND 조건.
                        # 단독으로는 쓰지 않으므로 느슨해도 무방 (실측 결합 발화율 0.5%)
BASIS_BIAS_NOTE = 2.0   # 함정 13 (개선 6, 2026-08-04): |naive − adj| = 만기왜곡분이 이 값을 넘으면
                        # 고지. 왜곡분 ≈ (1−w)×TS_diff 이므로 평상시(|TS_diff| 중앙 ~0.5)엔 거의
                        # 안 울리고, 2026 극단 레짐(2026-08-03 −11.16%p)에서만 발화한다.


# ── 포맷 헬퍼 ─────────────────────────────────────────────
def _fin(v) -> bool:
    """None-안전 유한성 (구버전 데이터에 없는 컬럼은 row.get → None)."""
    try:
        return v is not None and np.isfinite(v)
    except TypeError:
        return False


def _f(v, fmt="{:.2f}", na="—"):
    return fmt.format(v) if _fin(v) else na


def _pcts(row, m, sample_note: str = ""):
    """백분위 묶음 문자열 — **롤60 · 롤250** 만 (Z 는 2026-12-23 문장 간결화 때 뺐다. 컬럼은 그대로).

    [2026-08-28 Kane] 게이지 상세에서 **전체기간 항(P_full)을 표시하지 않는다**.
    "롤60·롤250까지면 충분" — 2026 극단 레짐에서 전체기간 백분위는 연중 포화라
    (CLAUDE.md 핵심 결정) 매 줄에 붙는 95~99%ile 이 정보가 아니라 소음이었다.
    ⚠ **산출은 그대로다** (normalize 는 P_full 을 계속 만든다) — 표시만 끈다.
      대시보드 히트맵 등 다른 소비자가 컬럼을 읽고, 요약 첫 줄의 레짐 포화 판정
      (`_headline` REGIME_SAT)도 P_full 을 계속 쓴다. 여기서 지우는 것은 서술뿐.
    ⚠ 종전에는 `{m}__P_full` 컬럼 부재를 신호로 삼아 전체 항을 생략했다 (개선 8,
      2026-08-07 — PCT_FULL_EXCLUDE). 이제 전 지표가 같은 형식이므로 그 분기는
      사라졌지만, 짧은 표본을 고지하는 sample_note 는 그대로 살아 있다.
    """
    p60, p250 = row.get(f"{m}__P_roll60"), row.get(f"{m}__P_roll250")
    s = f"롤60 {_f(p60, '{:.0f}')}%ile · 롤250 {_f(p250, '{:.0f}')}%ile"
    return f"{s}, {sample_note}" if sample_note else s


def _flag(row, m, label: bool = False):
    fl = row.get(f"{m}__flag")
    if not (isinstance(fl, str) and fl):
        return ""
    return f" **[{m} {fl}]**" if label else f" **[{fl}]**"


# ── 상태 판별 헬퍼 ────────────────────────────────────────
def _days_since_roll(df: pd.DataFrame, i: int) -> int | None:
    """마지막 롤(신월물 시작)로부터의 거래일 수 (롤일=0)."""
    for k in range(i, max(i - 40, -1), -1):
        if bool(df.at[k, "roll_flag"]):
            return i - k
    return None


def _neg_streak(df: pd.DataFrame, i: int, col: str) -> int:
    n = 0
    for k in range(i, -1, -1):
        v = df.at[k, col]
        if np.isfinite(v) and v < 0:
            n += 1
        else:
            break
    return n


def _recent_shock(df: pd.DataFrame, i: int) -> tuple[str, int] | None:
    """함정 7 — 당일 포함 직전 SHOCK_LOOKBACK 거래일 내 가장 최근 쇼크 (설명, 경과 거래일).

    당일 급변도 포함 (당일 수익률도 RV 윈도 안). 최신 쇼크부터 탐색.
    """
    lo = max(i - SHOCK_LOOKBACK, 1)
    for k in range(i, lo - 1, -1):
        if (df.at[k, "Date"] - df.at[k - 1, "Date"]) > pd.Timedelta(days=12):
            continue  # 함정 4: 갭 가로지른 수익률 무시
        s0, s1 = df.at[k - 1, "S"], df.at[k, "S"]
        ret = (s1 / s0 - 1) * 100 if np.isfinite(s0) and np.isfinite(s1) and s0 > 0 else np.nan
        div = df.at[k, "dATM_IV"]
        if np.isfinite(ret) and abs(ret) >= SHOCK_RET:
            return f"{df.at[k, 'Date'].strftime('%m/%d')} 지수 {ret:+.1f}%", i - k
        if np.isfinite(div) and abs(div) >= SHOCK_DIV:
            return f"{df.at[k, 'Date'].strftime('%m/%d')} ΔIV {div:+.1f}%p", i - k
    return None


def _col_rising(df: pd.DataFrame, i: int, col: str, days: int = 5) -> bool | None:
    """컬럼이 최근 days 거래일간 상승 중인가."""
    if i - days < 0 or col not in df.columns:
        return None
    a, b = df.at[i - days, col], df.at[i, col]
    return bool(b > a) if np.isfinite(a) and np.isfinite(b) else None


def _rv_rising(df: pd.DataFrame, i: int, days: int = 5) -> bool | None:
    """RV20 이 최근 days 거래일간 상승 중인가 (실현변동 진행형 판별)."""
    return _col_rising(df, i, "RV20", days)


def _is_expiry_day(df: pd.DataFrame, i: int) -> bool:
    """함정 9 — 보고일이 만기 거래일인가 (둘째 목요일, 휴장 시 직전 거래일)."""
    d = df.at[i, "Date"]
    E = pd.Timestamp(second_thursday(f"{d.year}{d.month:02d}"))
    gap = (E - d).days
    if gap == 0:
        return True
    if 0 < gap <= 2 and i + 1 < len(df) and df.at[i + 1, "Date"] > E:
        return True  # 만기일 휴장 → 직전 거래일이 만기 거래일
    return False


def vrp_state(df: pd.DataFrame, i: int) -> tuple[str, str]:
    """함정 7 — VRP 음전환의 3상태 판별: (상태, 근거 설명).

    선행:   룩백 내 쇼크 없음 → 조기경보 후보
    진행중: 최근 쇼크 경과 ≤5거래일 → 쇼크 한복판 (잔상·경보 성분 혼재)
    후행:   쇼크 경과 >5거래일 — RV20 하락 중이면 잔상 후보, 상승 중이면 실현변동 지속
    """
    shock = _recent_shock(df, i)
    if shock is None:
        return "선행", f"당일 포함 {SHOCK_LOOKBACK}거래일 내 쇼크 없음"
    desc, age = shock
    if age <= 5:
        return "진행중", f"최근 쇼크 {desc}, 경과 {age}거래일"
    rising = _rv_rising(df, i)
    if rising:
        return "진행중", f"쇼크 {desc} 경과 {age}거래일이나 RV20 상승 지속"
    return "후행", f"쇼크 {desc} 경과 {age}거래일, RV20 하락/정체"


# ── 게이지별 서술 ─────────────────────────────────────────
def _liquidity_lines(row) -> list[str]:
    """유동성 대리지표 (개선 5 대체안, 2026-07-29).

    호가·LP 잔량 이력은 KIS 로 소급 불가(REST 호가 TR 에 날짜 인자 없음, 웹소켓은 실시간 전용)
    → 가진 데이터로 유일하게 쓸 수 있는 대리지표가 CPgap_front 다.
    근월 ATM 은 **가장 촘촘해야 할 지점**이라 여기서 콜·풋 IV 가 벌어지면 가격 마찰 신호.

    ⚠ 정규화 금지 — CPgap/ATM_IV 로 나누면 급락일 중앙이 0.046 vs 평상 0.080 으로
      **신호가 뒤집힌다**(명세서 G1-2). CPgap 은 IV 수준에 비례하지 않는 절대 마찰량이다.
    """
    if "CPgap_front" not in row.index:
        return []
    cg = row.get("CPgap_front")
    if not _fin(cg):
        return []
    L = [f"- 근월 ATM 콜·풋 IV 괴리 **{cg:.1f}%p** ({_pcts(row, 'CPgap_front')}){_flag(row, 'CPgap_front')}"]
    fl = row.get("CPgap_front__flag")
    if isinstance(fl, str) and "HIGH" in fl:
        L.append("- 관측: 근월 ATM 가격 마찰 확대 (원인 미확인)")
    return L


def _yz_lines(df, i, row) -> list[str]:
    """개선 8 — on_share(밤/낮 분해) 서술 + 가드 (명세서 v0.3 §8-1).

    이 개선의 고유 산출물은 총량(YZ20)이 아니라 **분해**다. YZ20 은 기존 RV20 과
    상관 0.979 로 평상시 같은 선을 그리지만, on_share 는 어디에도 없던 축이다.
    """
    if "on_share" not in row.index:
        return []
    L = []
    note = _yz_sample_note(df)
    # [2026-08-28] 창구 설명(밤/낮 분해의 정의 · TIGER 200 채택 근거)은 매일 같은
    # 상수문이라 서술에서 뺐다 — 정본은 명세서 v0.3 §3.
    L.append(f"- 오버나이트 비중 **{_f(row.get('on_share'), '{:.1f}')}%** "
             f"({_pcts(row, 'on_share', note)})")

    # VRP 와 VRP_YZ 의 부호가 갈리는 날에만 고지 (실측 불일치율 24.5% — 정상 출력 원칙상
    # 일치일엔 침묵). 실현 다리를 무엇으로 재느냐가 판정을 뒤집는 날이라는 뜻이다.
    v, vy = row.get("VRP"), row.get("VRP_YZ")
    if _fin(v) and _fin(vy) and (v < 0) != (vy < 0):
        L.append(f"- ⚠ 가드: VRP {v:+.1f}%p · VRP_YZ {vy:+.1f}%p 부호 엇갈림 — "
                 "재는 방식에 따라 보험료가 싸다·비싸다가 뒤집히는 날")

    exit_line = _yz_window_exit(df, i)
    if exit_line:
        L.append(exit_line)
    return L


def _yz_sample_note(df) -> str:
    """YZ 백분위의 표본 범위 고지 (함정 ⓔ) — 하드코딩 대신 실제 첫 유효일에서 유도."""
    if "YZ20" not in df.columns:
        return ""
    valid = df.loc[df["YZ20"].notna(), "Date"]
    if valid.empty:
        return ""
    return f"{pd.Timestamp(valid.iloc[0]):%Y-%m} 이후 표본"


def _yz_window_exit(df, i) -> str | None:
    """창 20 안의 급변일이 언제 빠지는지 (함정 ⓑ — 소표본 민감성).

    창 20에서 극단일 1일이 빠질 때 YZ20 이 계단식으로 떨어진다. 그 하락은 '변동성이
    진정됐다'가 아니라 **계산식의 창 이동**이므로 미리 고지한다.

    ⚠ 근사다 — 실제 창은 ETF 시계열 기준이고 여기서는 게이지 행(옵션 거래일)으로 센다.
      둘은 같은 KRX 거래일이라 통상 일치하나, 옵션 수집 갭이 있으면 어긋난다.
    """
    if "S" not in df.columns:
        return None
    lo = max(i - YZ_NARR_WINDOW + 1, 1)
    hits = []
    for k in range(lo, i + 1):
        s0, s1 = df.at[k - 1, "S"], df.at[k, "S"]
        if not (_fin(s0) and _fin(s1) and s0 > 0):
            continue
        r = (s1 / s0 - 1) * 100
        if abs(r) >= YZ_EXIT_RET:
            hits.append((df.at[k, "Date"], r, YZ_NARR_WINDOW - (i - k)))
    if not hits:
        return None
    d, r, left = max(hits, key=lambda h: abs(h[1]))   # 가장 큰 급변일 하나만
    return (f"- 가드: {pd.Timestamp(d):%m-%d} 지수 {r:+.1f}% 급변일이 약 {left}거래일 뒤 계산 구간에서 빠짐 — "
            "그때 YZ20 급락은 진정이 아니라 계산 구간 이동")


def _g1(df, i, row) -> list[str]:
    L = [f"### G1 — IV 수준·변화 (시장이 예상하는 지수 변동성){_flag(row, 'ATM_IV', True)}{_flag(row, 'VRP', True)}{_flag(row, 'VRP_fast', True)}{_flag(row, 'YZ20', True)}{_flag(row, 'on_share', True)}"]
    iv = row["ATM_IV"]
    monthly = iv / np.sqrt(12) if np.isfinite(iv) else np.nan
    L.append(f"- ATM IV **{_f(iv, '{:.1f}')}%** ({_pcts(row, 'ATM_IV')}) · "
             f"전일 대비 {_f(row.get('dATM_IV'), '{:+.1f}')}%p · 한 달 ±{_f(monthly, '{:.1f}')}%")
    # 개선 8 (2026-08-07): YZ20 병기. **VRP 의 주(主)는 RV20** — YZ 는 참고값이다
    # (개선 6 에서 basis_adj 를 주로 둔 것과 반대 방향인데 의도적: basis 는 naive 쪽의
    #  기계적 편향이 입증됐고, 여기는 아직 그 증거가 없다. 60거래일 병행이 증거를 만든다).
    yz_txt = f" / YZ20 {_f(row.get('YZ20'), '{:.1f}')}" if "YZ20" in row.index else ""
    vrp_yz = f" (VRP_YZ {_f(row.get('VRP_YZ'), '{:+.1f}')}%p)" if "VRP_YZ" in row.index else ""
    L.append(f"- RV20 {_f(row['RV20'], '{:.1f}')} / RV_fast {_f(row['RV_fast'], '{:.1f}')}{yz_txt} → "
             f"VRP **{_f(row['VRP'], '{:+.1f}')}%p** / VRP_fast {_f(row['VRP_fast'], '{:+.1f}')}%p{vrp_yz}")
    L += _yz_lines(df, i, row)
    L += _liquidity_lines(row)

    # 급변일 IV 무반응 관측 (2026-07-13 실측: -9.9% 급락에 ΔIV +0.4%p — 레벨 포화 레짐 지문 후보)
    if i > 0 and (row["Date"] - df.at[i - 1, "Date"]) <= pd.Timedelta(days=12):
        s0, s1 = df.at[i - 1, "S"], row["S"]
        ret = (s1 / s0 - 1) * 100 if np.isfinite(s0) and np.isfinite(s1) and s0 > 0 else np.nan
        div = row.get("dATM_IV")
        if np.isfinite(ret) and abs(ret) >= SHOCK_RET and np.isfinite(div) and abs(div) < 2.0:
            L.append(f"- 관측: 지수 {ret:+.1f}% 급변에도 IV {div:+.1f}%p — 반응 미미")

    vrp = row["VRP"]
    if np.isfinite(vrp) and vrp < 0:
        streak = _neg_streak(df, i, "VRP")
        state, why = vrp_state(df, i)
        if state == "후행":
            L.append(f"- ⚠ 가드: VRP 음전환 {streak}거래일째 ({why}) "
                     f"— 지난 쇼크의 잔상, 참고만")
        elif state == "진행중":
            L.append(f"- ⚠ 가드: VRP 음전환 {streak}거래일째 ({why}) "
                     f"— **쇼크 진행 중·직후**")
        else:
            L.append(f"- ⚠ 가드: VRP 음전환 {streak}거래일째 ({why}) "
                     f"— **조기경보 가능성** (쇼크 2~4주 전 출현 사례 2회)")
        if _is_expiry_day(df, i):
            L.append("- 가드: 만기일 — IV·VRP 하락에 만기 효과 섞임")
        rvf = _col_rising(df, i, "RV_fast")
        if rvf is not None:
            L.append(f"- 교차확인: RV_fast 5거래일 {'상승 — 실제 변동 다시 확대' if rvf else '하락 — 쇼크 여진 감소'}")
    elif np.isfinite(vrp):
        L.append("- VRP 양수 — 보험료가 실제 변동보다 비싼 통상 상태")
    return L


def _g2(df, i, row) -> list[str]:
    L = [f"### G2 — 스큐 (풋−콜 IV 차 — 하방 보험의 상대 가격){_flag(row, 'Skew', True)}"]
    L.append(f"- Skew **{_f(row['Skew'], '{:.1f}')}%p** ({_pcts(row, 'Skew')}) · IV 대비 {_f(row.get('Skew_norm'))}")
    # BF — 양 날개 볼록도 (개선 2, 2026-07-29). Skew(=−RR)는 좌우 '차이'만 보므로
    # 양 날개가 함께 움직이는 변화를 원리적으로 못 본다. "양극단 프리미엄"의 측정치는 BF.
    bf = row.get("BF_05s")
    if "BF_05s" in row.index:   # 구버전 산출본에는 없음 → 줄 자체를 생략
        L.append(f"- 양 날개(BF) **{_f(bf, '{:+.1f}')}%p** ({_pcts(row, 'BF_05s')})"
                 f"{_flag(row, 'BF_05s')} · 전일 대비 {_f(row.get('dBF_05s'), '{:+.1f}')}")
        # 교차검증은 **백분위**로 한다 (원값 부호가 아니라). BF 와 basis 는 단위·스케일이
        # 다르므로 부호 일치는 정보가 거의 없다 — 실제로 2026-07-28 은 부호는 같았으나
        # 롤60 백분위가 28 vs 3 으로 갈렸다 (±0.5σ 안쪽은 평범, 원격 꼬리만 얇음).
        # 개선 6 (2026-08-04): 비교 상대를 **만기조정 basis** 로 교체 (ATM 축 정렬).
        # 개선 7 (2026-08-04): 비교 주체도 **BF_blend30** 으로 교체 (날개 축 정렬).
        #   → 두 축이 모두 맞으면 남는 괴리는 '±0.5σ 안쪽 두 점 vs 전 행사가 적분'
        #     이라는 **설계상의 차이만** 남는다. 이제서야 원격 꼬리 해석이 가능해진다.
        # 차월 저유동일(CPgap_next≥8%p)은 BF_blend30 이 결측 → 근월 BF 폴백 + 축 미정렬 고지.
        basis = row.get("VK_basis_adj")
        pv = row.get("VK_basis_adj__P_roll60")
        aligned = bool(row.get("BF_blend30_ok")) and _fin(row.get("BF_blend30"))
        if aligned:
            wing, pb = row.get("BF_blend30"), row.get("BF_blend30__P_roll60")
            wlabel = "30일 날개"
        else:
            wing, pb = bf, row.get("BF_05s__P_roll60")
            wlabel = "근월 날개"
        if _fin(wing) and _fin(basis) and _fin(pb) and _fin(pv):
            head = (f"- 꼬리 두께(롤60): {wlabel} {wing:+.1f}%p ({pb:.0f}%ile) · "
                    f"전 행사가 {basis:+.1f}%p ({pv:.0f}%ile) — ")
            if abs(pb - pv) < BF_BASIS_DIVERGE:
                L.append(head + "두 기준 일치")
            else:
                why = ("차월 거래 부족, 꼬리 판단 보류" if not aligned
                       else f"먼 꼬리가 가까운 날개보다 {'얇음' if pv < pb else '두꺼움'}")
                L.append(head + f"**⚠ {abs(pb - pv):.0f}%ile포인트 차이** — {why}")
        if not aligned and _fin(row.get("CPgap_next")):
            L.append(f"- ⚠ 가드: 차월 ATM 콜·풋 IV 괴리 {row['CPgap_next']:.1f}%p — 차월 거래 부족, 꼬리 두께 비교 신뢰도 낮음")
    z = row.get("Skew__Z")
    if _fin(z) and abs(z) >= 1.5:
        d = "확대" if z > 0 else "축소"
        dp, dc = row.get("dIV_put05s"), row.get("dIV_call05s")
        if _fin(dp) and _fin(dc):
            dsk = dp - dc  # 당일 스큐 변화 = 다리 합 (Z 부호와 무관하게 다리에서 직접 유도 — 자기모순 방지)
            d = "확대" if dsk > 0 else "축소"
            lead_put = abs(dp) >= abs(dc)
            lead = ("풋IV " + ("상승" if dp > 0 else "하락")) if lead_put else ("콜IV " + ("상승" if dc > 0 else "하락"))
            L.append(f"- 스큐 {d} — **{lead} 주도** (풋 {dp:+.1f} / 콜 {dc:+.1f})")
        else:
            L.append(f"- ⚠ 가드: 스큐 {d} 급변 — 풋·콜 중 어느 쪽 움직임인지 미확인")
    return L


def _g3(df, i, row) -> list[str]:
    L = [f"### G3 — 기간구조 (차월−근월 IV 차 — 음수면 단기 불안){_flag(row, 'TS_diff', True)}"]
    dte = row.get("Front_DTE")
    L.append(f"- TS_diff **{_f(row['TS_diff'], '{:+.1f}')}%p** ({_pcts(row, 'TS_diff')}) · **잔존 {_f(dte, '{:.0f}')}일**")
    # 조건부 백분위 (개선 4, 2026-07-29) — 무조건부 백분위는 만기근접 기계 효과와
    # 진짜 단기 스트레스를 섞는다. 같은 DTE 대(帶)의 과거만 대비한 위치를 병기한다.
    pc, bk = row.get("TS_diff__P_cond"), row.get("TS_diff__cond_bucket")
    pfull = row.get("TS_diff__P_full")
    if _fin(pc) and isinstance(bk, str) and _fin(pfull):
        gap = abs(pc - pfull)
        # 2단 판정: ① 플래그 경계(5/95)를 사이에 두고 갈리면 = 판정 자체가 뒤집히는 경우
        #           ② 그 외엔 괴리 크기만 (실측 90%ile = 9.5 → 임계 15)
        straddle = ((pfull <= FLAG_LO) != (pc <= FLAG_LO)) or ((pfull >= FLAG_HI) != (pc >= FLAG_HI))
        if straddle:
            tail = (f" — **⚠ 판정 갈림**: 전체 기준 {'극단' if (pfull <= FLAG_LO or pfull >= FLAG_HI) else '평범'}"
                    f" / 같은 잔존 기준 {'극단' if (pc <= FLAG_LO or pc >= FLAG_HI) else '평범'}. 같은 잔존 기준 우선")
        elif gap >= TS_COND_DIVERGE:
            tail = f" — 전체 기준과 {gap:.0f}%ile포인트 차이, 일부는 만기 효과 가능성"
        else:
            tail = " — 만기 영향 작음"
        # [2026-08-28] 무조건부(전체기간) 백분위는 **표시하지 않는다** — 판정에는 계속
        # 쓴다(straddle·gap 이 pfull 로 계산된다). 화면에 두 숫자를 나란히 두면 어느
        # 쪽을 읽어야 하는지가 매번 헷갈렸고, 답은 항상 '조건부'다.
        L.append(f"- 같은 잔존일수({bk}) 대비 **{pc:.0f}%ile**" + tail)
    if _fin(dte) and dte <= DTE_GUARD:
        L.append(f"- ⚠ 가드: 잔존 {DTE_GUARD}일 이하 — 만기 근접으로 값이 널뜀, 신뢰도 낮음")
    cpn, cpf = row.get("CPgap_next"), row.get("CPgap_front")
    if _fin(cpn) and cpn >= CPGAP_GATE:
        L.append(f"- ⚠ 가드: 차월 ATM 콜·풋 IV 괴리 **{cpn:.1f}%p** (근월 {_f(cpf, '{:.1f}')}%p) — "
                 "차월 거래 부족, TS_diff 신뢰도 낮음")
    z = row.get("TS_diff__Z")
    if _fin(z) and abs(z) >= 1.5:
        dn, dx = row.get("dATM_IV"), row.get("dATM_IV_next")
        if _fin(dn) and _fin(dx):
            leg = "근월" if abs(dn) >= abs(dx) else "차월"
            L.append(f"- 기간구조 변화 — **{leg} 주도** (근월 {dn:+.1f} / 차월 {dx:+.1f})")
    return L


def _oi_drift_lines(df, i, row) -> list[str]:
    """개선 3 (2026-07-29) — Δ(OI 중심 괴리)를 포지션 성분 / 스팟 성분으로 분해 서술.

    괴리 gap = C/S − 1 이므로 OI 분포 C 가 그대로여도 지수 S 가 움직이면 gap 이 변한다.
    급변일의 '바벨'이 실제 포지션 이동인지 스팟 이동의 잔상인지를 갈라 준다.
    """
    if "OI_center_call_pos" not in row.index:
        return []          # 구버전 산출본 — 줄 생략
    out, verdicts = [], []
    big_dgap = 0.0
    for side, kor in (("call", "콜"), ("put", "풋")):
        pos, spot = row.get(f"OI_center_{side}_pos"), row.get(f"OI_center_{side}_spot")
        if not (_fin(pos) and _fin(spot)):
            continue
        tot = pos + spot
        big_dgap = max(big_dgap, abs(tot) * 100)
        share = abs(spot) / (abs(pos) + abs(spot)) * 100 if (abs(pos) + abs(spot)) > 0 else np.nan
        lead = "스팟" if abs(spot) > abs(pos) else "포지션"
        verdicts.append(lead)
        out.append(f"  - {kor} {tot:+.1%} = 포지션 {pos:+.1%} + 지수 {spot:+.1%} (지수 몫 {_f(share, '{:.0f}')}%)")
    if not out:
        return []
    # [2026-08-28] 'gap = C/S − 1 이라 지수가 움직이면…' 정의 설명은 매일 같은 상수문이라
    # 제거. 헤더는 하위 불릿(콜·풋)의 부모 자리를 지키는 최소 형태만 남긴다 —
    # report_layout.parse_report 가 `  - ` 를 직전 `- ` 항목에 접어 넣으므로 헤더를
    # 통째로 지우면 분해 줄이 엉뚱하게 'OI 중심 괴리' 줄에 달라붙는다.
    head = ["- **OI 중심 이동**:"]
    # ⚠ 결론줄 발화 규칙 (2026-07-29 실측): **스팟 주도가 정상 상태**다 —
    # 콜 82.0% / 풋 78.7% 의 날에 스팟이 주도하고, |등락|<0.5% 인 평온한 날조차
    # 스팟 비중 중앙 67.1%. 따라서 "스팟 주도"를 결론으로 매일 외치면 노이즈 발생기가 된다.
    # 특기사항은 그 반대 = **포지션 주도**(콜·풋 동시 13.1%), 그리고 스팟 주도이면서
    # 괴리 변화 자체가 커서 오독 위험이 큰 날(|Δ괴리| ≥ 5%p, 2.1%) 뿐.
    tail = []
    if verdicts and all(v == "포지션" for v in verdicts):
        # ⚠ 함정 1 교차: 포지션 주도일은 롤 근처에 몰린다 (롤 ≤5일 46.9% vs 기준선 29.2%,
        # 2026-07-29 실측). 만기 통과로 한 월물 OI 가 통째로 사라지는 것을 '재배치'로
        # 읽으면 안 된다. 롤 근접 제외 시 포지션 주도는 13.1% → 9.8% 로 줄어든다.
        dsr = _days_since_roll(df, i)
        near_roll = dsr is not None and dsr <= ROLL_GUARD_DAYS
        tail = ["  - ⇒ **⚠ 포지션 재배치 가능성** — 지수 이동으로 설명 안 됨 (매수·매도 방향은 알 수 없음)"
                + (f". 단 롤 후 {dsr}거래일 — 만기 정리 효과일 수 있어 신뢰도 낮음" if near_roll else "")]
    elif verdicts and all(v == "스팟" for v in verdicts) and _fin(big_dgap) and big_dgap >= OI_DGAP_NOTE:
        tail = [f"  - ⇒ ⚠ {big_dgap:.1f}%p 이동은 거의 전부 지수가 움직인 결과 — 포지션 재배치 아님"]
    return head + out + tail


def _g4(df, i, row) -> list[str]:
    L = [f"### G4 — 미결제 분포 (옵션 계약 재고가 쌓인 곳){_flag(row, 'PCR_OI_all', True)}"]
    dte = row.get("Front_DTE")
    L.append(f"- PCR(전월물) **{_f(row['PCR_OI_all'])}** ({_pcts(row, 'PCR_OI_all')}) · "
             f"OI {_f(row.get('OI_total'), '{:,.0f}')} ({_f(row.get('dOI_total_pct'), '{:+.1f}')}%) · "
             f"만기 D-{_f(dte, '{:.0f}')}")
    L.append(f"- 지수 대비 OI 중심: 콜 {_f(row.get('OI_center_call_gap'), '{:+.1%}')} / "
             f"풋 {_f(row.get('OI_center_put_gap'), '{:+.1%}')} · "
             f"상위 5개 집중도: 콜 {_f(row.get('OI_conc_call'), '{:.0%}')} / 풋 {_f(row.get('OI_conc_put'), '{:.0%}')}")
    L += _oi_drift_lines(df, i, row)
    dsr = _days_since_roll(df, i)
    if dsr is not None and dsr <= ROLL_GUARD_DAYS:
        L.append(f"- ⚠ 가드: 롤 후 {dsr}거래일 — OI·PCR 변화에 만기 교체 효과 섞임")
    # [2026-08-28] '고정 원칙(함정 6)' 줄 제거 — 값과 무관하게 매일 똑같이 나오던
    # 상수문이다. 원칙 자체는 폐기가 아니라 이관: 각주의 `docs/해석노트.md 함정 1~13`
    # 이 정본이고, 포지션 주도일에는 _oi_drift_lines 의 결론줄이 '방향 해석 금지'를
    # 그대로 다시 말한다 (발화일에만 — "매일 말하는 게이지는 노이즈 발생기").
    return L


def _g5(df, i, row) -> list[str]:
    L = [f"### G5 — VKOSPI (거래소 공식 변동성지수){_flag(row, 'VK', True)}"]
    L.append(f"- VK **{_f(row['VK'])}** ({_pcts(row, 'VK')}) · 전일 대비 {_f(row.get('dVK'), '{:+.2f}')}")
    if not _fin(row.get("VK")):
        L.append(f"- {MISSING_PREFIX}당일 VKOSPI 미수집 — VK·꼬리 보험료 판정 보류")
    basis = row.get("VK_basis")
    # 개선 6 (2026-08-04): **주(主) 서술은 만기조정 basis**.
    # VKOSPI 는 30 달력일 상수만기라 근월 잔존이 줄수록 무게중심이 차월로 옮겨간다 —
    # naive basis(VK−근월ATM)는 표면이 안 변해도 (1−w)×TS_diff 만큼 기계적으로 이동한다.
    adj = row.get("VK_basis_adj")
    w = row.get("Maturity_w")
    blend = row.get("ATM_blend30")
    bias = row.get("VK_basis_bias")
    if _fin(adj):
        L.append(f"- **꼬리 보험료(basis_adj) {_f(adj, '{:+.1f}')}%p** ({_pcts(row, 'VK_basis_adj')})"
                 f"{_flag(row, 'VK_basis_adj')} · 30일 ATM {_f(blend, '{:.1f}')}")
    # 개선 1 (2026-07-29): basis 에 다른 게이지와 동일한 백분위 체계 부여.
    # 종전에는 절대 임계(±BASIS_NOTE)만 있어 "이 레짐에서 이례적인가"를 판정할 수 없었다.
    L.append(f"- 만기 미조정(basis) {_f(basis, '{:+.1f}')}%p ({_pcts(row, 'VK_basis')}){_flag(row, 'VK_basis')}")
    # 만기왜곡분 고지 — 두 basis 가 크게 갈리는 날은 naive 를 신호로 읽으면 안 된다.
    if _fin(bias) and abs(bias) >= BASIS_BIAS_NOTE:
        L.append(f"- ⚠ 가드: 두 basis 차이 **{bias:+.1f}%p** 는 만기 구성에서 온 기계적 몫 — 만기 미조정 값은 꼬리 신호로 보지 않음")
    bp60 = row.get("VK_basis_adj__P_roll60")
    bflag = row.get("VK_basis_adj__flag")
    bflag = bflag if isinstance(bflag, str) else ""
    # 관측줄은 **기존 플래그 체계(95/5)에 묶는다** — 별도 임계를 새로 만들면 게이지마다
    # 규칙이 갈라진다. 실측 발화율 17.5% 로 다른 게이지와 동일 대역
    # (ATM_IV 20.4 · TS_diff 18.5 · VK 21.5 · VRP 18.2%). 2026-07-29 검증.
    if _fin(adj) and ("HIGH" in bflag or "LOW" in bflag):
        thick = "HIGH" in bflag
        L.append(f"- 관측: 꼬리 보험료 롤60 {_f(bp60, '{:.0f}')}%ile — {'두꺼운 쪽' if thick else '얇은 쪽'}")
    # 가드 — basis 는 ΔATM_IV 에 강하게 조건부다 (개선 1 적용 직후 실측으로 드러남).
    # ATM 이 튄 날 basis 가 낮은 것은 '꼬리가 얇아졌다'가 아니라 'ATM 이 올라갔다'의 거울상일 수 있다.
    div = row.get("dATM_IV")
    if _fin(div) and abs(div) >= DIV_SPIKE and _fin(bp60) and bp60 <= BASIS_GUARD_PCT:
        L.append(f"- ⚠ 가드: ATM IV {div:+.1f}%p 급변일 — 이런 날은 꼬리 보험료 하위권이 흔함 "
                 "(과거 14일 중앙 6%ile), 꼬리 신호로 보지 않음")
    elif _fin(adj) and abs(adj) >= BASIS_NOTE:
        thick = adj > 0
        L.append(f"- 관측: 꼬리 보험료 {adj:+.1f}%p — {'두꺼운 쪽' if thick else '얇은 쪽'}")
    if _is_expiry_day(df, i):
        dvk = row.get("dVK")
        if _fin(dvk) and dvk < 0:
            L.append(f"- ⚠ 가드: 만기일 VK {dvk:+.2f} — 만기 효과 가능성 (과거 만기일의 71%가 하락), 진정 신호로 보지 않음")
        else:
            L.append("- 가드: 만기일 — VK·VRP 변화에 만기 효과 섞임")
    return L


# ── 헤드라인·요약 ─────────────────────────────────────────
def _headline(df, i, row) -> str:
    parts = []
    if i > 0 and (row["Date"] - df.at[i - 1, "Date"]) <= pd.Timedelta(days=12):
        s0, s1 = df.at[i - 1, "S"], row["S"]
        if np.isfinite(s0) and np.isfinite(s1) and s0 > 0:
            r = (s1 / s0 - 1) * 100
            tag = " (급변)" if abs(r) >= SHOCK_RET else ""
            parts.append(f"KOSPI200 {_f(s1)} ({r:+.1f}%){tag}")
    pf, p60 = row.get("ATM_IV__P_full"), row.get("ATM_IV__P_roll60")
    if np.isfinite(pf) and pf >= REGIME_SAT:
        parts.append(f"IV 역대 최상위권 (전체 {pf:.0f}%ile) · 롤60 {_f(p60, '{:.0f}')}%ile")
    else:
        parts.append(f"ATM IV 전체 {_f(pf, '{:.0f}')}%ile · 롤60 {_f(p60, '{:.0f}')}%ile")
    return " · ".join(parts)


# 핵심 원천 결측 (2026-12-11 Kane 승인): LLV 의 KRX 수집이 실패한 날(12-10 VKOSPI)
# 게이지 행은 만들어지지만 원천 컬럼이 NaN 이다. 대시보드에 'nan' 이 수치처럼 찍히고
# 보고서에는 '—' 만 남아 결측인지 알 수 없었다 → 요약·해당 섹션·메일 제목에 명시한다.
# ⚠ 원천(입력) 컬럼만 본다 — BF_blend30 처럼 **설계상** 결측이 나는 파생 지표는 제외.
CORE_INPUTS = {"S": "KOSPI200", "ATM_IV": "ATM IV", "VK": "VKOSPI", "PCR_OI_all": "미결제(OI)"}
MISSING_PREFIX = "⚠ 결측: "


def missing_inputs(row) -> list[str]:
    """당일 행에서 비어 있는 핵심 원천의 표시명 목록."""
    return [label for col, label in CORE_INPUTS.items() if not _fin(row.get(col))]


def _summary_flags(row, metrics) -> str:
    fs = [f"{m} {row[f'{m}__flag']}" for m in metrics
          if isinstance(row.get(f"{m}__flag"), str) and row[f"{m}__flag"]]
    return " · ".join(fs) if fs else "플래그 없음"


# ── 본체 ──────────────────────────────────────────────────
METRICS = ["ATM_IV", "Skew", "TS_diff", "PCR_OI_all", "VK", "VRP", "VRP_fast",
           "VK_basis", "VK_basis_adj",            # 개선 1 (2026-07-29) · 개선 6 (2026-08-04)
           "BF_05s", "BF_blend30",                # 개선 2 (2026-07-29) · 개선 7 (2026-08-04)
           "CPgap_front",            # 개선 5 대체안 — pipeline.METRICS 와 동일 집합 유지
           "YZ20", "on_share"]       # 개선 8 (2026-08-07)
# ⚠ 이 리스트는 pipeline.METRICS 의 **복제본**이다 (narrate 가 pipeline 을 import 하지
#   않으려는 계층 분리 때문). 한쪽만 고치면 신규 지표의 플래그가 요약 줄에서 조용히
#   사라진다 — 실제로 개선 8 에서 발생했다. V10-7 이 두 집합의 일치를 강제한다.

# 헤드라인 플래그 요약 전용 집합 — naive VK_basis 제외 (개선 6, 2026-08-04).
# 컬럼·플래그는 그대로 산출·보관하되(진단용 병기), **요약 줄에는 올리지 않는다**:
# 만기 사이클 오염이 섞인 플래그가 헤드라인에 뜨면 "꼬리가 얇다"로 오독된다 (함정 13).
# G5 상세에는 여전히 두 줄 다 나온다 — 값을 숨기는 게 아니라 우선순위를 정하는 것.
SUMMARY_METRICS = [m for m in METRICS if m != "VK_basis"]
WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]


def narrate(df: pd.DataFrame, date=None) -> str:
    """지정일(기본: 최신일)의 일일 보고 markdown 생성."""
    df = df.sort_values("Date").reset_index(drop=True)
    if date is None:
        i = len(df) - 1
    else:
        idx = df.index[df["Date"] == pd.Timestamp(date)]
        if len(idx) == 0:
            raise ValueError(f"해당 일자 없음: {date}")
        i = int(idx[0])
    row = df.iloc[i]
    d = row["Date"]

    L = [f"# OptGauge 일일 보고 — {d.date()} ({WEEKDAY_KR[d.weekday()]})", ""]

    # ── 요약 ──
    L += ["## 요약", f"- {_headline(df, i, row)}", *smart.summary_lines(row), f"- 플래그: {_summary_flags(row, SUMMARY_METRICS)}"]
    miss = missing_inputs(row)
    if miss:
        L.append(f"- {MISSING_PREFIX}{', '.join(miss)} — LLV 수집 실패, 관련 게이지 판정 보류")
    st, sd = row.get("State8"), row.get("Struct_days")
    if isinstance(st, str) and st:
        tr, td = row.get("VK_trend"), row.get("VK_trend_days")
        arrow = {"확장": "↗", "수축": "↘"}.get(tr, "")
        trtxt = f" · VK {tr} {_f(td, '{:.0f}')}일째" if isinstance(tr, str) and tr else ""
        note = ""
        if st == "하락·백워·VK고":
            note = " — 위기 한복판형 (과거 급락일의 57%)"
        elif st == "하락·백워·VK저":
            note = " — 위기 초입형 (2020-02-24·2024-08-02 유형)"
        L.append(f"- 상태: **{st}{arrow}** · 구조 {_f(sd, '{:.0f}')}거래일째{trtxt}{note}")
    guards = []
    dsr = _days_since_roll(df, i)
    if dsr is not None and dsr <= ROLL_GUARD_DAYS:
        guards.append(f"롤 후 {dsr}거래일 (OI 왜곡)")
    dte = row.get("Front_DTE")
    if _fin(dte) and dte <= DTE_GUARD:
        guards.append(f"잔존 {dte:.0f}일 (기간구조 왜곡)")
    if i > 0 and (d - df.at[i - 1, "Date"]) > pd.Timedelta(days=12):
        guards.append("수집 공백 직후 (전일 대비 값 무효)")
    if np.isfinite(row["VRP"]) and row["VRP"] < 0:
        st = {"후행": "(쇼크 잔상)", "진행중": "(쇼크 진행 중)", "선행": "(조기경보 가능성)"}
        guards.append("VRP 음전환 " + st[vrp_state(df, i)[0]])
    if _is_expiry_day(df, i):
        guards.append("만기일 (만기 효과)")
    L.append(f"- 가드: {' · '.join(guards) if guards else '해당 없음'}")
    L.append("")

    # ── 스마트머니 (헤지 → 베팅 → 기계적 → 무게, 2026-12-23 케인) ──
    L += smart.section_lines(row)

    # ── 게이지 상세 ──
    L.append("## 게이지 상세")
    for gen in (_g1, _g2, _g3, _g4, _g5):
        L += gen(df, i, row)
        L.append("")

    # ── 각주 ──
    L += ["---",
          "_무게 = 과거 비율, 매매 권고 아님 · 스마트머니 = 보험료 변화로 추정 (투자자별 자료 아님)_",
          "_근거: docs/지표명세서_v0.1.md · docs/해석노트.md_"]
    return "\n".join(L)
