#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
主线判定（ima《怎么判定主线》两层漏斗 · 2026-12-13 用户改为新版）

依据 ima 知识库《怎么判定主线》(新版，URL aanmlcviybd42) /《05-什么是主线》，对
「板块关注池入选板块」（watch 标准：N天窗强度>5000或涨停≥5）走两层漏斗：

【第一层 容量门槛（一票否决，硬门槛3项；用户 2026-12-13 按建议采纳 note 版口径）】
  ① 板块成交额占全市场比例  连续3天 ≥8%        （plate_history.List[2] 板块成交额 / 交易大师880003全市场成交额）
  ② 板块日均成交额          ≥300亿(随市场总量调整)（List[2] 窗口均值）
  ③ 龙头单日成交额          ≥30亿               （板块内最高标/流通市值最大中军，交易大师个股bars turnover）
  硬门槛判定：①②③ 任意一项不达标 → 直接判「非市场主线」，不进第二层打分。
  软门槛（数据不全，仅提示不否决）：
  ④ 容量票数量 市值>100亿标的≥3只 —— 用天梯当日涨停票流通市值近似（非总市值/非全成分股）
  ⑤ 产业链纵深 至少2环节 —— 纯定性无字段，输出里提示人工判断。
  阈值可命令行调：--cap-ratio(默认8) / --cap-amt(默认300亿) / --cap-leader(默认30亿)。

【第二层 6项打分（各0-2分，总分12；只在容量硬门槛达标的板块中进行）】
  ① 涨停持续天数       ≤1天=0 / 2天=1 / ≥3天=2
  ② 高度与梯队         ≤3板或孤龙=0 / 4板或有高度无梯队=1 / ≥5板且3-2-1梯队完整=2
                         （新版：孤龙高标降为1分，避免一只票撑起一个板块被误判）
  ③ 首板→二板晋级率    <20%=0 / 20-30%=1 / ≥30%=2
  ④ 涨停密度(辅助)     <5%=0 / 5-10%=1 / ≥10%=2   （开盘啦无成分股数，用集中度(题材涨停/全市场涨停)替代）
  ⑤ 分歧日抗跌性       弱于全市场=0 / 同步=1 / 逆势维持=2（最关键的试金石）
  ⑥ 集中度趋势(新增)   单日冲高回落=0 / 高位横盘但涨停减少=1 / 连续3天占比上升=2
  总分 9-12 市场主线 / 6-8 强支线·主线候选 / ≤5 轮动支线或噪音。
  补充：峰值在窗口中段而非最后两天（最后一天爆发往往是尾声）——单独标注。
  主线确认日：把评估终点从窗口起点逐日推到复盘日（累积窗口），
  首次总分≥9 那天即「成为主线之日」；只对当前判为主线的板块计算。

【主线结束判定 end / kpl_fetch.py lineend 命令】ima《怎么判断主线结束》未随新版改，保持原样：
  5项×0-2分(总分10)，分数越低越接近终结：≥7健康 / 4-6分歧退潮预警 / ≤3终结。
  ①龙头状态 ②梯队完整度 ③涨停家数趋势 ④分歧日抗跌 ⑤资金流向(主力净额plate_history.List[3])。
  无个股跌停数据 → ①②用最高连板延续/梯队断层近似。
  结束点：从确认日起逐日回溯健康度，连续2日≤3 才确认终结（过滤单日毛刺/系统性缩量假信号）。

【主线结束判定 end / kpl_fetch.py lineend 命令】ima《怎么判断主线结束》健康度打分卡：
  同样5项×0-2分(总分10)，分数越低越接近终结：≥7健康 / 4-6分歧退潮预警 / ≤3终结。
  ①龙头状态 ②梯队完整度 ③涨停家数趋势 ④分歧日抗跌 ⑤资金流向(主力净额plate_history.List[3])。
  无个股跌停数据 → ①②用最高连板延续/梯队断层近似。
  结束点：从确认日起逐日回溯健康度，连续2日≤3 才确认终结（过滤单日毛刺/系统性缩量假信号，
  如算力11-30涨停71→12-01骤0→12-02回15的系统性缩量，单日不算终结）。

数据源全部复用开盘啦（kpl-data-fetch）：
  - zt_tianti.ZhuShuList  → 每日题材涨停家数 + 涨停股代码串（算①③④⑤、全市场涨停）
  - zt_tianti.StockList   → 个股连板数（算②③梯队/晋级）
  - plate_history.List[1] → 强度（沿用 watch 入选标准）
  - sector_universe       → 代码→名称/父子归类

用法：
  python kpl_fetch.py mainline --date 2026-12-04                 # 正式入口（推荐）
  python mainline.py --date 2026-12-04 --out mainline.csv        # 独立运行
  python mainline.py --date 2026-12-04 --days 3 --lookback 22    # 入选窗口/回溯交易日
  python mainline.py --date 2026-12-04 --codes 801001,801113     # 只评指定板块（跳过筛选）

im a 原文：https://ima.qq.com/note/open/aanmlcviyba46 （打分卡）
         https://ima.qq.com/wiki/buddy-knowledge/aanmlcviybd42 （五指标+集中度趋势）
"""
import argparse
import csv
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import sector_watch as SW  # noqa: E402  复用缓存/call/入选逻辑
from kpl_client import KPLClient, load_config  # noqa: E402
from sector_universe import load_universe  # noqa: E402

fmt = lambda d8: f"{d8[:4]}-{d8[4:6]}-{d8[6:]}"

# 成交额取数：**本地通达信日线为主**（2026-12-14 切换，去交易大师依赖），
# 与 aitrade/index_daily.py 同源 B 组口径（880003 的 turnover = .day 的 amount 字段，逐字同源）。
# 本地缺文件/缺该日时才回退交易大师 API。
_TDX_API = "https://trade-api.jiaoyidashi.net"
# 本地通达信日线目录：可用环境变量覆盖（与 profit.py 的 KPL_TDX_VIPDOC 同风格，2026-12-21 开源改造）
TDX_LDAY = os.environ.get("KPL_TDX_VIPDOC", r"C:\new_tdx\vipdoc")


def _tdx(path, timeout=20):
    import urllib.request
    req = urllib.request.Request(_TDX_API + path, headers={"User-Agent": "Mozilla/5.0"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def _day_path(code):
    """本地日线路径。⚠️ 先判北交所 920xxx（'9' 也在 "69" 里，先判沪市会误判）。"""
    c = str(code).zfill(6)
    if c.startswith(("92", "4", "8")):
        m = "bj"
    elif c.startswith(("60", "68", "69", "90")):
        m = "sh"
    else:
        m = "sz"
    return os.path.join(TDX_LDAY, m, "lday", "%s%s.day" % (m, c))


def _read_day_amount(path):
    """读本地 .day → {YYYYMMDD: (close元, amount元)}；文件不存在返回 {}。"""
    if not os.path.exists(path):
        return {}
    raw = open(path, "rb").read()
    out = {}
    for i in range(len(raw) // 32):
        d, _o, _h, _l, c, amt, _v, _r = struct.unpack("<IIIIIfII", raw[i * 32:(i + 1) * 32])
        out[str(d)] = (c / 100.0, amt)
    return out


def _load_amounts(c, cache, lb_dates, date_s):
    """返回 market_amt={d8: 全市场成交额(元)}。板块成交额 amount_by 已在 collect 内填。
    数据源（2026-12-14 起）：**本地通达信** `sh880003.day` 的 amount 字段
    （= 交易大师 880003.TDX 的 turnover，逐字同源、零联网）；本地缺该日再回退交易大师。
    缓存到 skill/_cache/tdx_market_amt.json，避免每次回溯重复读。"""
    cache_path = os.path.join(HERE, "_cache", "tdx_market_amt.json")
    store = {}
    if os.path.exists(cache_path):
        try:
            store = json.load(open(cache_path, encoding="utf-8"))
        except Exception:
            store = {}
    need = [d for d in lb_dates if fmt(d) not in store]
    if need:
        local = _read_day_amount(os.path.join(TDX_LDAY, "sh", "lday", "sh880003.day"))
        for d in lb_dates:
            hit = local.get(d)
            if hit and hit[1]:
                store[fmt(d)] = hit[1]
        missing = [d for d in lb_dates if fmt(d) not in store]
        if missing:
            try:
                bars = _tdx("/api/instruments/index/880003.TDX/bars?limit=600")["data"]
                for b in bars:
                    d = b["timestamp"][:10].replace("-", "")
                    if d in lb_dates:
                        store[fmt(d)] = b.get("turnover")
            except Exception as e:
                sys.stderr.write(f"[容量门槛] 全市场成交额取数失败（本地缺 {len(missing)} 日，"
                                 f"API 兜底也失败）：{e}\n")
        try:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            json.dump(store, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
    market_amt = {d: store.get(fmt(d)) for d in lb_dates}
    return market_amt


def collect(ctx_cfg, c):
    """抓数据 + 算入选池，返回打分所需上下文。逻辑对齐 watch 阶段A-D。"""
    date_s = ctx_cfg["date"]
    cache = SW.load_cache(date_s, ctx_cfg.get("refresh", False))
    U = load_universe()
    N, lb = ctx_cfg["days"], ctx_cfg["lookback"]

    kl = SW.cached_call(c, cache, "zs_kline", Type="d", st=2000)
    xs = [str(x) for x in (kl.get("x") or [])]
    target = date_s.replace("-", "")
    if target in xs:
        end_i = xs.index(target)
    else:
        prev = [i for i, x in enumerate(xs) if x < target]
        if not prev:
            raise SystemExit(f"K线序列内无 {target} 及之前交易日")
        end_i = prev[-1]
    window_dates = [xs[i] for i in range(max(0, end_i - N + 1), end_i + 1)]
    lb_dates = [xs[i] for i in range(max(0, end_i - lb + 1), end_i + 1)]

    zt_by_day, zt_members, lianban, code_name, name_of, float_mv = {}, {}, {}, {}, {}, {}
    for d8 in lb_dates:
        d = SW.cached_call(c, cache, "zt_tianti", Date=fmt(d8))
        m = {}
        for z in (d.get("ZhuShuList") or []):
            code = str(z[0]).strip() if len(z) > 0 else ""
            nm = str(z[1]).strip() if len(z) > 1 else ""
            if not code or nm == "其他":
                continue
            m[code] = z[2] if len(z) > 2 else 0
            name_of[code] = nm
            codes = [s.strip() for s in str(z[4]).split(",") if s.strip()] if len(z) > 4 else []
            zt_members.setdefault(d8, {})[code] = codes
        zt_by_day[d8] = m
        for grp in (d.get("StockList") or []):
            for s in (grp or []):
                if not isinstance(s, (list, tuple)) or len(s) < 2:
                    continue
                sc = str(s[0]).strip()
                if not sc:
                    continue
                code_name[sc] = str(s[1]).strip()
                lianban.setdefault(d8, {})[sc] = (s[2] if len(s) > 2 else None,
                                                  str(s[11]).strip() if len(s) > 11 and s[11] else "")
                mv = s[9] if len(s) > 9 and isinstance(s[9], (int, float)) else None  # 流通市值(元)
                float_mv.setdefault(d8, {})[sc] = mv
    SW.save_cache(date_s, cache)

    # 候选池 = N天窗内题材并集；强度（沿用 watch 入选标准）+ 主力净额（健康度⑤资金流向）+ 成交额（容量门槛）
    candidates = set()
    for d8 in window_dates:
        candidates.update(zt_by_day.get(d8, {}).keys())
    strength_by, capital_by, amount_by = {}, {}, {}
    for code in sorted(candidates):
        sm, cm, am = {}, {}, {}
        for d8 in lb_dates:
            d = SW.cached_call(c, cache, "plate_history", PlateID=code, Date=fmt(d8))
            lst = d.get("List") or []
            if lst and isinstance(lst[0], (list, tuple)):
                lst = lst[0]
            sm[d8] = lst[1] if len(lst) > 1 else None
            am[d8] = lst[2] if len(lst) > 2 else None      # 成交额(元) — 容量门槛①②
            cm[d8] = lst[3] if len(lst) > 3 else None      # 主力净额(元)
        strength_by[code], capital_by[code], amount_by[code] = sm, cm, am
    SW.save_cache(date_s, cache)

    def qualified(code, d8):
        s = strength_by.get(code, {}).get(d8)
        z = zt_by_day.get(d8, {}).get(code, 0)
        return (SW.num(s) and s > ctx_cfg["strength_min"]) or (SW.num(z) and z >= ctx_cfg["zt_min"])

    selected = []
    for code in sorted(candidates):
        if any(qualified(code, d8) for d8 in window_dates):
            selected.append(code)

    # 全市场涨停家数（ZhuShuList 家数和，与题材涨停同源口径）
    market = {d8: sum((v or 0) for v in zt_by_day.get(d8, {}).values()) for d8 in lb_dates}

    # 容量门槛数据（2026-12-13 新版）：全市场成交额（交易大师 880003.TDX 日K turnover，元）
    # 板块成交额 amount_by 已在上面循环填入（plate_history.List[2]）
    market_amt = _load_amounts(c, cache, lb_dates, date_s)

    return {"U": U, "lb_dates": lb_dates, "window_dates": window_dates, "zt_by_day": zt_by_day,
            "zt_members": zt_members, "lianban": lianban, "code_name": code_name,
            "name_of": name_of, "market": market, "selected": selected, "qualified": qualified,
            "candidates": candidates, "strength_by": strength_by, "capital_by": capital_by,
            "amount_by": amount_by, "market_amt": market_amt, "float_mv": float_mv}


def _stock_turnover(sym, d8, store, cache_path):
    """取单只个股某日成交额(元)。本地通达信 .day 的 amount 为主源（不复权，口径一致），
    本地缺该日再回退交易大师个股 bars；两种结果都进文件缓存。"""
    key = f"{sym}|{fmt(d8)}"
    if key not in store:
        hit = _read_day_amount(_day_path(sym)).get(d8)
        if hit and hit[1]:
            store[key] = hit[1]
        else:
            try:
                bars = _tdx(f"/api/instruments/stock/{sym}/bars?period=1d&adjust=none&limit=8&before={fmt(d8)}T23:59:59")
                for b in bars.get("data", []):
                    store[f"{sym}|{b['timestamp'][:10]}"] = b.get("turnover")
            except Exception as e:
                sys.stderr.write(f"[容量门槛③] {sym}成交额取数失败：{e}\n")
        try:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            json.dump(store, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
    return store.get(key)


def _leader_turnover(code, ctx, d8, cache=None):
    """容量门槛③：板块龙头成交额(元)。ima 原意「最高标/中军」——高标常缩量一字、成交额小，
    中军(流通市值最大票)才是大资金承接的体现。故取当日涨停票里『最高连板标』与『流通市值最大标』
    两者中成交额较大者，代表板块最大容量承接。数据源：交易大师个股bars turnover，带缓存。"""
    members = ctx["zt_members"].get(d8, {}).get(code, [])
    if not members:
        return None, ""
    lb_map, mv_map = ctx["lianban"].get(d8, {}), ctx.get("float_mv", {}).get(d8, {})
    hi_lb = [(lb_map.get(sc, (None, ""))[0], sc) for sc in members
             if isinstance(lb_map.get(sc, (None, ""))[0], (int, float))]
    hi_mv = [(mv_map.get(sc) or 0, sc) for sc in members]
    candidates = set()
    if hi_lb:
        candidates.add(sorted(hi_lb, key=lambda x: (-x[0], x[1]))[0][1])       # 最高连板标
    if hi_mv:
        candidates.add(sorted(hi_mv, key=lambda x: (-x[0], x[1]))[0][1])       # 流通市值最大标(中军)

    cache_path = os.path.join(HERE, "_cache", "tdx_stock_amt.json")
    store = {}
    if os.path.exists(cache_path):
        try:
            store = json.load(open(cache_path, encoding="utf-8"))
        except Exception:
            store = {}
    best, best_amt = None, -1.0
    for sc in candidates:
        sym = ("SH" if sc[0] in "69" else ("BJ" if sc[0] in "48" else "SZ")) + sc
        amt = _stock_turnover(sym, d8, store, cache_path)
        if isinstance(amt, (int, float)) and amt > best_amt:
            best, best_amt = sc, amt
    if best is None:
        return None, ""
    return best_amt, f"{best}{ctx['name_of'].get(best, '')}"


def capacity_gate(code, ctx, end_idx=None, cap_ratio=8.0, cap_amt=300.0, cap_leader=30.0):
    """容量门槛（第一层，一票否决）。硬门槛①②③；软门槛④⑤仅提示不否决。
    返回 (passed:bool, detail:dict)。金额单位：亿。"""
    lb_all = ctx["lb_dates"]
    lb = lb_all if end_idx is None else lb_all[:end_idx + 1]
    amt_by, mkt_amt = ctx.get("amount_by", {}), ctx.get("market_amt", {})

    # ① 板块成交额占全市场比例：最近连续3天 ≥8%
    ratios = []
    for d in lb[-3:]:
        a, m = amt_by.get(code, {}).get(d), mkt_amt.get(d)
        if isinstance(a, (int, float)) and isinstance(m, (int, float)) and m > 0:
            ratios.append(a / m * 100)
    ratio_ok = len(ratios) >= 2 and all(r >= cap_ratio for r in ratios)

    # ② 板块日均成交额（窗口均值，亿）≥300亿
    amts = [amt_by.get(code, {}).get(d) for d in lb]
    amts = [a / 1e8 for a in amts if isinstance(a, (int, float)) and not isinstance(a, bool)]
    avg_amt = sum(amts) / len(amts) if amts else 0.0
    amt_ok = avg_amt >= cap_amt

    # ③ 龙头单日成交额（复盘日，亿）≥30亿
    # ⚠️ 降级为软门槛（2026-12-13）：天梯只有"当日涨停票"，看不到未涨停的趋势中军；
    #    涨停票常是小票、成交额天然<30亿（12-11 芯片涨停票成交额仅8亿），硬套会系统性否决所有板块。
    #    故③仅提示不否决，硬门槛实际为①②（数据完整）。
    today = lb[-1]
    lead_amt, lead_name = _leader_turnover(code, ctx, today)
    lead_yi = lead_amt / 1e8 if isinstance(lead_amt, (int, float)) else None
    lead_ok = lead_yi is not None and lead_yi >= cap_leader

    # ④ 容量票数量（软）：当日涨停票中流通市值>100亿的只数（天梯StockList[9]=流通市值，近似）
    cap_cnt = 0
    for sc in ctx["zt_members"].get(today, {}).get(code, []):
        mv = ctx.get("float_mv", {}).get(today, {}).get(sc)
        if isinstance(mv, (int, float)) and mv / 1e8 > 100:
            cap_cnt += 1
    # ⑤ 产业链纵深（软）：纯定性，无法自动判定 → 交人工

    detail = {
        "①成交额占比%": round(sum(ratios) / len(ratios), 2) if ratios else None,
        "①占比序列": [round(r, 1) for r in ratios],
        "①达标": ratio_ok,
        "②日均成交额亿": round(avg_amt, 1), "②达标": amt_ok,
        "③龙头成交额亿": round(lead_yi, 1) if lead_yi is not None else None,
        "③龙头": lead_name, "③达标": lead_ok,
        "④容量票≥百亿只数": cap_cnt,
        "备注": "③仅涨停票可见、看不到未涨停中军故降为软门槛；④仅当日涨停票流通市值近似；⑤产业链纵深纯定性无数据。③④⑤仅提示不否决",
    }
    passed = ratio_ok and amt_ok   # 硬门槛只取数据完整的①②；③降软
    return passed, detail


def score_one(code, ctx, end_idx=None):
    """对单板块套 ima 打分卡，返回各项得分+依据。
    end_idx: 截止日在 lb_dates 的下标（含），用于逐日回溯算「主线确认日」；None=全窗口。
    """
    lb_all = ctx["lb_dates"]
    lb = lb_all if end_idx is None else lb_all[:end_idx + 1]
    zt, mem, lbm, mkt = ctx["zt_by_day"], ctx["zt_members"], ctx["lianban"], ctx["market"]
    vals = [int(zt.get(d, {}).get(code, 0) or 0) for d in lb]
    n = len(vals)
    avg = sum(vals) / n if n else 0.0
    mvals = [int(mkt.get(d, 0) or 0) for d in lb]
    mavg = sum(mvals) / n if n else 0.0

    # ① 持续天数：涨停家数 ≥ 日均×1.5 的天数
    thr = avg * 1.5
    sustain = sum(1 for v in vals if thr > 0 and v >= thr)
    s1 = 2 if sustain >= 3 else (1 if sustain == 2 else 0)

    # ② 最高连板高度 + 梯队完整（1/2/3板同时存在）
    max_lb, levels = 0, set()
    for d in lb:
        for sc in mem.get(d, {}).get(code, []):
            lv = lbm.get(d, {}).get(sc, (None, ""))[0]
            if isinstance(lv, (int, float)):
                lv = int(lv)
                max_lb = max(max_lb, lv)
                levels.add(lv)
    tier_ok = max_lb >= 5 and {1, 2, 3} <= levels
    # 新版：孤龙（有高度但梯队断层，仅1只高标无跟风）降为1分
    solo = max_lb >= 4 and len(levels) <= 2
    if tier_ok:
        s2 = 2
    elif max_lb >= 4:
        s2 = 1
    else:
        s2 = 0
    tier_s = "梯队完整" if tier_ok else (f"孤龙(梯队{','.join(map(str, sorted(levels, reverse=True)))})" if solo
                                        else f"梯队{','.join(map(str, sorted(levels, reverse=True))) or '无'}")

    # ③ 首板→二板晋级率（前一日首板票，次日仍涨停且连板=2，按代码匹配）
    num = den = 0
    for i in range(1, len(lb)):
        d0, d1 = lb[i - 1], lb[i]
        a = [sc for sc in mem.get(d0, {}).get(code, [])
             if lbm.get(d0, {}).get(sc, (None, ""))[0] == 1]
        b = {sc for sc in mem.get(d1, {}).get(code, [])
             if lbm.get(d1, {}).get(sc, (None, ""))[0] == 2}
        den += len(a)
        num += sum(1 for sc in a if sc in b)
    rate = num / den if den else 0.0
    s3 = 2 if rate >= 0.30 else (1 if rate >= 0.20 else 0)

    # ④ 涨停密度替代 = 集中度（题材涨停/全市场涨停 窗口均值）
    conc = [(zt.get(d, {}).get(code, 0) or 0) / mkt[d] for d in lb if mkt.get(d, 0) > 0]
    conc_avg = sum(conc) / len(conc) if conc else 0.0
    s4 = 2 if conc_avg >= 0.10 else (1 if conc_avg >= 0.05 else 0)

    # ⑤ 分歧日抗跌性：分歧日=全市场涨停<均值×0.7；抗跌比=题材相对/全市场相对
    div_days = [d for d in lb if mkt.get(d, 0) > 0 and mkt[d] < mavg * 0.7]
    if not div_days:
        s5, anti = 1, None
        div_note = "窗口内无明显分歧日(中性1分)"
    else:
        ratios = []
        for d in div_days:
            mr = mkt[d] / mavg if mavg else 1.0
            tr = (zt.get(d, {}).get(code, 0) or 0) / avg if avg else 0.0
            ratios.append(tr / mr if mr else 0.0)
        anti = sum(ratios) / len(ratios)
        s5 = 2 if anti >= 1.2 else (1 if anti >= 0.8 else 0)
        div_note = f"{len(div_days)}个分歧日/抗跌比{anti:.2f}"

    # ⑥ 集中度趋势（新版新增）：题材涨停/全市场涨停 的逐日集中度形态
    #    连续3天占比上升=2 / 高位横盘但涨停家数减少=1 / 单日冲高回落=0
    conc_series = [(zt.get(d, {}).get(code, 0) or 0) / mkt[d] for d in lb if mkt.get(d, 0) > 0]
    if len(conc_series) >= 3:
        tail = conc_series[-3:]
        rising3 = tail[0] < tail[1] < tail[2]
        spike_fall = tail[1] > tail[0] * 1.3 and tail[2] < tail[1] * 0.8
        zt_tail = [int(zt.get(d, {}).get(code, 0) or 0) for d in lb[-3:]]
        zt_declining = len(zt_tail) == 3 and zt_tail[0] >= zt_tail[1] >= zt_tail[2]
        if rising3:
            s6, d6 = 2, "连续3天集中度上升"
        elif zt_declining and tail[2] >= tail[0] * 0.9:
            s6, d6 = 1, "高位横盘但涨停家数减少"
        elif spike_fall:
            s6, d6 = 0, "单日冲高回落"
        else:
            s6, d6 = 1, "集中度震荡(中性1分)"
    else:
        s6, d6 = 1, "集中度样本不足(中性1分)"

    total = s1 + s2 + s3 + s4 + s5 + s6
    verdict = "★市场主线" if total >= 9 else ("强支线/主线候选" if total >= 6 else "轮动支线/噪音")

    # 峰值位置：最后两天见顶 → 警惕尾声
    peak_i = vals.index(max(vals)) if vals else -1
    peak_tail = peak_i >= n - 2 and max(vals) > 0
    # 本轮启动日（沿用 watch 裁剪口径）
    start = next((d for d in lb if ctx["qualified"](code, d)), lb[0] if lb else "")

    out = {
        "题材代码": code, "题材名称": ctx["U"].name(code) or ctx["name_of"].get(code, "?"),
        "所属一级板块": ctx["U"].name(ctx["U"].top(code)) if ctx["U"].top(code) else "",
        "本轮启动日": fmt(start), "窗口日均涨停": round(avg, 2),
        "①持续天数": sustain, "①分": s1, "①依据": f"{sustain}天≥日均1.5倍",
        "②最高连板": max_lb, "②分": s2, "②依据": tier_s,
        "③晋级率": round(rate * 100, 1), "③分": s3, "③依据": f"{num}/{den}",
        "④集中度%": round(conc_avg * 100, 2), "④分": s4, "④依据": "涨停/全市场(替代涨停密度)",
        "⑤抗跌比": round(anti, 2) if anti is not None else None, "⑤分": s5, "⑤依据": div_note,
        "⑥集中度趋势": s6, "⑥依据": d6,
        "总分": total, "判定": verdict,
        "峰值靠尾盘": "是(警惕尾声)" if peak_tail else "否",
    }
    return out


def confirm_date(code, ctx, threshold=9):
    """主线确认日：累积窗口逐日回溯，首次总分≥threshold(默认9) 那天。返回 (日期yyyymmdd, 当日总分) 或 (None,None)。"""
    lb = ctx["lb_dates"]
    for i in range(len(lb)):
        r = score_one(code, ctx, end_idx=i)
        if r["总分"] >= threshold:
            return lb[i], r["总分"]
    return None, None


def _tiers_on(code, ctx, d8):
    """某日某题材的连板梯队：返回 (最高连板, 连板层级集合)。无个股跌停数据，用梯队延续/断层近似龙头状态。"""
    lv = []
    for sc in ctx["zt_members"].get(d8, {}).get(code, []):
        v = ctx["lianban"].get(d8, {}).get(sc, (None, ""))[0]
        if isinstance(v, (int, float)):
            lv.append(int(v))
    return (max(lv) if lv else 0), set(lv)


def health_one(code, ctx, end_idx=None):
    """主线健康度打分卡（ima《怎么判断主线结束》5项×0-2，总分10）。
    分数越低越接近终结：≥7健康 / 4-6分歧退潮预警 / ≤3终结。
    end_idx: 截止日下标（含），用于结束点逐日回溯；None=用全窗口末日。
    """
    lb_all = ctx["lb_dates"]
    end = len(lb_all) - 1 if end_idx is None else end_idx
    lb = lb_all[:end + 1]
    zt, mem, mkt, cap = ctx["zt_by_day"], ctx["zt_members"], ctx["market"], ctx["capital_by"]

    vals = [int(zt.get(d, {}).get(code, 0) or 0) for d in lb]
    peak = max(vals) if vals else 0
    latest = vals[-1] if vals else 0
    last3 = vals[-3:] if len(vals) >= 3 else vals

    # ① 龙头状态：无个股跌停数据，用「最高连板延续性」近似
    #    延续/加速=2 / 断一板仍有活口=1 / 断层或≤2板=0
    mx_now, lv_now = _tiers_on(code, ctx, lb[-1])
    mx_prev, _ = _tiers_on(code, ctx, lb[-2]) if len(lb) >= 2 else (0, set())
    if mx_now >= 4 and mx_now >= mx_prev:
        s1, d1 = 2, f"最高{mx_now}板延续(前日{mx_prev})"
    elif mx_now >= 3 and mx_now == mx_prev - 1:
        s1, d1 = 1, f"龙头断一板{mx_prev}→{mx_now},仍有活口"
    else:
        s1, d1 = 0, f"梯队断层/最高仅{mx_now}板(前日{mx_prev})"

    # ② 梯队完整度：≥5板且1/2/3齐全=2 / 有2板以上活口=1 / 只剩首板=0
    if mx_now >= 5 and {1, 2, 3} <= lv_now:
        s2, d2 = 2, f"梯队完整(最高{mx_now})"
    elif mx_now >= 2:
        s2, d2 = 1, f"有断层但活口至{mx_now}板"
    else:
        s2, d2 = 0, f"只剩首板/无梯队"

    # ③ 涨停家数趋势：维持或上升=2 / 萎缩至70%以下=1 / 连续3天降且<高峰1/3=0
    ratio = latest / peak if peak else 0.0
    declining = len(last3) == 3 and last3[0] > last3[1] > last3[2]
    if declining and ratio < 1 / 3:
        s3, d3 = 0, f"连续3天降{last3},仅为高峰{peak}的{ratio*100:.0f}%"
    elif ratio < 0.7:
        s3, d3 = 1, f"萎缩至高峰{peak}的{ratio*100:.0f}%"
    else:
        s3, d3 = 2, f"维持/上升(最新{latest}/高峰{peak})"

    # ④ 分歧日抗跌：复用抗跌比（分歧日=全市场涨停<窗口均值×0.7）
    mvals = [int(mkt.get(d, 0) or 0) for d in lb]
    mavg = sum(mvals) / len(mvals) if mvals else 0.0
    avg = sum(vals) / len(vals) if vals else 0.0
    div_days = [d for d in lb if mkt.get(d, 0) > 0 and mkt[d] < mavg * 0.7]
    if not div_days:
        s4, d4, anti = 1, "窗口内无明显分歧日(中性1分)", None
    else:
        ratios = []
        for d in div_days:
            mr = mkt[d] / mavg if mavg else 1.0
            tr = (zt.get(d, {}).get(code, 0) or 0) / avg if avg else 0.0
            ratios.append(tr / mr if mr else 0.0)
        anti = sum(ratios) / len(ratios)
        s4 = 2 if anti >= 1.2 else (1 if anti >= 0.8 else 0)
        d4 = f"{len(div_days)}分歧日/抗跌比{anti:.2f}"

    # ⑤ 资金流向：最近3日主力净额（元）；净流入=2 / 混合=1 / 连续3日净流出=0
    caps = [cap.get(code, {}).get(d) for d in lb[-3:]]
    caps = [float(x) for x in caps if isinstance(x, (int, float)) and not isinstance(x, bool)]
    if not caps:
        s5, d5 = 1, "主力净额数据缺失(中性1分)"
    elif all(x < 0 for x in caps) and len(caps) == 3:
        s5, d5 = 0, f"连续3日净流出({','.join(f'{x/1e8:.1f}' for x in caps)}亿)"
    elif sum(caps) > 0:
        s5, d5 = 2, f"主力净流入(3日和{sum(caps)/1e8:.1f}亿)"
    else:
        s5, d5 = 1, f"小幅净流出(3日和{sum(caps)/1e8:.1f}亿)"

    total = s1 + s2 + s3 + s4 + s5
    verdict = "健康·继续跟踪" if total >= 7 else ("分歧/退潮预警·减仓" if total >= 4 else "终结·撤离")
    return {
        "截止日": lb[-1], "总分": total, "判定": verdict,
        "①龙头态": s1, "①依据": d1, "②梯队": s2, "②依据": d2,
        "③家数趋势": s3, "③依据": d3, "④抗跌": s4, "④依据": d4,
        "⑤资金": s5, "⑤依据": d5,
        "最新涨停": latest, "高峰涨停": peak, "最高连板": mx_now,
    }


def end_point(code, ctx, start_idx):
    """从确认日起逐日回溯健康度，连续2日总分≤3 才确认主线结束（过滤单日毛刺/系统性缩量假信号，
    ima：单日下跌不是终结、分歧后无回流才是）。返回 (确认结束日yyyymmdd, 当日总分) 或 (None,None)。
    若最后一天才首次≤3（无法验证次日），按 ima「预警」处理、不算确认结束。"""
    lb = ctx["lb_dates"]
    streak = 0
    for i in range(start_idx, len(lb)):
        h = health_one(code, ctx, end_idx=i)
        if h["总分"] <= 3:
            streak += 1
            if streak >= 2:
                return lb[i], h["总分"]
        else:
            streak = 0
    return None, None


def state_now(code, ctx, cap_passed=True):
    """主线状态机（2026-12-18 用户定，不锁定版）：确认 → 持续 → 结束 → 可再进。

    用户口径：判断标准全按现有——打分(累积窗口 score_one)首次≥9 且容量过 = 确认；
    健康度(health_one)连续2日≤3 = 结束。差异只在两点：
      ① 一旦确认，期间无论当日打分怎么波动（哪怕掉到8）都持续认定为主线，直到结束信号出现；
      ② 结束不锁定——结束后若打分重新≥9，开启新一轮、重记起点（如芯片12-04结束、12-08再进）。

    逐日从窗口起点推进到复盘日，返回当前状态。起点(confirm_date)即"当前这一轮"的确认日。
    """
    lb = ctx["lb_dates"]
    empty = {"active": False, "confirm_date": None, "end_date": None,
             "total": None, "health": None, "streak": 0, "rounds": []}
    if not lb:
        return empty
    state, cur_confirm, cur_end, streak = "OUT", None, None, 0
    rounds = []
    for i in range(len(lb)):
        total_i = score_one(code, ctx, end_idx=i)["总分"]
        health_i = health_one(code, ctx, end_idx=i)["总分"]
        if state == "OUT":
            if total_i >= 9 and cap_passed:
                state, cur_confirm, cur_end, streak = "IN", lb[i], None, 0
                rounds.append({"确认": lb[i]})
        else:
            if health_i <= 3:
                streak += 1
                if streak >= 2:
                    state, cur_end, streak = "OUT", lb[i], 0
                    rounds[-1]["结束"] = lb[i]
            else:
                streak = 0
    return {
        "active": state == "IN",
        "confirm_date": cur_confirm, "end_date": cur_end,
        "total": score_one(code, ctx)["总分"],
        "health": health_one(code, ctx)["总分"],
        "streak": streak, "rounds": rounds,
    }


def run_end(cfg, client=None, encoding="utf-8-sig"):
    """主线健康度 + 结束点判定：对确认的主线逐日回溯，找终结日。"""
    c = client or KPLClient(load_config(None))
    ctx = collect(cfg, c)
    # 先按新主线口径找出市场主线（打分≥9 + 容量硬门槛通过）及其确认日
    rows = [score_one(code, ctx) for code in (cfg.get("codes") or ctx["selected"])]
    mains = []
    for r in rows:
        if r["总分"] >= 9:
            passed, _ = capacity_gate(r["题材代码"], ctx,
                                      cap_ratio=cfg.get("cap_ratio", 8.0), cap_amt=cfg.get("cap_amt", 300.0),
                                      cap_leader=cfg.get("cap_leader", 30.0))
            if passed:
                mains.append(r)
    if not mains:
        print("无市场主线（打分≥9且容量硬门槛通过），无需判定结束点。")
        return []

    lb = ctx["lb_dates"]
    results = []
    for r in sorted(mains, key=lambda x: -x["总分"]):
        code = r["题材代码"]
        cd8, _ = confirm_date(code, ctx)
        start_idx = lb.index(cd8) if cd8 in lb else 0
        # 复盘日当天健康度
        h_now = health_one(code, ctx)
        # 结束点
        ed8, escore = end_point(code, ctx, start_idx)
        results.append({
            "题材代码": code, "题材名称": r["题材名称"], "所属一级板块": r["所属一级板块"],
            "主线确认日": fmt(cd8) if cd8 else "", "复盘日健康分": h_now["总分"],
            "复盘日判定": h_now["判定"], "结束点": fmt(ed8) if ed8 else "",
            "结束日总分": escore,
            "①龙头态": h_now["①龙头态"], "①依据": h_now["①依据"],
            "②梯队": h_now["②梯队"], "②依据": h_now["②依据"],
            "③家数趋势": h_now["③家数趋势"], "③依据": h_now["③依据"],
            "④抗跌": h_now["④抗跌"], "④依据": h_now["④依据"],
            "⑤资金": h_now["⑤资金"], "⑤依据": h_now["⑤依据"],
            "最新涨停": h_now["最新涨停"], "高峰涨停": h_now["高峰涨停"], "最高连板": h_now["最高连板"],
        })

    fmt2 = fmt
    print(f"主线健康度 & 结束点（ima《怎么判断主线结束》5项打分卡） | 复盘日 {cfg['date']} | 主线 {len(results)} 条")
    print(f"{'板块':<18}{'确认日':<12}{'结束点':<12}{'健康分':>6}  判定")
    for x in results:
        label = f"{x['题材代码']} {x['题材名称']}"[:18]
        print(f"{label:<18}{x['主线确认日']:<12}{x['结束点'] or '--':<12}{x['复盘日健康分']:>6}  {x['复盘日判定']}")
    print(f"\n===== 复盘日健康度明细（5项×0-2，总分10）=====")
    for x in results:
        print(f"\n  【{x['题材代码']} {x['题材名称']}】健康{x['复盘日健康分']} → {x['复盘日判定']}"
              f" | 确认{x['主线确认日']} 结束{x['结束点'] or '未出现'}")
        print(f"    ①龙头 {x['①龙头态']}分 {x['①依据']} | ②梯队 {x['②梯队']}分 {x['②依据']}")
        print(f"    ③家数 {x['③家数趋势']}分 {x['③依据']} | ④抗跌 {x['④抗跌']}分 {x['④依据']}")
        print(f"    ⑤资金 {x['⑤资金']}分 {x['⑤依据']}")
    print(f"\n===== 结论 =====")
    for x in results:
        if x["结束点"]:
            print(f"  ⛔ {x['题材名称']}：结束点 {x['结束点']}（健康度降至{x['结束日总分']}≤3，终结）")
        else:
            print(f"  ✅ {x['题材名称']}：确认以来健康度未降至≤3，未见终结信号（复盘日{x['复盘日健康分']}分-{x['复盘日判定']}）")
    print("  口径说明：①②无个股跌停数据，用最高连板延续/梯队断层近似；③家数趋势/④抗跌/⑤资金(主力净额List[3])用现有数据。")

    if cfg.get("end_out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["end_out"])) or ".", exist_ok=True)
        cols = ["题材代码", "题材名称", "所属一级板块", "主线确认日", "结束点", "结束日总分",
                "复盘日健康分", "复盘日判定", "①龙头态", "①依据", "②梯队", "②依据",
                "③家数趋势", "③依据", "④抗跌", "④依据", "⑤资金", "⑤依据",
                "最新涨停", "高峰涨停", "最高连板"]
        with open(cfg["end_out"], "w", encoding=encoding, newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(results)
        print(f"\n[OK] 主线健康度 CSV -> {cfg['end_out']} ({len(results)} 行)")
    return results


def run(cfg, client=None, encoding="utf-8-sig"):
    c = client or KPLClient(load_config(None))
    ctx = collect(cfg, c)
    codes = cfg.get("codes") or ctx["selected"]
    if not codes:
        raise SystemExit("无入选板块（或 --codes 为空）")
    rows = [score_one(code, ctx) for code in codes]

    # 第一层容量门槛：对分数达候选线(≥6)的板块判定（分数太低的不必浪费取数）
    cap_thresholds = dict(cap_ratio=cfg.get("cap_ratio", 8.0), cap_amt=cfg.get("cap_amt", 300.0),
                          cap_leader=cfg.get("cap_leader", 30.0))
    no_cap = cfg.get("no_cap", False)
    for r in rows:
        if no_cap:
            r["容量门槛"] = "跳过"
            r["容量明细"] = None
        elif r["总分"] >= 6:
            passed, detail = capacity_gate(r["题材代码"], ctx, **cap_thresholds)
            r["容量门槛"] = "通过" if passed else "未过"
            r["容量明细"] = detail
        else:
            r["容量门槛"] = "未评"
            r["容量明细"] = None
        # 最终判定：容量门槛是市场主线的前置条件；没过硬门槛→最高只能算"强支线(容量不足)"
        if r["总分"] >= 9:
            r["判定"] = "★市场主线" if r["容量门槛"] in ("通过", "跳过") else "题材级主线(容量不足,非市场主线)"
        elif r["总分"] >= 6:
            r["判定"] = "强支线/主线候选"
        else:
            r["判定"] = "轮动支线/噪音"

    rows.sort(key=lambda r: (-r["总分"], -r["①持续天数"], -r["④集中度%"]))
    # 只对「市场主线」(分数≥9且容量通过)算确认日
    for r in rows:
        if r["判定"] == "★市场主线":
            cd, ct = confirm_date(r["题材代码"], ctx, threshold=9)
            r["主线确认日"] = fmt(cd) if cd else ""
            r["确认日总分"] = ct
        else:
            r["主线确认日"] = ""
            r["确认日总分"] = None

    print(f"主线判定（ima 两层漏斗：容量门槛 + 6项12分，≥9主线） | 复盘日 {cfg['date']} | "
          f"窗口 {fmt(ctx['lb_dates'][0])}~{fmt(ctx['lb_dates'][-1])} ({len(ctx['lb_dates'])}交易日) | 评估 {len(rows)} 个入选板块")
    print(f"{'板块':<18}{'启动日':<12}{'确认日':<12}{'总分':>4}{'容量':>6}{'占全%':>7}{'额亿':>7}{'龙亿':>6}  判定")
    for r in rows:
        label = f"{r['题材代码']} {r['题材名称']}"[:18]
        d = r["容量明细"] or {}
        ratio = f"{d['①成交额占比%']}" if d.get("①成交额占比%") is not None else "--"
        amt = f"{d['②日均成交额亿']:.0f}" if d.get("②日均成交额亿") is not None else "--"
        lead = f"{d['③龙头成交额亿']:.0f}" if d.get("③龙头成交额亿") is not None else "--"
        print(f"{label:<18}{r['本轮启动日']:<12}{r['主线确认日'] or '--':<12}{r['总分']:>4}{r['容量门槛']:>6}"
              f"{ratio:>7}{amt:>7}{lead:>6}  {r['判定']}")

    print(f"\n===== 容量门槛明细（硬门槛①②[^]③任一项不过即否决；④⑤仅提示）=====")
    for r in rows:
        if r["容量明细"] is None:
            continue
        d = r["容量明细"]
        print(f"  【{r['题材名称']}】{r['容量门槛']} | ①占比{d['①占比序列']}%({cap_thresholds['cap_ratio']}%) "
              f"{'✓' if d['①达标'] else '✗'} | ②日均{d['②日均成交额亿']}亿({cap_thresholds['cap_amt']}亿) "
              f"{'✓' if d['②达标'] else '✗'} | ③龙头 {d['③龙头']} {d['③龙头成交额亿']}亿({cap_thresholds['cap_leader']}亿) "
              f"{'✓' if d['③达标'] else '✗'} | ④容量票{d['④容量票≥百亿只数']}只")
    print("  [^] 口径：①板块成交额plate_history.List[2]/全市场(交易大师880003)；③龙头=最高连板个股(交易大师个股bars)；"
          "④仅当日涨停票流通市值近似；⑤产业链纵深无数据、人工判断。")

    print(f"\n===== 打分明细（6项各0-2，总分12）=====")
    for r in rows:
        print(f"\n  【{r['题材代码']} {r['题材名称']}】总分 {r['总分']} → {r['判定']}  {r['峰值靠尾盘']}")
        print(f"    ①持续 {r['①持续天数']}天[{r['①分']}分] {r['①依据']} | ②连板 {r['②最高连板']}板[{r['②分']}分] {r['②依据']}")
        print(f"    ③晋级 {r['③晋级率']}%[{r['③分']}分] {r['③依据']} | ④集中 {r['④集中度%']}%[{r['④分']}分]")
        print(f"    ⑤抗跌 [{r['⑤分']}分] {r['⑤依据']} | ⑥集中趋势 [{r['⑥集中度趋势']}分] {r['⑥依据']}")

    mains = [r for r in rows if r["判定"] == "★市场主线"]
    print(f"\n===== 结论：市场主线 {len(mains)} 个 =====")
    if mains:
        for r in mains:
            print(f"  ★ {r['题材代码']} {r['题材名称']}（{r['总分']}分）启动 {r['本轮启动日']}"
                  f" / 主线确认日 {r['主线确认日']}（{r['确认日总分']}分首次达标），{r['峰值靠尾盘']}")
    else:
        print("  无板块同时满足「打分≥9 + 容量硬门槛」→ 无市场主线；高分但容量不足的归题材级主线(脉冲)，按 ima 不可当市场主线做。")

    if cfg.get("out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["out"])) or ".", exist_ok=True)
        cols = ["题材代码", "题材名称", "所属一级板块", "本轮启动日", "主线确认日", "确认日总分", "窗口日均涨停",
                "①持续天数", "①分", "①依据", "②最高连板", "②分", "②依据", "③晋级率", "③分", "③依据",
                "④集中度%", "④分", "④依据", "⑤抗跌比", "⑤分", "⑤依据", "⑥集中度趋势", "⑥依据",
                "容量门槛", "①成交额占比%", "②日均成交额亿", "③龙头成交额亿", "④容量票≥百亿只数",
                "总分", "判定", "峰值靠尾盘"]
        with open(cfg["out"], "w", encoding=encoding, newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                rr = dict(r)
                d = r.get("容量明细") or {}
                for k in ("①成交额占比%", "②日均成交额亿", "③龙头成交额亿", "④容量票≥百亿只数"):
                    rr[k] = d.get(k)
                w.writerow(rr)
        print(f"\n[OK] 主线打分 CSV -> {cfg['out']} ({len(rows)} 行)")
    return rows


def main():
    ap = argparse.ArgumentParser(description="主线判定（ima 两层漏斗：容量门槛 + 6项12分，≥9主线）")
    ap.add_argument("--date", default="2026-12-04")
    ap.add_argument("--days", type=int, default=3, help="入选窗口 N 天（默认3）")
    ap.add_argument("--lookback", type=int, default=22, help="回溯交易日数（默认22）")
    ap.add_argument("--strength-min", type=float, default=5000)
    ap.add_argument("--zt-min", type=int, default=5)
    ap.add_argument("--codes", help="只评指定板块(逗号分隔)，跳过筛选")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--out", default="")
    ap.add_argument("--cap-ratio", type=float, default=8.0, help="容量①成交额占全市场比例门槛%%（默认8）")
    ap.add_argument("--cap-amt", type=float, default=300.0, help="容量②板块日均成交额门槛亿（默认300）")
    ap.add_argument("--cap-leader", type=float, default=30.0, help="容量③龙头单日成交额门槛亿（默认30）")
    ap.add_argument("--no-cap", action="store_true", help="跳过容量门槛只看分数（调试用）")
    ap.add_argument("--end", action="store_true", help="判定主线健康度与结束点（ima《怎么判断主线结束》）")
    ap.add_argument("--end-out", default="", help="健康度/结束点 CSV 路径")
    args = ap.parse_args()
    cfg = {"date": args.date, "days": args.days, "lookback": args.lookback,
           "strength_min": args.strength_min, "zt_min": args.zt_min,
           "codes": [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None,
           "refresh": args.refresh, "out": args.out, "end_out": args.end_out,
           "cap_ratio": args.cap_ratio, "cap_amt": args.cap_amt, "cap_leader": args.cap_leader,
           "no_cap": args.no_cap}
    if args.end:
        run_end(cfg)
    else:
        run(cfg)


if __name__ == "__main__":
    main()
