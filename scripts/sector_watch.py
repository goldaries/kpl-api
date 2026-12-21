#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
板块关注池分析（复盘"板块部分"标准 · 2026-12-07 用户定稿，固化到 kpl-data-fetch skill）

入选标准（用户原话）：
  1. 取 N 天数据（暂定 N=3），看"板块强度"和"涨停天梯"。
  2. 入选：板块在 N 天内出现过「强度 > 5000」或「板块当日涨停数 >= 5」（任一满足）。
  3. 只分析这些入选板块（不再罗列全市场板块）。
  4. 每个入选板块往前看不超过 1 个月（默认 22 交易日）明细，从最早端裁掉不达标日，
     直到第一次达标日 = 本轮启动日。
  5. 【2026-12-07 新增】统计每个板块「启动日 → 复盘日」累计涨停家数，
     只用涨停天梯口径（用户 2026-12-07 定稿：全景口径把蹭概念的成分股涨停也算进来，
     不代表当下市场认知；天梯归类虽不完美但是当天情绪投票形成的题材归属，故只取天梯）。

数据源全部来自 kpl-data-fetch 开盘啦接口：
  - zt_tianti.ZhuShuList      → 候选题材 + 当日题材涨停家数（涨停唯一口径）
  - plate_history.List[1]     → 强度值
  - zs_kline                  → 交易日序列
  - sector_universe           → 代码→名称 + 父子归类（板块合集）

用法：
  python kpl_fetch.py watch --date 2026-12-04                    # 正式入口（推荐）
  python sector_watch.py --date 2026-12-04                       # 独立运行等价
  python sector_watch.py --date 2026-12-04 --refresh             # 强制重取接口
  python sector_watch.py --date 2026-12-04 --out detail.csv --summary-out sum.csv
"""
import argparse
import csv
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from kpl_client import KPLClient, load_config, KPLApiError  # noqa: E402
from sector_universe import load_universe  # noqa: E402  板块合集：代码->名称/父子归类

CACHE_DIR = os.path.join(os.path.dirname(HERE), "_cache", "sector_watch")


def cache_path(date_s: str) -> str:
    return os.path.join(CACHE_DIR, f"raw_{date_s.replace('-', '')}.json")


def load_cache(date_s: str, refresh: bool) -> dict:
    os.makedirs(CACHE_DIR, exist_ok=True)
    p = cache_path(date_s)
    if os.path.isfile(p) and not refresh:
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return {"calls": {}}


def save_cache(date_s: str, cache: dict) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    json.dump(cache, open(cache_path(date_s), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def cached_call(c: KPLClient, cache: dict, api: str, **kw):
    key = api + "|" + "&".join(f"{k}={v}" for k, v in sorted(kw.items()))
    calls = cache.setdefault("calls", {})
    if key in calls:
        return calls[key]
    last_err = None
    for attempt in range(3):
        try:
            d = c.call(api, **kw)
            calls[key] = d
            return d
        except KPLApiError as e:
            last_err = e
            time.sleep(0.6 * (attempt + 1))
    # 失败结果**不落盘**：盘后统计可能随后才入库（如 12-07 的 zt_expression），
    # 缓存 __error__ 会导致数据入库后仍永远取不到。下次调用必须重新请求。
    return {"__error__": str(last_err)}


def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def run_watch(cfg, client=None, encoding="utf-8-sig"):
    """板块关注池分析主逻辑。cfg 需含 date/days/lookback/strength_min/zt_min/refresh/out/summary_out。"""
    date_s = cfg["date"]
    N = cfg["days"]
    c = client or KPLClient(load_config(None))
    U = load_universe()
    cache = load_cache(date_s, cfg.get("refresh", False))

    fmt = lambda d8: f"{d8[:4]}-{d8[4:6]}-{d8[6:]}"

    # ---- 交易日序列（zs_kline）----
    kl = cached_call(c, cache, "zs_kline", Type="d", st=2000)
    xs = [str(x) for x in (kl.get("x") or [])]
    target = date_s.replace("-", "")
    if target in xs:
        end_i = xs.index(target)
    else:
        prev = [i for i, x in enumerate(xs) if x < target]
        if not prev:
            raise SystemExit(f"K线序列内无 {target} 及之前交易日")
        end_i = prev[-1]
        print(f"[提示] {date_s} 非交易日，回退到 {xs[end_i]}")
    window_idxs = list(range(max(0, end_i - N + 1), end_i + 1))
    lb_idxs = list(range(max(0, end_i - cfg["lookback"] + 1), end_i + 1))
    window_dates = [xs[i] for i in window_idxs]
    lb_dates = [xs[i] for i in lb_idxs]
    print(f"复盘日 {date_s} | N={N}窗口 {fmt(window_dates[0])}~{fmt(window_dates[-1])} "
          f"| 近1月 {fmt(lb_dates[0])}~{fmt(lb_dates[-1])} ({len(lb_dates)}交易日)")

    # ---- 阶段A：近1月每天涨停天梯题材汇总（候选池 + 每天涨停家数 + 个股明细）----
    # StockList 个股字段(15列): [0]代码 [1]名称 [2]连板数 [4]题材代码 [5]题材名
    #                           [11]区间板数(如"5天4板") [12]? [13]累计板数 [14]累计天数
    zt_by_day, name_of = {}, {}
    zt_stock_members = {}  # d8 -> {题材代码: [股票代码,...]} 权威明细源(ZhuShuList代码串)
    stock_by_day = {}   # d8 -> [ {code,name,lianban,plate,plate_name,qijian}, ... ] 个股涨停明细(补连板)
    code_name = {}      # 股票代码 -> 名称（全局，补 ZhuShuList 代码串用）
    lianban_by_code = {}  # d8 -> {股票代码: (连板, 区间板数)}
    for d8 in lb_dates:
        d = cached_call(c, cache, "zt_tianti", Date=fmt(d8))
        zs = d.get("ZhuShuList") or []
        m = {}
        for z in zs:
            code = str(z[0]).strip() if len(z) > 0 else ""
            nm = str(z[1]).strip() if len(z) > 1 else ""
            cnt = z[2] if len(z) > 2 else 0
            if not code or nm == "其他":
                continue
            m[code] = cnt
            name_of[code] = nm
        zt_by_day[d8] = m
        # 个股明细权威源 = ZhuShuList 第5列代码串（实测家数==代码串长度 268/268），
        # 与累计涨停家次严格同源；StockList 题材代码匹配会串味，不用于取数。
        for z in zs:
            code = str(z[0]).strip() if len(z) > 0 else ""
            if not code or str(z[1]).strip() == "其他":
                continue
            for sc in (str(z[4]).split(",") if len(z) > 4 else []):
                sc = sc.strip()
                if sc:
                    zt_stock_members.setdefault(d8, {}).setdefault(code, []).append(sc)
        sl = []
        for grp in (d.get("StockList") or []):
            for s in (grp or []):
                if not isinstance(s, (list, tuple)) or len(s) < 2:
                    continue
                scode = str(s[0]).strip()
                sname = str(s[1]).strip()
                if not scode:
                    continue
                code_name[scode] = sname
                lianban_by_code.setdefault(d8, {})[scode] = (
                    s[2] if len(s) > 2 else None,
                    str(s[11]).strip() if len(s) > 11 and s[11] else "",
                )
                sl.append({
                    "代码": scode, "名称": sname,
                    "连板": s[2] if len(s) > 2 else None,
                    "题材代码": str(s[4]).strip() if len(s) > 4 else "",
                    "题材名": str(s[5]).strip() if len(s) > 5 else "",
                    "区间板数": str(s[11]).strip() if len(s) > 11 and s[11] else "",
                })
        stock_by_day[d8] = sl
    save_cache(date_s, cache)
    print(f"  涨停天梯 {len(lb_dates)} 天完成；近1月题材 {len(name_of)} 个 / 个股明细 {len(code_name)} 只")

    # ---- 阶段B：候选池 = N 天窗内天梯出现过题材的并集 ----
    candidates = set()
    for d8 in window_dates:
        candidates.update(zt_by_day.get(d8, {}).keys())

    # ---- 阶段C：候选题材近1月每天强度 ----
    strength_by = {}
    for j, code in enumerate(sorted(candidates), 1):
        sm = {}
        for d8 in lb_dates:
            d = cached_call(c, cache, "plate_history", PlateID=code, Date=fmt(d8))
            lst = d.get("List") or []
            if lst and isinstance(lst[0], (list, tuple)):
                lst = lst[0]
            sm[d8] = lst[1] if len(lst) > 1 else None
        strength_by[code] = sm
        if j % 5 == 0:
            save_cache(date_s, cache)
    save_cache(date_s, cache)

    # ---- 阶段D：入选判定（N 天内 强度>阈值 或 天梯涨停>=阈值）----
    def qualified(code, d8):
        s = strength_by.get(code, {}).get(d8)
        z = zt_by_day.get(d8, {}).get(code, 0)
        return (num(s) and s > cfg["strength_min"]) or (num(z) and z >= cfg["zt_min"])

    selected = []
    for code in sorted(candidates):
        hits = []
        for d8 in window_dates:
            s = strength_by.get(code, {}).get(d8)
            z = zt_by_day.get(d8, {}).get(code, 0)
            reasons = []
            if num(s) and s > cfg["strength_min"]:
                reasons.append(f"强度{s:.0f}>{cfg['strength_min']:.0f}")
            if num(z) and z >= cfg["zt_min"]:
                reasons.append(f"涨停{z}>={cfg['zt_min']}")
            if reasons:
                hits.append((d8, "+".join(reasons)))
        if hits:
            selected.append((code, hits))

    # ---- 阶段E：明细裁剪 + 启动日→复盘日累计涨停统计 ----
    all_rows, summary, stock_rows = [], [], []
    print(f"\n===== 入选关注板块 {len(selected)} 个（只分析这些）=====")
    for code, hits in selected:
        start_pos = None
        for pos, d8 in enumerate(lb_dates):
            if qualified(code, d8):
                start_pos = pos
                break
        if start_pos is None:
            continue
        kept = lb_dates[start_pos:]
        nm = U.name(code) or name_of.get(code, "?")
        topc = U.top(code)
        grp = f" ⊆ {U.name(topc)}" if topc and topc != code else ""

        # 累计涨停（启动日→复盘日）：涨停天梯家数逐日求和（唯一口径）
        cum_zt = sum((zt_by_day.get(d8, {}).get(code, 0) or 0) for d8 in kept)
        n_days = len(kept)
        window_hits = ", ".join(f"{fmt(d8)}[{r}]" for d8, r in hits)

        print(f"\n  【{code} {nm}{grp}】启动日 {fmt(kept[0])} | 本轮 {n_days} 交易日 "
              f"| 累计涨停 {cum_zt}家次")
        print(f"    入选窗口命中: {window_hits}")
        print(f"    {'日期':<12}{'强度':>8}{'涨停家数':>9}  达标")
        for d8 in kept:
            s = strength_by.get(code, {}).get(d8)
            z = zt_by_day.get(d8, {}).get(code, 0)
            tag = "★" if qualified(code, d8) else " "
            ss = f"{s:.0f}" if num(s) else "--"
            print(f"    {fmt(d8):<12}{ss:>8}{z:>9}  {tag}")
            all_rows.append({
                "题材代码": code, "题材名称": nm,
                "所属一级板块": U.name(topc) if topc else "",
                "日期": fmt(d8), "强度": s, "涨停家数": z,
                "达标": "是" if qualified(code, d8) else "否",
                "入选窗口命中": "是" if d8 in window_dates and qualified(code, d8) else "否",
                "本轮累计涨停": cum_zt,
            })
            # 个股涨停明细：权威源 = ZhuShuList 代码串（与涨停家次严格同源），
            # 名称/连板从 StockList 建的映射补齐。
            lb_map = lianban_by_code.get(d8, {})
            for sc in zt_stock_members.get(d8, {}).get(code, []):
                lianban, qijian = lb_map.get(sc, (None, ""))
                stock_rows.append({
                    "题材代码": code, "题材名称": nm,
                    "所属一级板块": U.name(topc) if topc else "",
                    "日期": fmt(d8),
                    "股票代码": sc, "股票名称": code_name.get(sc, ""),
                    "连板数": lianban, "区间板数": qijian,
                })
        summary.append({
            "题材代码": code, "题材名称": nm, "所属一级板块": U.name(topc) if topc else "",
            "本轮启动日": fmt(kept[0]), "复盘日": fmt(kept[-1]), "本轮交易日数": n_days,
            "累计涨停家次": cum_zt,
            "入选窗口命中": window_hits,
        })

    # ---- 汇总表（每板块一行）----
    print(f"\n===== 累计涨停汇总（启动日 → 复盘日）=====")
    print(f"{'板块':<22}{'启动日':<12}{'交易日':>6}{'累计涨停':>12}")
    for s in summary:
        label = f"{s['题材代码']} {s['题材名称']}"[:22]
        print(f"{label:<22}{s['本轮启动日']:<12}{s['本轮交易日数']:>6}"
              f"{s['累计涨停家次']:>12}")

    # ---- 落盘 ----
    if cfg.get("out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["out"])) or ".", exist_ok=True)
        cols = ["题材代码", "题材名称", "所属一级板块", "日期", "强度", "涨停家数",
                "达标", "入选窗口命中", "本轮累计涨停"]
        with open(cfg["out"], "w", encoding=encoding, newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(all_rows)
        print(f"\n[OK] 明细 CSV -> {cfg['out']} ({len(all_rows)} 行)")
    if cfg.get("summary_out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["summary_out"])) or ".", exist_ok=True)
        cols = ["题材代码", "题材名称", "所属一级板块", "本轮启动日", "复盘日", "本轮交易日数",
                "累计涨停家次", "入选窗口命中"]
        with open(cfg["summary_out"], "w", encoding=encoding, newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(summary)
        print(f"[OK] 汇总 CSV -> {cfg['summary_out']} ({len(summary)} 行)")
    if cfg.get("stock_out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["stock_out"])) or ".", exist_ok=True)
        cols = ["题材代码", "题材名称", "所属一级板块", "日期", "股票代码", "股票名称", "连板数", "区间板数"]
        with open(cfg["stock_out"], "w", encoding=encoding, newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(stock_rows)
        # 去重个股统计（同一只票本轮多日涨停算多次，这里给独立个股数）
        uniq = len({r["股票代码"] for r in stock_rows})
        print(f"[OK] 个股涨停明细 CSV -> {cfg['stock_out']} ({len(stock_rows)} 行 / {uniq} 只不同个股)")
    return {"selected": selected, "summary": summary, "detail": all_rows, "stocks": stock_rows}


def main():
    ap = argparse.ArgumentParser(description="板块关注池分析（N天强度/涨停筛选 + 启动日累计涨停）")
    ap.add_argument("--date", default="2026-12-04", help="复盘日 YYYY-MM-DD")
    ap.add_argument("--days", type=int, default=3, help="N 天入选窗口（默认3）")
    ap.add_argument("--lookback", type=int, default=22, help="近1月明细交易日数（默认22）")
    ap.add_argument("--strength-min", type=float, default=5000, help="强度阈值 >（默认5000）")
    ap.add_argument("--zt-min", type=int, default=5, help="涨停阈值 >=（默认5）")
    ap.add_argument("--refresh", action="store_true", help="强制重取接口（忽略缓存）")
    ap.add_argument("--out", default="", help="明细 CSV 路径")
    ap.add_argument("--summary-out", default="", help="汇总 CSV 路径（每板块一行，含累计涨停）")
    ap.add_argument("--stock-out", default="", help="个股涨停明细 CSV 路径（启动日→复盘日每板块涨停个股）")
    args = ap.parse_args()
    cfg = {"date": args.date, "days": args.days, "lookback": args.lookback,
           "strength_min": args.strength_min, "zt_min": args.zt_min, "refresh": args.refresh,
           "out": args.out, "summary_out": args.summary_out, "stock_out": args.stock_out}
    run_watch(cfg)


if __name__ == "__main__":
    main()
