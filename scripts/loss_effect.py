#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
涨停池亏钱效应分析（loss effect）—— 补上「只看赚钱效应」的盲区。

现有 watch/mainline/lineage 全基于涨停池（赚钱效应）：涨停家数、连板、晋级、资金。
本模块看反面：**上过涨停池的票，后来杀跌/跌停了多少** —— 这是最纯粹的亏钱效应，
也是 ima《怎么判断主线结束》里「中位股批量跌停」「昨日涨停个股跌停」的量化实现。

数据源：开盘啦 pmsl_pmld 盘面亮点
  - TagID=39 人气股杀跌 / TagID=7 权重杀跌 → 逐日带个股代码+题材代码+Detail
  - Detail 解析：含「一字跌停/跌停/触及跌停」=真跌停；「跌超X%」=杀跌幅度；其余=回落
  交叉比对：杀跌票是否在近 N 日的涨停天梯 StockList 里出现过（=涨停池票），
  只统计「涨停池票的杀跌」，过滤从未涨停的票。

用法：
  python kpl_fetch.py loss --date 2026-12-04 [--days 22] [--out csv]
  python kpl_fetch.py loss --date 2026-12-04 --codes 801001,801159   # 只看指定板块
"""
import argparse
import csv
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import mainline as ML      # noqa: E402
import sector_watch as SW  # noqa: E402
from kpl_client import KPLClient, load_config  # noqa: E402

fmt = ML.fmt
KILL_TAGS = {39: "人气股杀跌", 7: "权重杀跌"}


def parse_loss(detail):
    """从 Detail 解析 (跌幅档, 幅度%)。档：一字跌停/跌停/触及跌停/跌超X%/回落。"""
    det = str(detail or "")
    if "一字跌停" in det:
        return "一字跌停", -10.0
    if "触及跌停" in det:
        return "触及跌停", -10.0
    if "跌停" in det:
        return "跌停", -10.0
    m = re.search(r"跌超\s*([\d.]+)\s*%", det)
    if m:
        return "跌超", -float(m.group(1))
    m = re.search(r"大幅回落|回落", det)
    return ("回落", None) if m else ("其他", None)


def collect_loss(cfg, c, ctx=None):
    """抓近N日杀跌亮点 + 交叉涨停池，返回分析上下文。ctx 可外部传入复用（如 lineage）。"""
    if ctx is None:
        ctx = ML.collect(cfg, c)
    cache = SW.load_cache(cfg["date"], cfg.get("refresh", False))
    lb = ctx["lb_dates"]

    # 1) 涨停池按时序滚动：每只票的首次涨停日（用于判断杀跌时是否已入池）
    first_zt = {}
    for d8 in lb:
        for code, members in ctx["zt_members"].get(d8, {}).items():
            for sc in members:
                if sc and sc not in first_zt:
                    first_zt[sc] = d8

    # 2) 抓每日杀跌亮点，交叉涨停池（只认杀跌日当天或之前已入池的票）
    events = []
    for d8 in lb:
        # 截止当日已入池的股票集合（时序正确：不用未来数据）
        pool_asof = {sc: fd for sc, fd in first_zt.items() if fd <= d8}
        d = SW.cached_call(c, cache, "pmsl_pmld", Date=fmt(d8))
        for it in (d.get("List") or []):
            if it.get("TagID") not in KILL_TAGS:
                continue
            zscode = str(it.get("ZSCode") or "").strip()
            zsname = str(it.get("ZSName") or "").strip()
            tag = KILL_TAGS[it["TagID"]]
            for s in (it.get("StockList") or []):
                if not isinstance(s, (list, tuple)) or len(s) < 2:
                    continue
                sc, sn = str(s[0]).strip(), str(s[1]).strip()
                if not sc:
                    continue
                kind, pct = parse_loss(it.get("Detail", ""))
                in_pool = sc in pool_asof
                events.append({
                    "date": d8, "code": sc, "name": sn, "zscode": zscode, "zsname": zsname,
                    "tag": tag, "kind": kind, "pct": pct, "in_pool": in_pool,
                    "pool_since": pool_asof.get(sc, ""), "detail": it.get("Detail", ""),
                })
    SW.save_cache(cfg["date"], cache)
    ctx.update({"pool": first_zt, "events": events})
    return ctx


def run_loss(cfg, client=None, encoding="utf-8-sig"):
    c = client or KPLClient(load_config(None))
    ctx = collect_loss(cfg, c)
    events = ctx["events"]
    pool_events = [e for e in events if e["in_pool"]]
    dt_stop = [e for e in pool_events if e["kind"] in ("一字跌停", "跌停", "触及跌停")]
    dt_drop = [e for e in pool_events if e["kind"] == "跌超"]

    # 按题材代码聚合（用亮点的 ZSCode，即市场当下归类）
    by_zs = {}
    for e in pool_events:
        k = (e["zscode"], e["zsname"])
        rec = by_zs.setdefault(k, {"events": [], "stop": 0, "drop": 0})
        rec["events"].append(e)
        if e["kind"] in ("一字跌停", "跌停", "触及跌停"):
            rec["stop"] += 1
        elif e["kind"] == "跌超":
            rec["drop"] += 1

    # 主线板块（mainline≥6）的亏钱效应
    rows = [ML.score_one(code, ctx) for code in (cfg.get("codes") or ctx["selected"])]
    mains = [r for r in rows if r["总分"] >= 6]
    U = ctx["U"]
    print(f"涨停池亏钱效应 | 复盘日 {cfg['date']} | 窗口 {fmt(ctx['lb_dates'][0])}~{fmt(ctx['lb_dates'][-1])} "
          f"({len(ctx['lb_dates'])}日)")
    print(f"涨停池 {len(ctx['pool'])} 只票 | 杀跌亮点 {len(events)} 条 | 其中涨停池票杀跌 {len(pool_events)} 条 "
          f"(跌停{len(dt_stop)} / 跌超{len(dt_drop)})")

    # 按复盘日附近（近3日）聚焦
    near = ctx["lb_dates"][-3:]
    print(f"\n===== 主线板块亏钱效应（近3日 {fmt(near[0])}~{fmt(near[-1])}）=====")
    print(f"{'板块':<18}{'涨停池杀跌':>8}{'跌停':>6}{'跌超':>6}  代表个股(最近)")
    main_hits = []
    for r in mains:
        code = r["题材代码"]
        hits = [e for e in pool_events if e["date"] in near and
                (e["zscode"] == code or U.top(e["zscode"]) == code)]
        stopn = sum(1 for e in hits if e["kind"] in ("一字跌停", "跌停", "触及跌停"))
        dropn = sum(1 for e in hits if e["kind"] == "跌超")
        rep = "; ".join(f"{e['name']}({e['kind']})" for e in hits[-3:])
        label = f"{code} {r['题材名称']}"[:18]
        print(f"{label:<18}{len(hits):>8}{stopn:>6}{dropn:>6}  {rep}")
        main_hits.append({"code": code, "name": r["题材名称"], "n": len(hits), "stop": stopn,
                          "drop": dropn, "rep": rep})

    # 逐日亏钱趋势（涨停池杀跌家数）
    print(f"\n===== 逐日涨停池杀跌趋势 =====")
    daily = []
    for d8 in ctx["lb_dates"]:
        n = sum(1 for e in pool_events if e["date"] == d8)
        st = sum(1 for e in pool_events if e["date"] == d8 and e["kind"] in ("一字跌停", "跌停", "触及跌停"))
        mkt = ctx["market"].get(d8, 0)  # 全市场涨停家数
        print(f"  {fmt(d8)}: 涨停池杀跌{n:>3} (触及跌停{st:>2}) | 全市场涨停{mkt:>3}")
        daily.append({"date": fmt(d8), "n": n, "stop": st, "market": mkt})

    if cfg.get("out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["out"])) or ".", exist_ok=True)
        cols = ["日期", "股票代码", "股票名称", "题材代码", "题材名称", "标签", "跌幅档",
                "幅度%", "涨停池票", "入池日", "Detail"]
        with open(cfg["out"], "w", encoding=encoding, newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for e in sorted(events, key=lambda x: (x["date"], -x["pct"] if x["pct"] else 0)):
                w.writerow([fmt(e["date"]), e["code"], e["name"], e["zscode"], e["zsname"],
                            e["tag"], e["kind"], e["pct"], "是" if e["in_pool"] else "否",
                            fmt(e["pool_since"]) if e["pool_since"] else "", e["detail"]])
        print(f"\n[OK] 亏钱效应明细 CSV -> {cfg['out']} ({len(events)} 行)")

    # 逐日汇总 CSV（惯性对比用：与 profit 的逐日总分对齐）
    if cfg.get("summary_out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["summary_out"])) or ".", exist_ok=True)
        with open(cfg["summary_out"], "w", encoding=encoding, newline="") as f:
            w = csv.writer(f)
            # 「其中触及跌停家数」口径说明（2026-12-08 用户确认改名）：来自盘面亮点 Detail 文案的
            # 「跌停/一字跌停/触及跌停」事件数，**盘中触及也计**，与收盘跌停家数（profit 表的
            # 「跌停家数/实际跌停家数」，来自 zhangfu_detail DT/SJDT 或 home_getinfo.tDieTing）不是一回事，
            # 所以会大于当日收盘跌停数（如 12-08：触及 7 家 vs 收盘去 ST 4 家）。改名避免误读。
            w.writerow(["日期", "涨停池杀跌家数", "其中触及跌停家数", "全市场涨停家数"])
            for r in daily:
                w.writerow([r["date"], r["n"], r["stop"], r["market"]])
        print(f"[OK] 亏钱效应逐日汇总 CSV -> {cfg['summary_out']} ({len(daily)} 行)")
    return ctx


def main():
    ap = argparse.ArgumentParser(description="涨停池亏钱效应分析（涨停池票的杀跌/跌停）")
    ap.add_argument("--date", default="2026-12-04")
    ap.add_argument("--days", type=int, default=3, help="入选窗口N天")
    ap.add_argument("--lookback", type=int, default=22, help="涨停池/杀跌回溯交易日数")
    ap.add_argument("--strength-min", type=float, default=5000)
    ap.add_argument("--zt-min", type=int, default=5)
    ap.add_argument("--codes", help="只看指定板块(逗号分隔)")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--out", default="", help="亏钱效应明细 CSV")
    args = ap.parse_args()
    cfg = {"date": args.date, "days": args.days, "lookback": args.lookback,
           "strength_min": args.strength_min, "zt_min": args.zt_min,
           "codes": [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None,
           "refresh": args.refresh, "out": args.out}
    run_loss(cfg)


if __name__ == "__main__":
    main()
