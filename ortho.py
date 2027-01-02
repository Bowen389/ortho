#!/usr/bin/env python3
"""ORTHO-v2: Five orthogonal A-share daily engines (post-close scanner + 09:31 open verifier)."""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import engines
import feed
import opening
import report

OUT = feed.ROOT / "reports"


def run_open(day: str, out: Path, now: dt.datetime, force: bool) -> int:
    if now.date().isoformat() != day or not (dt.time(9, 26) <= now.time() < dt.time(15, 10)):
        print("不在当日 09:26–15:10 开盘核对窗口，跳过。", flush=True)
        return 0
    active, _ = feed.calendar(day)
    if active is False:
        print(f"{day} 休市，跳过开盘核对。", flush=True)
        return 0
    dest = out / "open" / f"{day}.json"
    if dest.exists() and report.read_json(dest).get("complete") and not force:
        print(f"{day} 已有完整开盘核对，不重复拉取。", flush=True)
        return 0
    latest = report.read_json(out / "latest.json")
    if not latest or latest.get("next_session") != day or latest.get("date", "") >= day:
        raise ValueError(f"缺少对应 {day} 的上一交易日盘后预选，停止开盘核对")
    codes = opening.watch_codes(latest)
    quotes = feed.opening(codes, day)
    res = opening.evaluate_open(latest, quotes)
    report.save_open(res, out)
    return 0 if latest.get("complete") else 2


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--date", help="指定信号日 YYYY-MM-DD")
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--open", action="store_true", help="运行 09:31 开盘竞价核对")
    p.add_argument("--force", action="store_true", help="强制重算已有完整报告")
    p.add_argument("--bootstrap", action="store_true", help="向前寻找最近已收盘交易日")
    args = p.parse_args()

    now = dt.datetime.now(feed.CN)
    if args.open:
        return run_open(now.date().isoformat(), args.out, now, args.force)

    cutoff = feed.anchor(now)
    day = dt.date.fromisoformat(args.date or cutoff).isoformat()
    if day > cutoff:
        p.error("只处理截至北京时间 16:00 已收盘的交易日")
    if args.bootstrap and not args.date:
        for _ in range(18):
            if feed.calendar(day)[0] is not False:
                break
            day = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()

    if not args.force and report.intact(args.out / f"{day}.json", day):
        latest_path = args.out / "latest.json"
        latest_d = report.read_json(latest_path).get("date", "")
        if latest_d < day or (latest_d == day and (not report.intact(latest_path, day) or report.read_json(latest_path) != report.read_json(args.out / f"{day}.json"))):
            report.save_plan(report.read_json(args.out / f"{day}.json"), args.out)
        print(f"{day} 五引擎盘后预选已完整，跳过重复扫描。", flush=True)
        return 0

    active, nxt = feed.calendar(day)
    if active is False:
        print(f"{day} 休市，不生成伪日报。", flush=True)
        return 0

    print(f"正在拉取截至 {day} 的 92 个交易日通达信公开日线...", flush=True)
    sessions = feed.session_list(day, count=92)
    panel = feed.history(sessions)
    groups = engines.scan(engines.frames(panel), day)
    plan = report.make_plan(day, nxt, groups)
    ok = report.save_plan(plan, args.out)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
