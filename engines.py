"""Five orthogonal A-share daily engines (APEX-slimmed ORTHO-v2). Zero lookahead.

Active 5 engines:
  1. Rebound-S+ v2 (25.0%): 4+1 pillar >=65/85 + 09:25 dumbbell U ceshi/V6 dual-arm oversold
  2. G3 单独运行    (12.5%): half-weight independent rebound dragon
  3. 23-B2+        (25.0%): adjusted first-board N1 Top-1
  4. RL-Dragon+    (15.0%): highest-board low-5d-turnover relay dragon
  5. FORE-CM2      (22.5%): low-broken-board-rate C + M2 + macro regime metadata

Retired engines (Core-Rebound, V3-Next+, FB-Next) are archived in `archive/legacy_engines.py`
and Git tag `archive-pre-apex-20270102`.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import feed

MIN_CLOSE_FORE = 3.00  # Guardrail against penny / delisting-risk stocks (< 3.00 RMB)

# Engine specs: (display_name, sleeve_weight, gap_desc, rank_desc, exit_limit_desc)
SPECS = {
    "rebound_v2": (
        "Rebound-S+ v2",
        "25.0%",
        "核1 哑铃[-5%,0%)∪[+2%,+6%]避开[0%,+2%)；核2 V6 ≥−5%",
        "总分降序（核1 ≥65/85 或核2 V6 双臂超跌），同业最多 1 只",
        "每日最多 2 只（4 仓；T+2 收盘卖涨停顺延 ≤5 次；T+1 较开盘浮亏 ≥5% 则 T+2 开盘止损）",
    ),
    "g3": (
        "G3 单独运行",
        "12.5%（半仓降波）",
        "正常交易且开盘不封涨跌停",
        "A 池优先不降 B，同池按前 20 日均额降序",
        "最多在持 1 只（单票控总资金 ≤8%；T+2 收盘卖涨停顺延 ≤5 次；T+1 较开盘浮亏 ≥7% 次日开盘止损）",
    ),
    "b2": (
        "23-B2+",
        "25.0%",
        "−5% 至 +2%",
        "复权首板 N1 去秒板，按 B2 分降序只取 Top1",
        "每日最多 1 只（2 仓；T+2 收盘卖，涨停顺延最多 4 次）",
    ),
    "rl": (
        "RL-Dragon+",
        "15.0%",
        "−3% 至 +7%",
        "只核对最高板 5 日均换手最低 1 只，不递补",
        "每日最多 1 只（2 仓；T+2 收盘卖，涨停顺延最多 4 次）",
    ),
    "fore": (
        "FORE-CM2",
        "22.5%",
        "C −5% 至 −3%(扩−2%)；M2 −2% 至 −1%",
        "C 优先于 M2，同档按成交额降序（M2 需同业同伴中位数 >0）",
        "每日最多 2 只（T+2 收盘卖，涨停顺延最多 3 次；已剔除 W2）",
    ),
}

# Gap bounds in basis points: (low_bp, high_bp, high_exclusive)
BANDS = {
    "rl": (-300, 700, False),
    "rebound_v2": (-500, 600, False),
    "rebound_v2_v6": (-500, 990, False),
    "b2": (-500, 200, False),
    "C": (-500, -300, True),
    "C_exp": (-500, -200, True),
    "M2": (-200, -100, False),
}


def lower_cents(pc_cents: int) -> int:
    return (9 * pc_cents + 5) // 10


def upper_cents(pc_cents: int) -> int:
    return (11 * pc_cents + 5) // 10


def price_band(engine: str, close: float, tier: str | None = None) -> tuple[int, int]:
    """Return inclusive [low_cents, high_cents] strictly within (down, up)."""
    cents = int(round(float(close) * 100))
    down = lower_cents(cents)
    up = upper_cents(cents)
    if engine == "g3":
        return down + 1, up - 1
    if engine == "rebound_v2":
        if tier in ("V6", "双核"):
            lo = max(down + 1, (cents * 9500 + 9999) // 10000)
            return lo, up - 1
        low_bp, high_bp, excl = BANDS["rebound_v2"]
        lo = max(down + 1, (cents * (10000 + low_bp) + 9999) // 10000)
        hi = min(up - 1, (cents * (10000 + high_bp) - int(excl)) // 10000)
        return lo, hi
    key = tier if engine == "fore" else engine
    low_bp, high_bp, excl = BANDS[key]
    lo = max(down + 1, (cents * (10000 + low_bp) + 9999) // 10000)
    hi = min(up - 1, (cents * (10000 + high_bp) - int(excl)) // 10000)
    return lo, hi


def candidate(engine: str, code: str, name: str, close: float, note: str, **fields) -> dict:
    lo, hi = price_band(engine, close, fields.get("tier"))
    return dict(
        code=code,
        name=name,
        close=round(float(close), 2),
        close_cents=int(round(float(close) * 100)),
        low=lo / 100.0,
        high=hi / 100.0,
        low_cents=lo,
        high_cents=hi,
        note=note,
        **fields,
    )


def group(key: str, gate: bool, reason: str, rows: list[dict], missing: list[str] | tuple[str, ...] = (), **extra) -> dict:
    name, weight, gap, rank, exit_limit = SPECS[key]
    if not gate and rows:
        raise ValueError(f"{name} gate contradicts non-empty candidates")
    status = "待核验" if missing else ("门控关闭" if not gate else ("有候选" if rows else "无候选"))
    out = dict(
        key=key,
        name=name,
        weight=weight,
        status=status,
        enabled=bool(gate),
        reason=reason,
        gap=gap,
        rank=rank,
        limit=exit_limit,
        candidates=rows,
        missing=list(missing),
    )
    out.update(extra)
    return out


def load_industries() -> dict[str, str]:
    path = feed.ROOT / "industries.csv"
    return pd.read_csv(path, dtype=str).set_index("code")["industry"].to_dict()


def frames(panel: pd.DataFrame) -> dict:
    idx = panel[panel["key"].isin(feed.IDX_KEYS)].pivot(index="date", columns="key", values="close").round(2)
    p = panel[~panel["key"].isin(feed.IDX_KEYS)].copy()
    if p.duplicated(["key", "date"]).any() or idx.isna().any().any():
        raise ValueError("日期或指数数据不完整")
    p["st"] = p["name"].str.upper().str.contains(r"ST|退|^[NCS]", na=True)
    cols = ["open", "close", "high", "low", "amount", "pc", "volume", "cup", "cdn", "st"]
    wide = p.pivot(index="date", columns="key", values=cols)
    seq = {k: wide[k].astype(float) for k in cols}
    seq["idx"] = idx
    seq["names"] = p.set_index(["date", "key"])["name"]
    return seq


def scan(f: dict, day: str, get_turns=feed.collect_turns, industries: dict[str, str] | None = None) -> dict:
    """Run the 5 active orthogonal post-close engines on TDX daily panel."""
    idx = f["idx"].loc[:day]
    if len(idx) < 81 or idx.index[-1] != day:
        raise ValueError("当前交易日缺失，或历史少于 81 个交易日")
    dates = idx.index[-92:]
    keys = f["close"].columns.to_numpy()
    o, c, h, l, a, pc, vol, cup, cdn, flag = [
        f[k].loc[dates].to_numpy() for k in ("open", "close", "high", "low", "amount", "pc", "volume", "cup", "cdn", "st")
    ]
    names = f["names"].loc[day].to_dict()
    ind_map = industries if industries is not None else load_industries()

    T, N = c.shape
    valid = np.isfinite(c) & (vol > 0) & (o > 0) & (pc > 0) & (a > 0)
    clean = valid & (flag == 0)
    ok = clean[-1]

    up = np.floor(pc * 110.0 + 0.50000001) / 100.0
    down = np.floor(pc * 90.0 + 0.50000001) / 100.0
    zt = (np.abs(c - up) < 0.005) & valid
    dt_lim = (np.abs(c - down) < 0.005) & valid
    broken = (np.abs(h - up) < 0.005) & (~zt) & valid
    last = c[-1]

    def name(j: int) -> str:
        return str(names[keys[j]])

    def code(j: int) -> str:
        return str(keys[j][2:])

    def add(engine: str, j: int, note: str, **kw) -> dict:
        return candidate(engine, code(j), name(j), last[j], note, **kw)

    def mean(x: np.ndarray, minimum: int) -> np.ndarray:
        n = np.isfinite(x).sum(axis=0)
        return np.nansum(x, axis=0) / np.where(n >= minimum, n, np.nan)

    def sel(mask: np.ndarray) -> list[int]:
        return np.flatnonzero(mask).tolist()

    hs, hma = float(idx["sh000300"].iloc[-1]), float(idx["sh000300"].tail(20).mean())
    zz, zma = float(idx["sh000852"].iloc[-1]), float(idx["sh000852"].tail(20).mean())

    # --- Precompute valid-bar aligned windows (71 sessions) for V3/Core/FB/FORE ---
    window = valid[-71:]
    length = window.sum(axis=0)
    order = np.argsort(window.astype(np.int8), axis=0, kind="stable")

    def bars(x: np.ndarray) -> np.ndarray:
        return np.take_along_axis(x[-71:], order, axis=0)

    vb_c = bars(c)
    vb_o = bars(o)
    vb_h = bars(h)
    vb_l = bars(l)
    vb_pc = bars(pc)
    vb_vol = bars(vol)
    vb_a = bars(a)
    vb_zt = bars(zt)
    vb_brk = bars(broken)

    adj_v = np.nancumprod(vb_c / vb_pc, axis=0)
    # Adjustment factor relative to raw price on each valid bar:
    # Since pc[i] is ex-dividend ref close of bar i-1, adj_fac[i] = cumprod(c[i-1]/pc[i])
    vb_ratio = np.ones_like(vb_c)
    vb_ratio[1:] = np.where((vb_pc[1:] > 0) & np.isfinite(vb_c[:-1]), vb_c[:-1] / vb_pc[1:], 1.0)
    vb_fac = np.cumprod(vb_ratio, axis=0)
    vb_ac = vb_c * vb_fac
    vb_ah = vb_h * vb_fac
    vb_al = vb_l * vb_fac

    avg_mkt = mean(a[-21:-1], 20)
    vavg = mean(vb_a[-21:-1], 20)
    pos_med60 = adj_v[-2] / np.median(adj_v[-61:-1], axis=0)
    amp = (h[-1] - l[-1]) / pc[-1]
    vwap = np.where(a[-1] > 0, a[-1], np.nan) / vol[-1]
    dev = last / vwap - 1.0
    vwap_ret = vwap / pc[-1] - 1.0

    # --- 1. G3 单独运行 ---
    cnt_g3 = zt[-7:-2].sum(axis=0)
    pts_g3 = (cnt_g3 == 1).astype(int) + (avg_mkt >= 2.5e8).astype(int) + (o[-1] >= pc[-1]).astype(int)
    engulf = last * c[-2] > np.maximum(o[-2], c[-2]) * pc[-1]
    g3_js = sel(
        ok & (last >= 3.0) & (valid[-85:].sum(axis=0) >= 60) & valid[-21:].all(axis=0)
        & clean[-7:].all(axis=0) & (avg_mkt >= 3e7) & zt[-1] & ((c[-2] < o[-2]) | broken[-2])
        & (cnt_g3 >= 1) & engulf & (pts_g3 >= 2)
    )
    chosen_pts = max((pts_g3[j] for j in g3_js), default=0)
    g3_tier = "A" if chosen_pts == 3 else "B"
    g3_picks = sorted([j for j in g3_js if pts_g3[j] == chosen_pts], key=lambda j: (-avg_mkt[j], code(j)))

    # --- 2. Rebound-S+ v2 (Arm 1: 4+1 pillar >=65/85 with 09:25 dumbbell; Arm 2: ceshi/V6 dual-arm oversold) ---
    # Mainboard equal-weight index for V6 deep-market arm
    ret_day = np.where(clean & (pc > 0), np.clip(c / pc - 1.0, -0.11, 0.11), np.nan)
    ew_r = np.where(np.isfinite(np.nanmean(ret_day, axis=1)), np.nanmean(ret_day, axis=1), 0.0)
    ew_nav = np.cumprod(1.0 + ew_r)
    ew_ma20_last = float(np.mean(ew_nav[-20:])) if T >= 20 else float(ew_nav[-1])
    ew_ret20_last = float(ew_nav[-1] / ew_nav[-21] - 1.0) if T >= 21 else 0.0
    deep_mkt_v6 = (ew_nav[-1] / ew_ma20_last - 1.0 < -0.05) or (ew_ret20_last < -0.10)

    # Industry limit-up count today (for Arm 1 lone-wolf score)
    zt_today_js = sel(ok & zt[-1])
    ind_zt_counts: dict[str, int] = {}
    for k_j in zt_today_js:
        ic_k = ind_map.get(code(k_j))
        if ic_k:
            ind_zt_counts[ic_k] = ind_zt_counts.get(ic_k, 0) + 1

    # Arm 1 raw pool (needs turn1 < 20% checked after batch turnover fetch)
    arm1_raw_js = sel(
        ok & zt[-1] & (~vb_zt[-2]) & (h[-1] > l[-1]) & (length >= 60) & (last >= 3.0)
        & (vb_zt[-11:-2].sum(axis=0) == 1) & (vb_c[-2] < vb_o[-2]) & (~vb_brk[-2]) & (vavg >= 1e8)
    )
    arm1_meta: dict[int, dict] = {}
    for j in arm1_raw_js:
        # Lag of the single limit-up in vb_zt[-11:-2] (lags 2..10, where -3 is lag 2, -11 is lag 10)
        zt_slice = vb_zt[-11:-2, j]
        # reverse so index 0 is lag 2 (-3), index 8 is lag 10 (-11)
        last_lag = 2 + int(np.argmax(zt_slice[::-1]))
        amt_yi = float(vavg[j] / 1e8)
        p_liq = 25 if amt_yi >= 10.0 else (20 if amt_yi >= 5.0 else (10 if amt_yi >= 2.5 else 0))
        p_open = 15 if o[-1, j] >= pc[-1, j] else 0
        p_lag = 15 if last_lag <= 4 else (10 if last_lag <= 6 else 0)
        ic_j = ind_map.get(code(j), "")
        ind_others = max(0, ind_zt_counts.get(ic_j, 0) - 1) if ic_j else 0
        p_ind = 10 if ind_others == 0 else (5 if ind_others <= 2 else 0)
        post_sc = p_liq + p_open + p_lag + p_ind  # max 65; + up to 20 dumbbell = 85
        if post_sc >= 45:  # only keep stocks that can reach >= 65 at 09:25
            arm1_meta[j] = dict(
                post_score=post_sc, amt_yi=amt_yi, last_lag=last_lag,
                ind=ic_j or "UNK", ind_others=ind_others,
            )

    # Arm 2: ceshi/V6 Dual-Arm Clean (A类 ∩ 深跌, excluding T-1 broken board & yizi)
    # 60d adjusted close high drawdown
    hi60_ac = np.nanmax(vb_ac[-60:], axis=0)
    dd60_ac = np.where((hi60_ac > 0) & (length >= 40), vb_ac[-1] / hi60_ac - 1.0, 0.0)
    arm2_js = sel(
        ok & zt[-1] & (h[-1] > l[-1]) & (length >= 60) & (last >= 3.0)
        & (valid[-21:].all(axis=0)) & (~broken[-2]) & (c[-2] < o[-2])
        & (cnt_g3 == 1) & (avg_mkt >= 2.5e8) & (o[-1] >= pc[-1]) & engulf
        & (deep_mkt_v6 | (dd60_ac < -0.30))
    )
    arm2_set = set(arm2_js)
    rb2_turn_js = list(arm1_meta.keys())

    # --- 3. RL-Dragon+ ---
    seal_rl = zt & (c / pc - 1.0 >= 0.094)
    fall_rl = dt_lim & (c / pc - 1.0 <= -0.094)
    streak = np.zeros((T, N), dtype=int)
    for ti in range(T):
        streak[ti] = ((streak[ti - 1] + 1) if ti > 0 else 1) * seal_rl[ti]
    elig_rl = clean & (np.cumsum(valid, axis=0) >= 60)
    highs_rl = np.where(elig_rl, streak, 0).max(axis=1)
    height = int(highs_rl[-1])
    high3 = int(highs_rl[-3:].max())
    dropped = int((fall_rl[-1] & elig_rl[-1]).sum())
    yest_lb = (streak[-2] >= 2) & elig_rl[-1]
    promo = float(seal_rl[-1, yest_lb].mean()) if yest_lb.any() else None
    rl_gate = (height >= high3) and (dropped < 20) and (promo is None or promo < 0.50)
    rl_info = f"最高 {height} 板，近 3 日最高 {high3} 板，跌停 {dropped} 家，连板晋级率 " + (f"{promo:.1%}" if promo is not None else "无样本")
    rl_js = sel(
        ok & rl_gate & (last >= 3.0) & (avg_mkt >= 3e7) & valid[-81:].all(axis=0)
        & (streak[-1] >= 3) & (streak[-1] == height) & (l[-1] < up[-1] - 0.005)
    )

    # --- 6. 23-B2+ (Adjusted point-in-time N1 first-board, non-yizi, vwap_ret<8.5%, Top 1) ---
    adj_m = np.ones((T, N), dtype=float)
    for ti in range(1, T):
        prev_c = np.where(valid[ti - 1], c[ti - 1], np.nan)
        fac = np.where(valid[ti] & np.isfinite(prev_c) & (pc[ti] > 0), prev_c / pc[ti], 1.0)
        adj_m[ti] = adj_m[ti - 1] * fac
    ac, ah, al = c * adj_m, h * adj_m, l * adj_m
    vr20 = vol[-1] / mean(vol[-21:-1], 15)
    ma60 = mean(ac[-60:], 45)
    lo60 = np.nanmin(np.where(valid[-61:-1], al[-61:-1], np.inf), axis=0)
    hi60 = np.nanmax(np.where(valid[-61:-1], ah[-61:-1], -np.inf), axis=0)
    pos60_b2 = (ac[-2] - lo60) / np.where((hi60 > lo60) & (valid[-61:-1].sum(axis=0) >= 50), hi60 - lo60, np.nan)
    lo20 = np.min(np.where(valid[-21:-1], al[-21:-1], np.inf), axis=0)
    hi20 = np.max(np.where(valid[-21:-1], ah[-21:-1], -np.inf), axis=0)
    span20 = np.divide(hi20, lo20, out=np.full_like(lo20, np.nan), where=np.isfinite(lo20) & (lo20 > 0))
    box20 = (span20 - 1.0 <= 0.25) & (np.abs(ac[-2] / ac[-21] - 1.0) <= 0.10)
    bias60 = ac[-1] / ma60 - 1.0
    sma_b2 = np.select([bias60 < 0, bias60 < 0.05, bias60 < 0.15], [100.0, 75.0, 40.0], default=10.0)
    score_b2 = (3500.0 + 20.0 * sma_b2 + 15.0 * np.where(vr20 < 2.0, 100.0, 80.0) + 800.0 + 10.0 * np.where(box20, 100.0, 40.0)) / 90.0
    b2_js = sel(
        ok & zt[-1] & (~zt[-2]) & (h[-1] > l[-1]) & (o[-1] < up[-1] - 0.005) & (vwap_ret < 0.085)
        & (last >= 3.0) & (mean(a[-21:-1], 15) >= 3e7)
        & (ac[-1] >= ah[-2] - 0.005 * adj_m[-1]) & (ac[-2] < ah[-2] - 0.005 * adj_m[-1])
        & (vr20 >= 1.2) & (vr20 < 3.0) & (a[-1] >= 3e8) & (a[-1] < 1e9) & (pos60_b2 < 0.20)
    )
    b2_js.sort(key=lambda j: (-score_b2[j], str(keys[j])))

    # --- 7. FORE-CM2 (Market broken-board rate < 40%, close >= 3.00, C + M2, W2 removed) ---
    # Exact regular bar definition matching FORE
    age_cum = np.cumsum(valid, axis=0) - 1
    cup_ok = (cup == 0) | (np.abs(cup - up) < 0.005)
    reg_fore = clean & (age_cum >= 5) & cup_ok & (h <= up + 0.005) & (l >= down - 0.005)
    touch_f = reg_fore & (np.abs(h - up) < 0.005)
    seal_f = touch_f & (np.abs(c - up) < 0.005)

    def fore_market(ti: int) -> dict:
        nt = int(touch_f[ti].sum())
        ns = int(seal_f[ti].sum())
        nv = int(reg_fore[ti].sum())
        if nv < 2300 or nt == 0:
            raise ValueError(f"{dates[ti]} 主板有效样本或触板不足")
        return dict(touched=nt, sealed=ns, failed=nt - ns, rate=(nt - ns) / nt * 100.0)

    fm_t = fore_market(T - 1)
    fm_p = fore_market(T - 2)
    fore_rate = fm_t["rate"]
    fore_prev = fm_p["rate"]
    fore_gate = fore_rate < 40.0

    sealed_today_js = sel(seal_f[-1])
    sealed_universe = {code(j): dict(close=round(float(last[j]), 2), close_cents=int(round(float(last[j]) * 100)), name=name(j)) for j in sealed_today_js}

    fore_first_js: list[int] = []
    fore_meta: dict[int, dict] = {}
    if fore_gate:
        for j in sealed_today_js:
            if not (reg_fore[-2, j] and not seal_f[-2, j] and length[j] >= 61):
                continue
            if h[-1, j] == l[-1, j] or a[-1, j] < 1e8 or last[j] < MIN_CLOSE_FORE:
                continue
            lo60_f = float(np.nanmin(vb_al[-60:, j]))
            hi60_f = float(np.nanmax(vb_ah[-60:, j]))
            pos_f = 100.0 * (float(vb_ac[-1, j]) - lo60_f) / max(1e-9, hi60_f - lo60_f)
            vr5_f = float(vb_vol[-1, j] / np.mean(vb_vol[-6:-1, j]))
            vwap_gap_f = float((last[j] / vwap[j] - 1.0) * 100.0)
            n20_seal = int(vb_zt[-21:-1, j].sum())
            qual_f = int(n20_seal == 0) + int(1.5 <= vr5_f < 4.0) + int(vwap_gap_f < 3.0)
            cd = code(j)
            ind_c = ind_map.get(cd)
            ind_peers = [code(k) for k in sealed_today_js if k != j and ind_c and ind_map.get(code(k)) == ind_c]
            need_c = (pos_f < 40.0) and (fore_prev >= 40.0 or abs(round(fore_rate - fore_prev, 9)) < 10.0 or vr5_f >= 2.5)
            need_m2 = (qual_f >= 2) and bool(ind_peers)
            if need_c or need_m2:
                fore_first_js.append(j)
                fore_meta[j] = dict(
                    pos=pos_f, vr5=vr5_f, vwap_gap=vwap_gap_f, quality=qual_f,
                    industry=ind_c, industry_peers=ind_peers, need_c=need_c, need_m2=need_m2,
                )

    # --- Batch fetch turnover ONCE across RL, Rebound-S+ v2, and FORE-M2 ---
    m2_turn_js = [j for j in fore_first_js if fore_meta[j]["need_m2"]]
    need_turn = {str(keys[j]): float(last[j]) for j in set(rb2_turn_js + rl_js + m2_turn_js)}
    turns = get_turns(need_turn, day) if need_turn else {}

    def turn1(j: int) -> float | None:
        return turns.get(str(keys[j]), (None, None))[0]

    def turn5(j: int) -> float | None:
        return turns.get(str(keys[j]), (None, None))[1]

    def miss(js: list[int], five: bool = False) -> list[str]:
        return [code(j) for j in js if turn1(j) is None or (five and turn5(j) is None)]

    # --- Assemble the 5 active engine groups ---
    out: dict[str, dict] = {}

    # 1. RL-Dragon+
    rl_ok = [j for j in rl_js if turn1(j) is not None and turn1(j) < 25.0 and turn5(j) is not None]
    rl_ok.sort(key=lambda j: (turn5(j), code(j)))
    out["rl"] = group(
        "rl", rl_gate, rl_info,
        [add("rl", j, f"{height} 连板 · 换手 {turn1(j):.2f}% · 5 日均换手 {turn5(j):.2f}%") for j in rl_ok[:1]],
        miss(rl_js, five=True),
    )

    # 2. G3
    out["g3"] = group(
        "g3", True, "独立反包龙头，A 池优先不降 B，单票建议控仓 ≤8% 总资金",
        [add("g3", j, f"{g3_tier} 池 · {pts_g3[j]} 分 · 前 20 日均额 {avg_mkt[j]/1e8:.2f} 亿", tier=g3_tier) for j in g3_picks],
    )

    # 3. Rebound-S+ v2 (Arm 1 4+1 pillar + Arm 2 V6 dual-arm oversold)
    rb2_rows = []
    rb2_all_js = sorted(set(arm1_meta.keys()) | arm2_set)
    for j in rb2_all_js:
        in_a1 = False
        m1 = arm1_meta.get(j)
        t1 = turn1(j) if m1 is not None else None
        if m1 is not None and t1 is not None and t1 < 20.0:
            in_a1 = True
        in_a2 = j in arm2_set
        if not in_a1 and not in_a2:
            continue
        tier = "双核" if (in_a1 and in_a2) else ("Arm1" if in_a1 else "V6")
        post_sc = m1["post_score"] if in_a1 else 0
        ic_j = ind_map.get(code(j), "") or "UNK"
        amt_yi = float(vavg[j] / 1e8) if np.isfinite(vavg[j]) else float(avg_mkt[j] / 1e8)
        parts = [f"{tier}"]
        if in_a1:
            need_gap = max(0, 65 - post_sc)
            gap_hint = "全哑铃达标(避[0,+2%))" if need_gap <= 10 else ("[-5%,0%)∪[+4%,+6%]达标" if need_gap <= 15 else "仅[-5%,-2%)达标")
            parts.append(f"盘后 {post_sc}/65 分({gap_hint})")
            parts.append(f"lag={m1['last_lag']}d · 同业助攻 {m1['ind_others']}家 · 换手 {t1:.1f}%")
        if in_a2:
            v6_why = "大盘深跌" if deep_mkt_v6 else f"60日回撤 {dd60_ac[j]:.1%}"
            parts.append(f"V6超跌({v6_why}, 开≥-5%即达标)")
        parts.append(f"均额 {amt_yi:.2f} 亿")
        rb2_rows.append(add(
            "rebound_v2", j, " · ".join(parts),
            tier=tier, post_score=int(post_sc), in_arm1=in_a1, in_arm2=in_a2,
            industry=ic_j, amt_yi=round(amt_yi, 2),
        ))
    rb2_rows.sort(key=lambda r: (0 if r["tier"] == "双核" else (1 if r["tier"] == "Arm1" else 2), -r["post_score"], -r["amt_yi"], r["code"]))
    rb2_reason = (
        f"核1(4+1维≥65/85+哑铃避平开谷) ∪ 核2(V6双臂超跌:{'大盘深跌开启' if deep_mkt_v6 else '仅个股回撤>30%'})，"
        "同业限1只，T+1浮亏≥5%次日开盘止损"
    )
    out["rebound_v2"] = group("rebound_v2", True, rb2_reason, rb2_rows, miss(rb2_turn_js))

    # 4. 23-B2+ (Top 1)
    out["b2"] = group(
        "b2", True, "复权首板 N1 去秒板（均价涨 <8.5%），60 日位 <20%，量比 1.2–3，只取 Top1",
        [
            add("b2", j, f"{score_b2[j]:.1f} 分 · 60 日位 {pos60_b2[j]:.1%} · 量比 {vr20[j]:.2f} · 均价涨 {vwap_ret[j]:.2%} · 成交 {a[-1,j]/1e8:.2f} 亿")
            for j in b2_js[:1]
        ],
    )

    # 7. FORE-CM2
    fore_rows = []
    fore_missing = miss(m2_turn_js)
    if fore_gate:
        for j in sorted(fore_first_js, key=lambda k: (-a[-1, k], code(k))):
            m = fore_meta[j]
            amt_yi = a[-1, j] / 1e8
            if m["need_c"]:
                tier = "C_exp" if fore_prev >= 40.0 else "C"
                note = f"C 低位低开{'(扩至-2%)' if fore_prev >= 40.0 else ''} · 成交 {amt_yi:.2f} 亿 · 60 日位 {m['pos']:.1f}% · 5 日量比 {m['vr5']:.2f}"
                fore_rows.append(add("fore", j, note, tier=tier, sub_module="C", amount=int(round(a[-1, j]))))
            if m["need_m2"]:
                t1 = turn1(j)
                if t1 is not None and 8.0 <= t1 < 15.0:
                    cap_yi = float(vol[-1, j] * last[j] / 1e6 / t1)  # (shares * price / 1e8) / (t1/100)
                    if 50.0 <= cap_yi < 150.0:
                        note = f"M2 温和低开 · 质量 {m['quality']}/3 · 换手 {t1:.2f}% · 流通 {cap_yi:.1f} 亿 · 行业 {m['industry']}({len(m['industry_peers'])}同伴)"
                        fore_rows.append(add(
                            "fore", j, note, tier="M2", sub_module="M2",
                            amount=int(round(a[-1, j])), industry=m["industry"], industry_peers=m["industry_peers"],
                        ))
        # Sort C ahead of M2, then by amount desc
        fore_rows.sort(key=lambda r: (0 if r["sub_module"] == "C" else 1, -r["amount"], r["code"]))

    fore_reason = f"触板 {fm_t['touched']} 封板 {fm_t['sealed']} 炸板率 {fore_rate:.2f}%（昨 {fore_prev:.2f}%），≥3 元护栏"
    out["fore"] = group(
        "fore", fore_gate, fore_reason, fore_rows, fore_missing,
        market=dict(
            touched=fm_t["touched"], sealed=fm_t["sealed"], failed=fm_t["failed"],
            rate=round(fore_rate, 2), prev_rate=round(fore_prev, 2),
            hs300_close=round(hs, 2), hs300_ma20=round(hma, 2),
            zz1000_close=round(zz, 2), zz1000_ma20=round(zma, 2),
            deep_mkt_v6=bool(deep_mkt_v6),
        ),
        sealed_universe=sealed_universe,
    )

    return {k: out[k] for k in SPECS}
