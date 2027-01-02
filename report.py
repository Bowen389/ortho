"""Markdown and JSON report renderer for ORTHO post-close watchlists and 09:31 open checks."""
from __future__ import annotations

import json
from pathlib import Path

import engines
import feed


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def make_plan(day: str, next_day: str | None, groups: dict[str, dict]) -> dict:
    ordered = {k: groups[k] for k in engines.SPECS}
    pending = [v["name"] for v in ordered.values() if v["missing"]]
    by_code: dict[str, dict] = {}
    for v in ordered.values():
        if v["missing"]:
            continue
        seen_local: set[str] = set()
        for z in v["candidates"]:
            if z["code"] in seen_local:
                continue
            seen_local.add(z["code"])
            by_code.setdefault(z["code"], {"name": z["name"], "engines": []})["engines"].append(v["name"])
    overlaps = {k: v for k, v in by_code.items() if len(v["engines"]) > 1}
    return dict(
        schema=1,
        date=day,
        next_session=next_day,
        complete=not pending,
        pending=pending,
        distinct=len(by_code),
        overlaps=overlaps,
        strategies=ordered,
    )


def render_plan(plan: dict) -> str:
    day = plan["date"]
    target = plan["next_session"] or "下一交易日（交易所日期待确认）"
    active = sum(bool(g["candidates"]) and not g["missing"] for g in plan["strategies"].values())
    total_eng = len(plan["strategies"])
    md = [
        f"# ORTHO-v2 五引擎正交盘后预选 · {day}",
        "",
        f"供 **{target}** 09:31 核对开盘。已确认 **{active} / {total_eng}** 个引擎有候选，共 **{plan['distinct']}** 只不同股票，**{len(plan['overlaps'])}** 只跨引擎重合。",
        "",
    ]
    if plan["pending"]:
        md.extend(["> **部分待核验**：" + "、".join(plan["pending"]) + " 缺换手数据，暂不计入已确认名单，后续补扫继续核实。", ""])

    md += [
        "| 引擎 | 建议权重 | 状态 | 候选数 | 次日开盘区间 | 排序及退出上限 |",
        "|---|---|---|---:|---|---|",
    ]
    for g in plan["strategies"].values():
        n = "待核" if g["missing"] else str(len(g["candidates"]))
        md.append(f"| {g['name']} | {g['weight']} | {g['status']} | {n} | {g['gap']} | {g['rank']}。{g['limit']} |")

    if plan["overlaps"]:
        md.extend(["", "## 跨引擎重合（去重提醒）", ""])
        for c, info in sorted(plan["overlaps"].items()):
            md.append(f"- `{c}` {info['name']}　{'、'.join(info['engines'])}")
        md.extend(["", "重合标的不自动叠加仓位，实盘按单一仓位归属优先级更高或独立空仓的引擎。"])

    md.extend([
        "",
        "## 次日核对清单",
        "",
        "开盘区间已按 0.01 元合法价位收窄至两端包含；除权除息日须按次日真实参考前收重算。停牌、ST/退市风险及开盘封涨跌停一律跳过。",
        "",
    ])
    for g in plan["strategies"].values():
        if not g["candidates"] or g["missing"]:
            continue
        md.extend([
            f"### {g['name']}（权重 {g['weight']}）",
            "",
            f"{g['reason']}。{g['rank']}。{g['limit']}。",
            "",
            "| 序 | 代码 | 名称 | 收盘 | 开盘参考区间（元） | 筛选依据 |",
            "|---:|---|---|---:|---:|---|",
        ])
        for i, z in enumerate(g["candidates"], 1):
            md.append(f"| {i} | `{z['code']}` | {z['name']} | {z['close']:.2f} | **{z['low']:.2f}–{z['high']:.2f}** | {z['note']} |")
        md.append("")

    if not active:
        md.extend([f"本次已核验的 {total_eng} 个引擎均无入选股票。" if not plan["pending"] else "本次暂无可确认的入选股票。", ""])

    md += [
        "## 门控与核验摘要",
        "",
        "| 引擎 | 状态 | 门控与核验说明 |",
        "|---|---|---|",
    ]
    for g in plan["strategies"].values():
        note = g["reason"]
        if g["missing"]:
            note += " · 待核验 " + "、".join(g["missing"])
        md.append(f"| {g['name']} | {g['status']} | {note} |")

    md += [
        "",
        f"[当日结构化数据]({day}.json) · [最新开盘核对](open/latest.md)",
        "",
        "ORTHO 仅做研究预选与模拟复核，未接入券商、不读取实盘持仓或自动下单。",
        "",
    ]
    return "\n".join(md)


def render_open(res: dict) -> str:
    day = res["date"]
    md = [
        f"# ORTHO-v2 五引擎 09:31 开盘核对 · {day}",
        "",
        f"对应盘后预选 **{res['signal_date']}** · 核对时间 `{res['checked']}` · 共 **{res['triggered_engines']}** 个引擎触发，涉及 **{res['distinct_triggers']}** 只不同股票。",
        "",
    ]
    if not res["complete"]:
        md.extend(["> **提示**：上一交易日盘后存在待核验引擎，对应模块本次暂停。", ""])

    md += [
        "| 引擎 | 建议权重 | 开盘状态 | 触发标的 |",
        "|---|---|---|---|",
    ]
    for g in res["strategies"].values():
        hits = "、".join(f"`{z['code']}` {z['name']} ({z['open']:.2f}, {z['gap_pct']:+.2f}%)" for z in g["triggered"]) or "—"
        md.append(f"| {g['name']} | {g['weight']} | {g['status']} | {hits} |")

    if res["overlaps"]:
        md.extend(["", "## 触发重合提醒", ""])
        for c, engs in sorted(res["overlaps"].items()):
            md.append(f"- `{c}` 同时触发：{'、'.join(engs)}（勿重复叠加仓位）")

    md.extend(["", "## 逐只核对明细", ""])
    any_row = False
    for g in res["strategies"].values():
        if not g["rows"]:
            continue
        any_row = True
        md.extend([
            f"### {g['name']}",
            "",
            "| 代码 | 名称 | 昨收 | 有效区间 | 正式开盘 | 缺口 | 判定 |",
            "|---|---|---:|---|---:|---:|---|",
        ])
        for r in g["rows"]:
            op_s = f"{r['open']:.2f}" if r["open"] is not None else "—"
            gp_s = f"{r['gap_pct']:+.2f}%" if r["gap_pct"] is not None else "—"
            tag = f" [{r['sub_module']}]" if r["sub_module"] else (f" [{r['tier']}]" if r["tier"] else "")
            md.append(f"| `{r['code']}` | {r['name']}{tag} | {r['close']:.2f} | {r['low']:.2f}–{r['high']:.2f} | {op_s} | {gp_s} | {r['status']} |")
        md.append("")

    if not any_row:
        md.extend(["上一交易日无待核对候选股票。", ""])

    md.extend([
        f"[当日结构化数据]({day}.json) · [返回盘后预选](../latest.md)",
        "",
        "仅核对 09:25 后正式开盘价与当日参考前收；停牌、除权、ST/退市及开盘涨跌停已自动跳过。",
        "",
    ])
    return "\n".join(md)


def intact(path: Path, day: str) -> bool:
    r = read_json(path)
    return (
        r.get("date") == day
        and r.get("complete") is True
        and set(r.get("strategies", {})) == set(engines.SPECS)
        and path.with_suffix(".md").exists()
        and path.with_suffix(".md").read_text(encoding="utf-8") == render_plan(r)
    )


def save_plan(plan: dict, out: Path) -> bool:
    day = plan["date"]
    existing = read_json(out / f"{day}.json")
    if existing.get("date") == day:
        if existing.get("complete") and not plan["complete"]:
            print("保留已核验的完整日报，本次复查存在缺失。", flush=True)
            return False
        if not plan["complete"] and existing.get("strategies"):
            for k, g in existing["strategies"].items():
                if k in plan["strategies"] and not g.get("missing") and plan["strategies"][k]["missing"]:
                    plan["strategies"][k] = g
            plan = make_plan(day, plan["next_session"] or existing.get("next_session"), plan["strategies"])
    text = render_plan(plan)
    data = json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    latest = read_json(out / "latest.json").get("date", "")
    targets = [day, "latest"] if latest <= day else [day]
    for name in targets:
        feed.write(out / f"{name}.md", text)
        feed.write(out / f"{name}.json", data)
    print(text, flush=True)
    return bool(plan["complete"])


def save_open(res: dict, out: Path) -> None:
    day = res["date"]
    dest = out / "open"
    text = render_open(res)
    data = json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    latest = read_json(dest / "latest.json").get("date", "")
    targets = [day, "latest"] if latest <= day else [day]
    for name in targets:
        feed.write(dest / f"{name}.md", text)
        feed.write(dest / f"{name}.json", data)
    print(text, flush=True)
