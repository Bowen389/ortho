"""Public dated A-share market data layer (TDX daily zip + SZSE calendar + Tencent turnover/open)."""
from __future__ import annotations

import calendar as pycal
import datetime as dt
import io
import json
import os
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

CN = ZoneInfo("Asia/Shanghai")
ROOT = Path(__file__).resolve().parent
CACHE = Path(os.getenv("ORTHO_CACHE", ROOT / ".cache"))
SZSE = "https://www.szse.cn/api/report/exchange/onepersistenthour/monthList"
KLINE = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
QT = "https://qt.gtimg.cn/q="
TDX = "https://www.tdx.com.cn/products/data/data/g4day/"
MAIN_SH = ("600", "601", "603", "605")
MAIN_SZ = ("000", "001", "002", "003")
IDX_KEYS = ("sh000300", "sh000852")

FIELDS = ["pc", "open", "high", "low", "close", "volume", "amount"]
COD_DT = np.dtype(dict(
    names=["code", "seq", "name", "cup", "cdn"],
    formats=["S6", "<u2", "S32", "<f8", "<f8"],
    offsets=[0, 32, 40, 118, 126],
    itemsize=150,
))
MD_DT = np.dtype(dict(
    names=FIELDS,
    formats=["<f8"] * 5 + ["<u8", "<f8"],
    offsets=[4, 12, 20, 28, 36, 56, 72],
    itemsize=512,
))

_local = threading.local()


def get(url: str, params: dict | None = None, *, attempts: int = 3, timeout: int = 24) -> bytes:
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
        _local.session.headers["User-Agent"] = "Mozilla/5.0"
    for n in range(attempts):
        try:
            r = _local.session.get(url, params=params, timeout=(8, timeout))
            r.raise_for_status()
            return r.content
        except requests.RequestException as exc:
            if n == attempts - 1 or (exc.response is not None and exc.response.status_code == 404):
                raise
            time.sleep(1 + 2 * n)
    raise RuntimeError("unreachable")


def write(path: Path, content: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    tmp.replace(path)


def anchor(now: dt.datetime) -> str:
    ref = now.astimezone(CN)
    return (ref.date() - dt.timedelta(days=int(ref.hour < 16))).isoformat()


def month(ym: str) -> dict[str, bool]:
    path = CACHE / "calendar" / f"{ym}.json"
    cur_ym = dt.datetime.now(CN).strftime("%Y-%m")
    if path.exists() and ym < cur_ym:
        data = json.loads(path.read_bytes())
    else:
        data = json.loads(get(SZSE, {"month": ym}, attempts=2, timeout=10))["data"]
    flags = {r["jyrq"]: str(r["jybz"]) == "1" for r in data if r["jyrq"].startswith(ym)}
    y, m = map(int, ym.split("-"))
    if len(flags) != pycal.monthrange(y, m)[1]:
        raise ValueError(f"{ym} 交易所日历不完整")
    write(path, json.dumps(data, ensure_ascii=False))
    return flags


def calendar(day: str) -> tuple[bool | None, str | None]:
    """Return (is_open, next_confirmed_session)."""
    d = dt.date.fromisoformat(day)
    if d.weekday() > 4:
        return False, None
    try:
        cal = month(day[:7])
    except Exception:
        cal = {}
    valid = cal.get(day)
    for i in range(1, 20):
        k = (d + dt.timedelta(days=i)).isoformat()
        if k[8:] == "01":
            try:
                cal.update(month(k[:7]))
            except Exception:
                break
        if k not in cal:
            break
        if cal[k]:
            return valid, k
    return valid, None


def session_list(day: str, count: int = 92) -> list[str]:
    start = (dt.date.fromisoformat(day) - dt.timedelta(days=240)).isoformat()
    try:
        raw = get(KLINE, {"param": f"sh000001,day,{start},{day},160,"}, attempts=2, timeout=12)
        recs = json.loads(raw)["data"]["sh000001"]["day"]
        res = sorted({row[0] for row in recs if row[0] <= day and float(row[2]) > 0})
        if res and res[-1] == day and len(res) >= count:
            return res[-count:]
    except Exception as exc:
        print(f"指数交易日接口降级，改用交易所日历。{type(exc).__name__}", flush=True)
    ds: list[str] = []
    d = dt.date.fromisoformat(day)
    for _ in range(9):
        flags = month(d.strftime("%Y-%m"))
        ds.extend(k for k, v in flags.items() if v and k <= day)
        if len(set(ds)) >= count:
            break
        d = d.replace(day=1) - dt.timedelta(days=1)
    res = sorted(set(ds))
    if len(res) < count or res[-1] != day:
        raise RuntimeError(f"无法核实截至 {day} 的最近 {count} 个交易日")
    return res[-count:]


def parse_daily(raw: bytes, day: str) -> pd.DataFrame:
    pieces = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for exchange, pfx in (("sh", MAIN_SH), ("sz", MAIN_SZ)):
            stem = exchange + day.replace("-", "")[2:]
            if any(z.getinfo(stem + ext).file_size > 80_000_000 for ext in (".cod", ".md1")):
                raise ValueError("行情包体积异常")
            recs = np.frombuffer(z.read(stem + ".cod"), dtype=COD_DT)
            bars = np.frombuffer(z.read(stem + ".md1"), dtype=MD_DT)
            if len(recs) != len(bars) or int(recs["seq"].max()) >= len(bars):
                raise ValueError("行情索引长度或序号异常")
            codes = pd.Series(recs["code"].astype(str))
            take = codes.str.startswith(pfx)
            if exchange == "sh":
                take |= codes.isin(["000300", "000852"])
            cr = recs[take.to_numpy()]
            part = pd.DataFrame(bars[cr["seq"]]).round(4)
            part["key"] = exchange + codes[take].reset_index(drop=True)
            part["name"] = ["".join(x.split(b"\0")[0].decode("gbk", "replace").split()) for x in cr["name"]]
            for col in ("cup", "cdn"):
                v = cr[col]
                part[col] = np.where((v > 0) & (v < 1e5), np.round(v, 2), 0.0)
            pieces.append(part)
    frame = pd.concat(pieces, ignore_index=True)
    is_idx = frame["key"].isin(IDX_KEYS)
    valid = (frame["pc"] > 0) & (frame["open"] > 0) & (frame["volume"] > 0) & (frame["close"] > 0) & (frame["amount"] > 0)
    frame = frame[valid | is_idx].copy()
    if (
        len(frame) < 2600
        or frame["key"].duplicated().any()
        or int(is_idx.sum()) != 2
        or not np.isfinite(frame[FIELDS]).all().all()
        or (frame["close"] <= 0).any()
    ):
        raise ValueError(f"{day} 行情不完整")
    frame["date"] = day
    return frame


def daily(day: str) -> pd.DataFrame:
    stamp = day.replace("-", "")
    dest = CACHE / "zip" / f"{stamp}.zip"
    if dest.exists():
        try:
            return parse_daily(dest.read_bytes(), day)
        except Exception:
            dest.unlink(missing_ok=True)
    raw = get(f"{TDX}{stamp}.zip", timeout=48)
    frame = parse_daily(raw, day)
    write(dest, raw)
    return frame


def history(days: list[str]) -> pd.DataFrame:
    with ThreadPoolExecutor(max_workers=5) as pool:
        frames = list(pool.map(daily, days))
    return pd.concat(frames, ignore_index=True)


def turnover(key: str, day: str, close: float) -> tuple[float, float | None]:
    """Return (turnover_pct_today, turnover_pct_5d_avg_or_None) verified against TDX close."""
    c_cents = int(round(float(close) * 100))
    cfile = CACHE / "turn" / day / f"{key}.json"
    if cfile.exists():
        try:
            old = json.loads(cfile.read_bytes())
            if old[:3] == [day, key, c_cents]:
                return float(old[3]), (float(old[4]) if old[4] is not None else None)
        except Exception:
            pass
    start = (dt.date.fromisoformat(day) - dt.timedelta(days=21)).isoformat()
    raw = get(KLINE, {"param": f"{key},day,{start},{day},14,"}, attempts=3, timeout=12)
    bars = json.loads(raw)["data"][key]["day"]
    series = {b[0]: (float(b[2]), float(b[7])) for b in bars if len(b) >= 8 and b[7] and b[0] <= day}
    if day not in series or abs(series[day][0] - close) > 0.005:
        raise ValueError(f"{key} 收盘核对失败")
    vals = [series[d][1] for d in sorted(series)[-5:]]
    if not vals or min(vals) <= 0 or max(vals) > 150 or not np.isfinite(vals).all():
        raise ValueError(f"{key} 换手率异常")
    t1 = float(vals[-1])
    t5 = float(np.mean(vals)) if len(vals) == 5 else None
    write(cfile, json.dumps([day, key, c_cents, t1, t5]))
    return t1, t5


def collect_turns(quotes: dict[str, float], day: str) -> dict[str, tuple[float | None, float | None]]:
    def fetch(pair: tuple[str, float]):
        key, close = pair
        try:
            return key, turnover(key, day, close)
        except Exception as exc:
            print(f"{key} 换手率缺失，单独标记。{type(exc).__name__}", flush=True)
            return key, (None, None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(pool.map(fetch, sorted(quotes.items())))


def opening(codes: set[str], day: str) -> dict[str, dict]:
    """Fetch verified 09:25+ opening auction quotes from Tencent. Fail closed on missing/stale data."""
    watch = sorted(codes)
    if not watch:
        return {}
    stamp = day.replace("-", "")
    out: dict[str, dict] = {}
    for i in range(0, len(watch), 60):
        batch = watch[i : i + 60]
        keys = [("sh" if c.startswith("6") else "sz") + c for c in batch]
        data = get(QT + ",".join(keys), attempts=3, timeout=15).decode("gbk", "replace")
        for line in data.splitlines():
            a = line.split("~")
            if len(a) < 49 or a[2] not in codes or not a[30].startswith(stamp):
                continue
            if a[30][8:14] < "092500":
                continue
            pc = round(float(a[4]) * 100)
            op = round(float(a[5]) * 100)
            out[a[2]] = dict(
                name=a[1].strip(),
                pc=pc,
                open=op,
                cup=round(float(a[47] or 0) * 100),
                cdn=round(float(a[48] or 0) * 100),
            )
    missing = sorted(set(watch) - set(out))
    if missing:
        raise ValueError("缺少当日开盘报价，暂停核对：" + ",".join(missing[:12]))
    return out
