"""09:31 unified opening auction verifier across all 7 orthogonal engines."""
from __future__ import annotations

import datetime as dt
import re
from statistics import median

import engines
import feed


def _valid_quote(q: dict | None, ref_close_cents: int) -> bool:
    if not q or not q.get("open") or q.get("pc") != ref_close_cents:
        return False
    nm = str(q.get("name", "")).strip().upper()
    if not nm or re.search(r"ST|退|^[NCS]", nm):
        return False
    cup = int(q.get("cup") or 0)
    if cup not in (0, engines.upper_cents(ref_close_cents)):
        return False
    return True


def evaluate_open(plan: dict, quotes: dict[str, dict]) -> dict:
    """Evaluate every candidate in all 7 engines against verified 09:25+ opening quotes."""
    fore_univ = plan["strategies"]["fore"].get("sealed_universe", {})

    def peer_gap(code: str) -> float | None:
        info = fore_univ.get(code)
        if not info:
            return None
        q = quotes.get(code)
        if not _valid_quote(q, info["close_cents"]):
            return None
        return 100.0 * (q["open"] - q["pc"]) / q["pc"]

    def peers_positive(peers: list[str]) -> bool:
        vals = [v for v in (peer_gap(c) for c in peers) if v is not None]
        return bool(vals) and median(vals) > 0.0

    results: dict[str, dict] = {}
    triggers_by_code: dict[str, list[str]] = {}

    for key, g in plan["strategies"].items():
        if g.get("missing"):
            results[key] = dict(name=g["name"], weight=g["weight"], status="盘后待核，暂停", triggered=[], rows=[])
            continue
        if not g.get("candidates"):
            results[key] = dict(name=g["name"], weight=g["weight"], status=g["status"], triggered=[], rows=[])
            continue

        rows = []
        eligible = []
        for idx_c, x in enumerate(g["candidates"]):
            code = x["code"]
            ref_c = int(x["close_cents"])
            q = quotes.get(code)
            op = int(q["open"]) if q and q.get("open") else 0
            gap_pct = (100.0 * (op - ref_c) / ref_c) if (q and q.get("pc") == ref_c and op > 0) else None
            dn, up = engines.lower_cents(ref_c), engines.upper_cents(ref_c)

            if not _valid_quote(q, ref_c):
                st = "参考价变化/风险/停牌跳过"
            elif not (dn < op < up):
                st = "开盘封涨跌停跳过"
            elif not (int(x["low_cents"]) <= op <= int(x["high_cents"])):
                st = "区间外"
            elif key == "fore" and x.get("sub_module") == "M2" and not peers_positive(x.get("industry_peers", [])):
                st = "同业封板股开盘中位数 ≤0"
            else:
                st = "合格"
                eligible.append((idx_c, x, op, gap_pct))

            rows.append(dict(
                code=code, name=x["name"], close=x["close"],
                low=x["low"], high=x["high"], open=(op / 100.0 if op else None),
                gap_pct=(round(gap_pct, 2) if gap_pct is not None else None),
                tier=x.get("tier", ""), sub_module=x.get("sub_module", ""),
                status=st,
            ))

        # Apply engine-specific ranking & slot cap
        if key == "fb":
            # C2 ahead of C1, then open gap ascending
            eligible.sort(key=lambda t: (0 if t[1].get("tier") == "C2" else 1, t[3], t[1]["code"]))
            cap = 6
        elif key == "fore":
            # C ahead of M2; if any C triggers, only C
            c_only = [t for t in eligible if t[1].get("sub_module") == "C"]
            if c_only:
                # Standard [-5%, -3%) ahead of expanded [-3%, -2%), then amount desc
                c_only.sort(key=lambda t: (0 if t[2] * 100 < 97 * int(t[1]["close_cents"]) else 1, -int(t[1].get("amount", 0)), t[1]["code"]))
                eligible = c_only
            else:
                eligible.sort(key=lambda t: (-int(t[1].get("amount", 0)), t[1]["code"]))
            cap = 2
        elif key in ("rl", "g3", "b2"):
            cap = 1
        else:
            cap = 2

        chosen = eligible[:cap]
        chosen_keys = {(t[1]["code"], t[1].get("sub_module", "")) for t in chosen}
        for r in rows:
            if r["status"] == "合格":
                if (r["code"], r["sub_module"]) in chosen_keys:
                    r["status"] = "★ 触发入选"
                elif key == "fore" and r["sub_module"] == "M2" and any(t[1].get("sub_module") == "C" for t in chosen):
                    r["status"] = "当日 C 优先跳过"
                else:
                    r["status"] = "名额已满"

        trig = [
            dict(
                code=t[1]["code"], name=t[1]["name"], open=t[2] / 100.0,
                gap_pct=round(t[3], 2), tier=t[1].get("tier", ""), note=t[1]["note"],
            )
            for t in chosen
        ]
        for z in trig:
            triggers_by_code.setdefault(z["code"], []).append(g["name"])

        results[key] = dict(
            name=g["name"],
            weight=g["weight"],
            status=("已触发" if trig else "未触发"),
            triggered=trig,
            rows=rows,
        )

    overlaps = {c: engs for c, engs in triggers_by_code.items() if len(engs) > 1}
    return dict(
        schema=1,
        signal_date=plan["date"],
        date=plan["next_session"],
        checked=dt.datetime.now(feed.CN).isoformat(timespec="seconds"),
        complete=plan["complete"],
        triggered_engines=sum(bool(v["triggered"]) for v in results.values()),
        distinct_triggers=len(triggers_by_code),
        overlaps=overlaps,
        strategies=results,
    )


def watch_codes(plan: dict) -> set[str]:
    codes: set[str] = set()
    for key, g in plan["strategies"].items():
        if g.get("missing"):
            continue
        for x in g.get("candidates", []):
            codes.add(x["code"])
            if key == "fore" and x.get("sub_module") == "M2":
                codes.update(x.get("industry_peers", []))
    return codes
