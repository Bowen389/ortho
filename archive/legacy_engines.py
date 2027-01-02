"""Archived legacy ORTHO engines (Core-Rebound, V3-Next+, FB-Next).

Preserved for permanent reference after APEX-Quant consolidation (2027-01-02).
Full pre-consolidation codebase is also permanently preserved at Git tag `archive-pre-apex-20270102`.

Retirement rationale (5-year TDX 2021-12 ~ 2026-12 verified):
  - Core-Rebound: Superseded directly by `rebound_v2` (Rebound-S+ v2: 4+1 pillar + V6 dual-arm
    oversold + 09:25 dumbbell filter + same-industry max-1 + T+1 -5% stop; 5Y Sharpe 1.24 -> 2.24).
  - V3-Next+: High turnover / 20bp slippage decay (10bp Sharpe 0.87, 20bp Sharpe 0.56).
  - FB-Next: Weak bear-only marginal edge (10bp Sharpe 0.90, 20bp Sharpe 0.51; overlapped by FORE).
"""
from __future__ import annotations

LEGACY_SPECS = {
    "v3": (
        "V3-Next+",
        "15.5%",
        "−2% 至 −0.5%（不含上界）",
        "VWAP 乖离升序，保留前 10 名",
        "每日最多 2 只（5 仓；T+2 收盘卖，涨停顺延最多 3 次）",
    ),
    "core": (
        "Core-Rebound",
        "15.5%",
        "−5% 至 +6%",
        "前 20 日均额降序",
        "每日最多 2 只（6 仓；T+2 收盘卖，涨停顺延最多 5 次；已升级为 Rebound-S+ v2）",
    ),
    "fb": (
        "FB-Next",
        "15.5%",
        "C2 −3% 至 +3%，C1 −5% 至 −2%",
        "严格首板，C2 优先，同档按开盘缺口升序",
        "按空余仓位，最多 6 仓（T+2 收盘卖，涨停顺延最多 5 次）",
    ),
}

LEGACY_BANDS = {
    "v3": (-200, -50, True),
    "core": (-500, 600, False),
    "C1": (-500, -200, False),
    "C2": (-300, 300, False),
}

LEGACY_SCREENING_NOTES = """
# Original scan() formulas preserved from commit 84bc45d:
#
# V3-Next+ (Top 10 by VWAP dev):
#   ok & (hs >= hma) & (length >= 61) & (last >= 3.0) & (vavg >= 1e8)
#   & (adj_v[-1] + 1e-12 >= adj_v[-61:-1].max(axis=0)) & (amp < 0.06) & np.isfinite(dev)
#
# Core-Rebound:
#   ok & zt[-1] & (~vb_zt[-2]) & (h[-1] > l[-1]) & (length >= 60) & (last >= 3.0)
#   & (vb_zt[-11:-2].sum(axis=0) == 1) & (vb_c[-2] < vb_o[-2]) & (~vb_brk[-2])
#   & (o[-1] >= pc[-1]) & (vavg >= 5e8) & (turn1 < 20.0)
#
# FB-Next (Strict first-board):
#   ok & (zz < zma) & zt[-1] & (~vb_zt[-2]) & (h[-1] > l[-1]) & (o[-1] < up[-1] - 0.005)
#   & (length >= 61) & (a[-1] >= 1e8) & (dev >= 0.015) & (pos_med60 < 1.0) & (turn1 <= 10.0)
#   tier = 'C2' if pos_med60 < 0.70 else 'C1'
#   opening priority: C2 ahead of C1, then open gap ascending, cap = 6
"""
