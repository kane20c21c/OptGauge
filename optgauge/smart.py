"""스마트머니 관점 — 헤지 · 베팅 · 기계적 움직임 분해와 방향 무게 (2026-12-23 케인).

케인의 틀: 옵션시장은 스마트머니가 시장을 어떻게 보는지의 흔적이다 — 주로 위험 헤지(55~65%),
일부는 크게 거는 베팅(10~15%), 나머지는 기계적 움직임. VKOSPI 는 중요하지만 결정적이지 않다.

재는 법
  1. 같은 계약(만기·행사가)의 IV 가 전일보다 얼마나 변했나 → 풋 쪽·콜 쪽으로 모은다 (외가격만, 잔존 7~70일).
     같은 계약끼리 비교하므로 지수가 움직여 행사가 위치가 바뀐 효과가 섞이지 않는다.
  2. 지수 등락·만기·요일로 설명되는 몫(= 기계적)을 과거 500일 회귀로 빼고 남은 것만 의도로 읽는다.
  3. 풋 쪽 − 콜 쪽을 20일 누적 = 헤지 쏠림. 꼬리 보험료 두께(basis_adj)와 함께 네 단계로 판정한다.

⚠ 전부 그날까지의 자료만 쓴다 (재계산해도 과거 값이 바뀌지 않는다 — tests/test_v12_smart.py).
⚠ 투자자별 자료가 아니다 — '스마트머니'는 보험료에 남은 흔적으로 추정한 것이다.
⚠ 판정 성적(STATS)은 scripts/eval_smart.py 로 다시 잰다. 규칙을 고치면 성적도 같이 고칠 것.
"""
from __future__ import annotations

from datetime import date as DateType
from pathlib import Path

import numpy as np
import pandas as pd

from optgauge.metrics import IV_MAX, prepare_day, second_thursday
from optgauge.normalize import pct_rolling

SIDES = ("put", "call")
LEDGER = Path(__file__).resolve().parents[1] / "output" / "smart_ledger.csv"
LEDGER_START = "2026-12-22"       # 실전 채점 시작 (이 날짜 자료의 보고부터)
LEDGER_MIN = 10                   # 결과가 이만큼 쌓이면 보고서에 싣는다
DTE_MIN, DTE_MAX = 7, 70          # 달력일
X_NEAR, X_FAR = 0.25, 3.0         # 외가격 범위 (σ 거리)
X_SPLIT = 1.0                     # 근접 / 꼬리 경계
MIN_OI = 20
FIT_WIN, FIT_STEP, FIT_MIN = 500, 20, 300
STD_WIN, STD_MIN = 250, 120
Z_CAP = 5.0
LEAN_WIN, FLOW_WIN = 20, 10

HEDGE_HI, TAIL_HI = 80.0, 80.0    # 롤250 백분위
HEDGE_LO, TAIL_MID = 20.0, 50.0

WEIGHTS = {"헤지": 60, "베팅": 15, "기계적": 25}   # 읽는 비중 (케인 55~65 / 10~15 / 나머지)
LEANS = ("상승 쪽", "약한 상승 쪽", "중립", "경계")
# 과거 성적 — 보고 다음 거래일 시가 → 5거래일 뒤 종가. scripts/eval_smart.py 출력 (2018-02-05 ~ 2026-08-24, 2,096일).
STATS = {"상승 쪽": {"days": 137, "up": 68, "mean": 0.9}, "약한 상승 쪽": {"days": 693, "up": 59, "mean": 0.6},
         "중립": {"days": 1053, "up": 52, "mean": 0.0}, "경계": {"days": 213, "up": 46, "mean": -0.2}}
BASE_UP = 55
FLOW_HI, FLOW_LO = 67.0, 33.0     # 10일 누적의 롤250 백분위 — '늘리는 중' / '줄이는 중' 경계


# ── 하루치: 같은 계약의 IV 변화 ─────────────────────────────
def contracts(raw: pd.DataFrame) -> pd.DataFrame:
    base, _ = prepare_day(raw)
    keep = (base["OI"] > 0) | (base["Volume"] > 0) if "Volume" in base else base["OI"] > 0
    return (base.loc[keep, ["Expiry", "Strike", "Type", "IV", "OI"]]
            .drop_duplicates(["Expiry", "Strike", "Type"]))


def flow_day(prev: pd.DataFrame | None, cur: pd.DataFrame, s_prev: float, t: DateType) -> dict:
    """전일 계약표·당일 계약표 → 풋/콜 외가격의 IV 변화(%p, vega×미결제 가중)."""
    out = {f"SM_{s}_{b}_dIV": np.nan for s in SIDES for b in ("near", "tail")}
    out["SM_DTE"] = np.nan
    if prev is None or prev.empty or cur.empty or not np.isfinite(s_prev) or s_prev <= 0:
        return out
    z = cur.merge(prev, on=["Expiry", "Strike", "Type"], suffixes=("", "0"))
    dte = z["Expiry"].map({e: (second_thursday(e) - t).days for e in z["Expiry"].unique()}).astype(float)
    ok = dte.between(DTE_MIN, DTE_MAX) & (z["IV"] > 0) & (z["IV0"] > 0) & (z["IV"] < IV_MAX) \
        & (z["OI"] + z["OI0"] >= MIN_OI)
    z, dte = z[ok], dte[ok]
    if z.empty:
        return out
    rt = np.sqrt(dte / 365)
    x = np.log(z["Strike"] / s_prev) / (z["IV0"] / 100 * rt)
    w = np.exp(-x ** 2 / 2) * rt * (z["OI"] + z["OI0"])
    d = z["IV"] - z["IV0"]
    out["SM_DTE"] = float(dte.min())
    for s, sgn, typ in (("put", -1, "PUT"), ("call", 1, "CALL")):
        k = x * sgn
        for b, m in (("near", k.between(X_NEAR, X_SPLIT)), ("tail", (k > X_SPLIT) & (k < X_FAR))):
            q = m & (z["Type"] == typ)
            if q.sum() >= 2 and w[q].sum() > 0:
                out[f"SM_{s}_{b}_dIV"] = float((d[q] * w[q]).sum() / w[q].sum())
    return out


# ── 기계적 몫 (지수 등락·만기·요일) ────────────────────────
def _features(df: pd.DataFrame) -> pd.DataFrame:
    lv = df["ATM_IV"].shift(1)
    r = (df["S"] / df["S"].shift(1) - 1) * 100 / (lv / np.sqrt(252))
    gap = df["Date"].diff().dt.days
    X = pd.DataFrame({"c": 1.0, "r": r, "neg": r.clip(upper=0), "abs": r.abs(), "r2": r ** 2,
                      "gap": gap.clip(1, 5) - 1, "mon": (df["Date"].dt.dayofweek == 0) * 1.0})
    for a, b in ((7, 9), (10, 14), (15, 21), (22, 28)):
        X[f"d{a}"] = df["SM_DTE"].between(a, b) * 1.0
    return X


def mechanical(y: pd.Series, X: pd.DataFrame) -> pd.Series:
    """과거 FIT_WIN 일로 추정해 다음 FIT_STEP 일의 '기계적으로 예상되는 변화'를 낸다 (미래 자료 없음)."""
    out = np.full(len(y), np.nan)
    yv, Xv = y.to_numpy(float), X.to_numpy(float)
    ok = np.isfinite(yv) & np.isfinite(Xv).all(axis=1)
    for i in range(FIT_WIN, len(yv), FIT_STEP):
        m = ok[i - FIT_WIN:i]
        if m.sum() < FIT_MIN:
            continue
        yy, XX = yv[i - FIT_WIN:i][m], Xv[i - FIT_WIN:i][m]
        lo, hi = np.quantile(yy, [0.005, 0.995])
        b = np.linalg.lstsq(XX, np.clip(yy, lo, hi), rcond=None)[0]
        out[i:i + FIT_STEP] = Xv[i:i + FIT_STEP] @ b
    return pd.Series(out, index=y.index)


def _z(x: pd.Series) -> pd.Series:
    return (x / x.rolling(STD_WIN, min_periods=STD_MIN).std()).clip(-Z_CAP, Z_CAP)


def lean_of(hedge: float, tail: float) -> str | None:
    if not (np.isfinite(hedge) and np.isfinite(tail)):
        return None
    hi = (hedge >= HEDGE_HI) + (tail >= TAIL_HI)
    if hi == 2:
        return LEANS[0]
    if hi == 1:
        return LEANS[1]
    if hedge < HEDGE_LO and tail < TAIL_MID:
        return LEANS[3]
    return LEANS[2]


def add_smart(df: pd.DataFrame) -> pd.DataFrame:
    """Layer B 뒤에 붙는다 — VK_basis_adj__P_roll250 이 있어야 판정한다."""
    if "SM_DTE" not in df.columns:
        return df
    df = df.sort_values("Date").reset_index(drop=True)
    X, lv = _features(df), df["ATM_IV"].shift(1)
    for s in SIDES:
        zs = []
        for b in ("near", "tail"):
            y = df[f"SM_{s}_{b}_dIV"] / lv * 100
            zs.append(_z(y - mechanical(y, X)))
        df[f"SM_{s}"] = pd.concat(zs, axis=1).mean(axis=1)
        df[f"SM_{s}10"] = df[f"SM_{s}"].rolling(FLOW_WIN, min_periods=FLOW_WIN - 1).sum()
        df[f"SM_{s}10__P_roll250"] = pct_rolling(df[f"SM_{s}10"], df["Date"], 250)
    df["SM_hedge20"] = (df["SM_put"] - df["SM_call"]).rolling(LEAN_WIN, min_periods=LEAN_WIN - 1).sum()
    df["SM_hedge20__P_roll250"] = pct_rolling(df["SM_hedge20"], df["Date"], 250)
    vk0 = df["VK"].shift(1)
    y = (df["VK"] / vk0 - 1) * 100
    df["SM_dVK_mech"] = mechanical(y, X) / 100 * vk0            # VK 하루 변화 중 기계적으로 예상되는 몫 (포인트)
    tail = df["VK_basis_adj__P_roll250"] if "VK_basis_adj__P_roll250" in df else pd.Series(np.nan, index=df.index)
    df["SM_lean"] = [lean_of(a, b) for a, b in zip(df["SM_hedge20__P_roll250"], tail)]
    return df


# ── 서술 ─────────────────────────────────────────────────
def _fin(v) -> bool:
    try:
        return v is not None and bool(np.isfinite(v))
    except TypeError:
        return False


def headline(put: float, call: float) -> str:
    """풋·콜 10일 누적의 백분위 → 스마트머니가 지금 하는 일 한 줄."""
    ph, pl, ch, cl = put >= FLOW_HI, put <= FLOW_LO, call >= FLOW_HI, call <= FLOW_LO
    if ph and ch:
        return "양쪽 보험을 함께 사는 중 — 큰 변동에 대비"
    if pl and cl:
        return "보험을 걷는 중 — 상승에 크게 건 흔적은 없음"
    if ph:
        return "하락 헤지를 늘리는 중"
    if ch:
        return "헤지를 풀고 상승에 거는 중" if pl else "상승에 거는 중"
    if pl:
        return "하락 헤지를 줄이는 중"
    if cl:
        return "상승 베팅을 접는 중"
    return "뚜렷한 움직임 없음"


def _word(p: float, hi: str, lo: str, mid: str) -> str:
    return hi if p >= FLOW_HI else lo if p <= FLOW_LO else mid


def lean_line(row) -> str:
    lean = row.get("SM_lean")
    if lean not in STATS:
        return "**무게: 판정 보류** — 행사가 자료 부족"
    st = STATS[lean]
    tail = {"중립": "방향에 무게를 싣지 않음. ", "경계": "헤지 보험료가 콜보다 더 많이 빠졌고 꼬리 보험도 얇음. "}.get(lean, "")
    return (f"**무게: {lean}** — 헤지 쏠림(20일) {row['SM_hedge20__P_roll250']:.0f}%ile · "
            f"꼬리 보험료 두께 {row['VK_basis_adj__P_roll250']:.0f}%ile. {tail}"
            f"과거 같은 판정 뒤 5거래일 상승 {st['up']}% ({st['days']:,}일 · 평소 {BASE_UP}%)")


def summary_lines(row) -> list[str]:
    """요약 절에 넣을 두 줄. 컬럼이 없으면(옛 산출본) 빈 목록."""
    if "SM_lean" not in row.index:
        return []
    p, c = row.get("SM_put10__P_roll250"), row.get("SM_call10__P_roll250")
    L = [f"- 스마트머니: {headline(p, c)}"] if _fin(p) and _fin(c) else []
    return L + [f"- {lean_line(row)}"]


def ledger_line(row, path: Path = LEDGER) -> list[str]:
    """같은 판정의 실전 성적 — 결과가 LEDGER_MIN 일 이상 쌓였을 때만."""
    try:
        d = pd.read_csv(path)
        d = d[(d["lean"] == row.get("SM_lean")) & d["ret5"].notna()]
    except Exception:  # noqa: BLE001 — 대장이 없거나 깨져도 보고는 나간다
        return []
    if len(d) < LEDGER_MIN:
        return []
    return [f"- 실전 채점: 같은 판정 {len(d)}일 중 5거래일 상승 {(d['ret5'] > 0).mean() * 100:.0f}%"]


def section_lines(row) -> list[str]:
    """'## 스마트머니' 절 — 헤지 → 베팅 → 기계적 → 무게."""
    if "SM_lean" not in row.index:
        return []
    p, c = row.get("SM_put10__P_roll250"), row.get("SM_call10__P_roll250")
    L = ["## 스마트머니"]
    if not (_fin(p) and _fin(c)):
        return L + ["- 판정 보류 — 전일과 이어지는 행사가 자료가 부족함", ""]
    L.append(f"- **{headline(p, c)}**")
    sk = row.get("Skew__P_roll250")
    sktxt = f" · 스큐 {sk:.0f}%ile ({_word(sk, '하락 대비를 두텁게 유지', '하락 대비 얇음', '하락 대비 보통')})" if _fin(sk) else ""
    L.append(f"- 헤지 (비중 {WEIGHTS['헤지']}%): 풋 보험료 10일 누적 {p:.0f}%ile — "
             f"{_word(p, '늘리는 중', '줄이는 중', '평소 수준')}{sktxt}")
    L.append(f"- 베팅 (비중 {WEIGHTS['베팅']}%): 콜 보험료 10일 누적 {c:.0f}%ile — "
             f"{_word(c, '콜을 사들이는 중', '콜을 쫓지 않음', '뚜렷한 베팅 없음')}")
    dv, mech = row.get("dVK"), row.get("SM_dVK_mech")
    if _fin(dv) and _fin(mech):
        L.append(f"- 기계적 (비중 {WEIGHTS['기계적']}%): VKOSPI {row['VK']:.2f} ({dv:+.2f}) — "
                 f"지수 등락·만기로 예상되는 몫 {mech:+.2f}, 나머지 {dv - mech:+.2f}")
    return L + [f"- {lean_line(row)}"] + ledger_line(row) + [""]
