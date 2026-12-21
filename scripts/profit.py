#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
赚钱效应分析（ima《什么是赚钱效应》三层体系 · 2026-12-07 用户指定）

依据 ima 知识库《什么是赚钱效应》，从三个层次量化「按常见交易方式买入，平均能不能赚到钱」：

  第一层 全市场（大环境）：涨跌家数比(SZJS/XDJS)、涨停/跌停比(去ST)、涨跌分布（开盘啦 7 档优先，
            留档窗口外回落 21 档）、平均股价(880003)是否在5日线上方(MA5)。
            （全A等权vs沪深300经查复盘未使用，2026-12-09 从输出移除）
  第二层 短线接力（打板/接力能不能做）：昨日涨停今表现、连板晋级率、封板率/炸板率、
            R值(跌幅>5%家数÷涨停家数)、大面率代理(实际跌停SJDT÷涨停家数)。
  第三层 板块结构（做哪个方向）：复用 watch 入选板块的涨停家数趋势/晋级率/抗跌
            —— 板块层由 mainline/watch/lineend 负责，本命令只做全市场+短线接力两层并给综合分。

综合打分卡（每项0-2分，总分10）：
  ① 昨日涨停股今日平均涨幅   >+3%=2 / 0~+3%=1 / <0%=0
  ② 连板晋级率               ≥40%=2 / 25-40%=1 / <25%=0
  ③ 封板率(=1-炸板率)        ≥80%=2 / 70-80%=1 / <70%=0
  ④ R值                      <0.8=2 / 0.8-2=1 / >2=0
  ⑤ 涨跌家数比               >1.5=2 / 0.7-1.5=1 / <0.7=0
  总分 ≥7 赚钱效应好(积极参与,可提仓) / 4-6 结构性(精选方向,中等仓) / ≤3 亏钱主导(空仓或极轻仓)

数据源全部复用开盘啦（kpl-data-fetch）：
  - zt_expression.info  [4]连板晋级率 / [7]炸板率 / [8]昨日涨停今表现（%）
  - zhangfu_detail.info ZT涨停/DT跌停/SJZT实际涨停/SJDT实际跌停/SZJS上涨/XDJS下跌/数字键-10..10各档家数
  - market_sentiment    strong情绪强度/ztjs涨停/lbgd连板高度（辅助展示）
  - zs_kline            SH880003 收盘序列算 MA5（第一层均线环境）

【关键口径说明（不可自行改动）】
  - 封板率：ima 定义=收盘涨停÷盘中触及涨停；开盘啦只给炸板率，故封板率=1-炸板率[7]（等价）。
  - R值：用 zhangfu_detail 涨跌幅分布 -10..-6 档求和 = 跌幅>5%家数，÷ ZT 涨停家数。
  - 大面率：ima 要"昨日涨停股今日跌>10%家数"，开盘啦无个股级跨日涨跌，改用 SJDT(实际跌停)÷前日涨停 近似，
    单独标注为「代理」不进打分卡。
  - 【涨跌分布 2026-12-14 用户改口径：用开盘啦 7 档，不再对照交易大师 11 档】
    页面口径 = 上涨三档（涨1-3 / 涨4-7 / 涨8-10）+ 平盘 + 下跌三档（镜像）共 7 档，
    即 AppNews 收盘播报(ZDTJ_info) 的 21 档按 3+4+3 折叠；档位粒度已实证为等宽 1%
    （1 档=0~1%…10 档=9~10%，不含涨跌停）。涨停/跌停单列，含在涨跌家数内。
    数据源：每日同步留档 `data/mood_archive/dist_YYYYMMDD.csv` → 缺则联网翻 AppNews →
    再缺（留档窗口 ~42 交易日以外）回落 zhangfu_detail 的 21 档(-10..10)自算，dist_src 标明。
  - 涨跌家数比/晋级率等阈值严格按 ima 打分卡，不自行拍板。

用法：
  python kpl_fetch.py profit --date 2026-12-04                    # 正式入口（推荐）
  python profit.py --date 2026-12-04 --days 5 --out profit.csv    # 独立运行，近5天逐日打分
  python profit.py --date 2026-12-04 --refresh                    # 忽略缓存重抓

ima 原文：https://ima.qq.com/wiki/buddy-knowledge/aanmlfn6abrcy
         https://ima.qq.com/note/open/aanmlfn6abaii
"""
import argparse
import csv
import glob
import json
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import sector_watch as SW  # noqa: E402  复用缓存/call
from kpl_client import KPLClient, load_config  # noqa: E402

fmt = lambda d8: f"{d8[:4]}-{d8[4:6]}-{d8[6:]}"


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _ma(seq, i, n):
    if i + 1 < n:
        return None
    s = [v for v in seq[i - n + 1:i + 1] if v is not None]
    return sum(s) / len(s) if len(s) == n else None


def _grade(v, high, low, higher_better=True):
    """v 落在阈值区间打分：higher_better=True 时 v>=high=2, v>=low=1, else 0。"""
    if v is None:
        return 0
    if higher_better:
        return 2 if v >= high else (1 if v >= low else 0)
    return 2 if v < high else (1 if v < low else 0)


def score_day(info_ze, info_zf, ma5=None, close=None, data_ok=True):
    """对单日套 ima 综合打分卡，返回5项得分+依据+总分+分档。

    data_ok=False（zt_expression/zhangfu_detail 当日尚未入库）时，全部指标置 None，
    绝不能用 0 填充——否则会算出「封板率100%/R值0」的假高分（2026-12-07 实测踩过）。
    """
    if not data_ok:
        ma5_env = ("5日线上方" if close > ma5 else "跌破5日线") if (ma5 is not None and close is not None) else None
        blank = {k: None for k in (
            "yzt", "jinji", "zhaban", "fengban", "zt", "dt", "szjs", "xdjs",
            "ratio", "dn5", "rval", "ztdt", "sjdt", "s1", "s2", "s3", "s4", "s5", "total")}
        blank.update({
            "ma5": round(ma5, 3) if ma5 is not None else None,
            "close": round(close, 3) if close is not None else None,
            "ma5_env": ma5_env, "verdict": "数据未入库·待补", "data_ok": False,
            "dist": None, "dist_src": None,
        })
        return blank
    ze = info_ze or []
    zf = info_zf or {}
    # 短线接力核心指标
    yzt = _num(ze[8]) if len(ze) > 8 else 0.0          # 昨日涨停今表现 %
    jinji = _num(ze[4]) if len(ze) > 4 else 0.0        # 连板晋级率 %
    zhaban = _num(ze[7]) if len(ze) > 7 else 0.0       # 炸板率 %
    fengban = 100.0 - zhaban                          # 封板率 %
    # 涨跌停家数一律取**去 ST** 口径（2026-12-08 用户确认：整个体系都应剔除 ST，
    # 开盘啦 App 本身也是去 ST 显示；zhangfu_detail 的 ZT/DT 含 ST，SJZT/SJDT 才是去 ST）。
    zt = _num(zf.get("SJZT") if zf.get("SJZT") is not None else zf.get("ZT"))
    dt = _num(zf.get("SJDT") if zf.get("SJDT") is not None else zf.get("DT"))
    sjdt = _num(zf.get("SJDT"))
    szjs = _num(zf.get("SZJS"))
    xdjs = _num(zf.get("XDJS"))
    dn5 = sum(_num(zf.get(str(k))) for k in range(-10, -5))  # 跌幅>5%家数
    # 官方 21 档涨跌幅分布（-10..10）：负档合计=下跌家数、正档合计=上涨家数、0=平盘
    dist = {k: int(_num(zf.get(str(k)))) for k in range(-10, 11)}
    ratio = szjs / xdjs if xdjs else 0.0               # 涨跌家数比
    rval = dn5 / zt if zt else 0.0                     # R值

    s1 = _grade(yzt, 3.0, 0.0)                         # >+3 / 0~+3 / <0
    s2 = _grade(jinji, 40.0, 25.0)                     # ≥40 / 25-40 / <25
    s3 = _grade(fengban, 80.0, 70.0)                   # ≥80 / 70-80 / <70
    s4 = _grade(rval, 0.8, 2.0, higher_better=False)   # <0.8 / 0.8-2 / >2
    s5 = _grade(ratio, 1.5, 0.7)                       # >1.5 / 0.7-1.5 / <0.7
    total = s1 + s2 + s3 + s4 + s5
    verdict = "赚钱效应好" if total >= 7 else ("结构性行情" if total >= 4 else "亏钱效应主导")

    # 第一层辅助
    # 跌停 0 家时不造 999 哨兵值，直接留空（展示用，不参与打分）
    ztdt = round(zt / dt, 2) if dt else None
    ma5_env = None
    if ma5 is not None and close is not None:
        ma5_env = "5日线上方" if close > ma5 else "跌破5日线"

    return {
        "yzt": round(yzt, 2), "jinji": round(jinji, 2),
        "zhaban": round(zhaban, 2), "fengban": round(fengban, 2),
        "zt": int(zt), "dt": int(dt), "szjs": int(szjs), "xdjs": int(xdjs),
        "ratio": round(ratio, 2), "dn5": int(dn5), "rval": round(rval, 2),
        "ztdt": ztdt, "sjdt": int(sjdt), "ma5": round(ma5, 3) if ma5 is not None else None,
        "close": round(close, 3) if close is not None else None, "ma5_env": ma5_env,
        "dist": dist, "dist_src": "官方",
        "s1": s1, "s2": s2, "s3": s3, "s4": s4, "s5": s5,
        "total": total, "verdict": verdict, "data_ok": True,
    }


TDX_VIPDOC = os.environ.get("KPL_TDX_VIPDOC", r"C:\new_tdx\vipdoc")


def tdx_local_stats(date8):
    """本地通达信日线自算当日横截面（his 未入库时的替代源，2026-12-08 新增）。

    只用于**当日**补数：zhangfu_detail/zt_expression 当天要等 1~3 小时入库，
    而本地 lday 文件收盘后即可用。口径与官方有 ±1~3 只误差（ST 按 10% 处理、
    停牌复牌股会误判涨停），所以只用来算「跌幅>5%家数」和「连板晋级率」，
    涨跌家数/涨停跌停/封板率一律优先用 home_getinfo 的官方口径。
    返回 None 表示本机没有通达信数据（换机器时自动降级）。
    """
    if not os.path.isdir(TDX_VIPDOC):
        return None
    try:
        date8 = int(date8)
    except (TypeError, ValueError):
        return None
    rec = struct.Struct("<IIIIIfII")

    def _lim(mk, code):
        if mk == "bj":
            return 0.30
        if code.startswith(("688", "689", "300", "301")):
            return 0.20
        return 0.10

    s = {"up": 0, "dn": 0, "flat": 0, "zt": 0, "dt": 0, "lt5": 0, "top2": 0, "prev_zt": 0,
         "dist": {k: 0 for k in range(-10, 11)}}  # 21 档涨跌幅分布（本地自算，2026-12-09 加）
    for mk in ("sh", "sz", "bj"):
        for f in glob.glob(os.path.join(TDX_VIPDOC, mk, "lday", "*.day")):
            code = os.path.basename(f)[2:8]
            keep = ((mk == "sh" and code.startswith(("600", "601", "603", "605", "688", "689")))
                    or (mk == "sz" and code.startswith(("000", "001", "002", "003", "300", "301")))
                    or (mk == "bj" and code.startswith(("4", "8", "9"))))
            if not keep:
                continue
            try:
                with open(f, "rb") as fh:
                    fh.seek(-rec.size * 6, 2)
                    blob = fh.read(rec.size * 6)
                if len(blob) < rec.size * 3:
                    continue
                raw = [rec.unpack(blob[i:i + rec.size]) for i in range(0, len(blob), rec.size)]
            except Exception:
                continue
            rows = [(r[0], r[1] / 100.0, r[2] / 100.0, r[3] / 100.0, r[4] / 100.0) for r in raw]
            idx = {r[0]: i for i, r in enumerate(rows)}
            if date8 not in idx:
                continue
            i = idx[date8]
            if i < 2:
                continue
            p0, p1, cur = rows[i - 2], rows[i - 1], rows[i]
            if p0[4] <= 0 or p1[4] <= 0:
                continue
            L = _lim(mk, code)
            up_p = round(p1[4] * (1 + L), 2)
            prev_up = round(p0[4] * (1 + L), 2)
            pct = (cur[4] / p1[4] - 1) * 100
            # 21 档分布：正档 ceil、负档 floor（向远离 0 取整），只有 pct==0 才进 0 档。
            # 与开盘啦 -10..10 同语义：负档=下跌家数按跌幅分档、正档=上涨家数按涨幅分档、0=恰好平盘。
            # 若用 round 会把 ±0.5% 内的小涨小跌误归平盘（实测平盘虚高 700 家），故用 ceil/floor。
            # ST 按 10% 处理，20cm/30cm 大涨落 +10 档，与官方有 ±几只误差。
            if pct > 0:
                bucket = max(1, min(10, math.ceil(pct)))
            elif pct < 0:
                bucket = max(-10, min(-1, math.floor(pct)))
            else:
                bucket = 0
            s["dist"][bucket] += 1
            if pct > 0.0001:
                s["up"] += 1
            elif pct < -0.0001:
                s["dn"] += 1
            else:
                s["flat"] += 1
            today_zt = cur[4] >= up_p - 0.001
            if today_zt:
                s["zt"] += 1
            if cur[4] <= round(p1[4] * (1 - L), 2) + 0.001:
                s["dt"] += 1
            if pct < -5:
                s["lt5"] += 1
            if p1[4] >= prev_up - 0.001:
                s["prev_zt"] += 1
                if today_zt:
                    s["top2"] += 1
    s["jinji"] = round(s["top2"] / s["prev_zt"] * 100, 2) if s["prev_zt"] else None
    return s


def score_nowcast(db, local, ma5=None, close=None):
    """当日没有 his 统计时，用 home_getinfo(当日实时) + 本地日线，拼出同一套字段。

    坐实来源：ZRZTJ=801900 指数涨幅（用户页面 3.36% 核对）、tFengBan=封板率(与 daban_head 同源)、
    tZhangTing/tDieTing/SZJS/XDJS/ZHQD 均与 market_sentiment、本地日线交叉对上。
    仍属自算的两项（连板晋级率、跌幅>5%家数）在返回里标 source=nowcast，判定会注明。
    """
    yzt = _num(db.get("ZRZTJ")) if db.get("ZRZTJ") not in (None, "") else None
    fengban = _num(db.get("tFengBan")) if db.get("tFengBan") not in (None, "") else None
    zhaban = round(100 - fengban, 2) if fengban is not None else None
    zt = _num(db.get("tZhangTing"))
    dt = _num(db.get("tDieTing"))
    szjs = _num(db.get("SZJS"))
    xdjs = _num(db.get("XDJS"))
    ratio = szjs / xdjs if xdjs else None
    ztdt = round(zt / dt, 2) if dt else None
    dn5 = local["lt5"] if local else None
    jinji = local["jinji"] if local else None
    rval = dn5 / zt if (dn5 is not None and zt) else None

    s1 = _grade(yzt, 3.0, 0.0)
    s2 = _grade(jinji, 40.0, 25.0) if jinji is not None else None
    s3 = _grade(fengban, 80.0, 70.0) if fengban is not None else None
    s4 = _grade(rval, 0.8, 2.0, higher_better=False) if rval is not None else None
    s5 = _grade(ratio, 1.5, 0.7) if ratio is not None else None
    parts = [x for x in (s1, s2, s3, s4, s5) if x is not None]
    total = sum(parts) if len(parts) == 5 else None
    verdict = ("数据不全" if total is None
               else ("赚钱效应好" if total >= 7 else ("结构性行情" if total >= 4 else "亏钱效应主导")))
    ma5_env = ("5日线上方" if close > ma5 else "跌破5日线") if (ma5 is not None and close is not None) else None

    return {
        "yzt": round(yzt, 2) if yzt is not None else None, "jinji": jinji,
        "zhaban": zhaban, "fengban": round(fengban, 2) if fengban else None,
        "zt": int(zt), "dt": int(dt), "szjs": int(szjs), "xdjs": int(xdjs),
        "ratio": round(ratio, 2) if ratio is not None else None,
        "dn5": dn5, "rval": round(rval, 2) if rval is not None else None,
        "ztdt": ztdt,
        # 当日 tDieTing 本身就是去 ST 跌停家数（与历史行 SJDT 同口径），大面率代理可直用
        "sjdt": int(dt) if dt is not None else None, "ma5": round(ma5, 3) if ma5 is not None else None,
        "close": round(close, 3) if close is not None else None, "ma5_env": ma5_env,
        "dist": (local or {}).get("dist"), "dist_src": "本地自算" if local else None,
        "s1": s1, "s2": s2, "s3": s3, "s4": s4, "s5": s5,
        "total": total, "verdict": verdict, "data_ok": True, "source": "nowcast",
    }


# 涨跌分布 7 档（开盘啦 AppNews 收盘播报，2026-12-14 用户定：直接用开盘啦 7 档，
# 不再对照交易大师 11 档）。口径见 kpl_client._DIST_FOLD / fill_dist_fold。
DIST7_KEYS = ["涨1-3档", "涨4-7档", "涨8-10档", "平盘档",
              "跌1-3档", "跌4-7档", "跌8-10档"]
DIST7_LABELS = {"涨1-3档": "涨0~3%", "涨4-7档": "涨3~7%", "涨8-10档": "涨7~10%",
                "平盘档": "平盘", "跌1-3档": "跌0~3%", "跌4-7档": "跌3~7%",
                "跌8-10档": "跌7~10%"}
DIST7_ARCHIVE = os.path.join(os.path.dirname(HERE), "data", "mood_archive")
_DIST7_SCAN = {}          # 进程内一次性翻页结果（日期 → 行）


def _dist7_from_row(row):
    """把一行涨跌分布（留档 CSV 或接口 row）整理成 7 档 + 涨跌平。"""
    r = dict(row)
    try:
        KPLClient.fill_dist_fold(r)          # 旧留档缺折叠列时按 21 档回算
    except Exception:                        # noqa: BLE001
        pass
    dist = {}
    for k in DIST7_KEYS:
        try:
            dist[k] = int(float(r.get(k)))
        except (TypeError, ValueError):
            dist[k] = 0

    def _i(v):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None

    up, dn = _i(r.get("上涨家数")), _i(r.get("下跌家数"))
    zt, dt = _i(r.get("涨停家数")), _i(r.get("跌停家数"))
    if up is None:
        up = sum(dist[k] for k in DIST7_KEYS[:3]) + (zt or 0)
    if dn is None:
        dn = sum(dist[k] for k in DIST7_KEYS[4:]) + (dt or 0)
    return {"dist": dist, "up": up, "down": dn, "flat": dist["平盘档"],
            "zt": zt, "dt": dt, "date": r.get("日期"), "source": "开盘啦7档"}


def load_breadth_7(date_s, client=None, max_pages=70):
    """读开盘啦 7 档涨跌分布：先本地留档，缺则联网翻 AppNews 收盘播报，返回 dict 或 None。

    留档由每日数据同步（`kpl_fetch.py sync`）自动写入 `data/mood_archive/dist_YYYYMMDD.csv`；
    AppNews 只自带约 42 个交易日回溯窗口，更早的日期返回 None（调用方回落 21 档自算）。
    """
    p = os.path.join(DIST7_ARCHIVE, "dist_%s.csv" % str(date_s).replace("-", ""))
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            if rows:
                out = _dist7_from_row(rows[0])
                out["source"] = "开盘啦7档·留档"
                return out
        except Exception:                    # noqa: BLE001
            pass
    if client is None:
        return None
    if not _DIST7_SCAN:                      # 一次翻页，N 天共用
        try:
            for row in client.mood_dist_scan(max_pages=max_pages):
                if row.get("日期"):
                    _DIST7_SCAN[row["日期"]] = row
        except Exception:                    # noqa: BLE001
            return None
    row = _DIST7_SCAN.get(str(date_s))
    if not row:
        return None
    out = _dist7_from_row(row)
    out["source"] = "开盘啦7档·实时"
    return out


def collect(cfg, c):
    """抓近 N 日 zt_expression/zhangfu_detail/market_sentiment + 880003 收盘序列算 MA5。"""
    date_s = cfg["date"]
    cache = SW.load_cache(date_s, cfg.get("refresh", False))
    N = cfg.get("days", 5)

    # 用 zs_kline 交易日序列定位结束日（跳过周末/非交易日）
    kl = SW.cached_call(c, cache, "zs_kline", Type="d", st=2000)
    xs = [str(x) for x in (kl.get("x") or [])]
    ys = kl.get("y") or []
    closes = [_num(y[1]) if isinstance(y, (list, tuple)) and len(y) > 1 else None for y in ys]
    target = date_s.replace("-", "")
    if target in xs:
        end_i = xs.index(target)
    else:
        prev = [i for i, x in enumerate(xs) if x < target]
        if not prev:
            raise SystemExit(f"K线序列内无 {target} 及之前交易日")
        end_i = prev[-1]
    days = xs[max(0, end_i - N + 1):end_i + 1]

    results = []
    for d8 in days:
        ze_raw = SW.cached_call(c, cache, "zt_expression", Day=fmt(d8))
        zf_raw = SW.cached_call(c, cache, "zhangfu_detail", Day=fmt(d8))
        ze = (ze_raw.get("info") or []) if isinstance(ze_raw, dict) else []
        zf = (zf_raw.get("info") or {}) if isinstance(zf_raw, dict) else {}
        # 当日盘后统计未入库时，接口返回 1020 或空壳；此时打 data_ok=False，禁止用 0 算分
        ok = len(ze) > 8 and isinstance(zf, dict) and any(k in zf for k in ("ZT", "SZJS", "XDJS"))
        ms = SW.cached_call(c, cache, "market_sentiment", Day=fmt(d8)).get("info") or []
        ms_row = next((r for r in ms if isinstance(r, dict) and r.get("Day") == fmt(d8)), {})
        xi = xs.index(d8)
        ma5 = _ma(closes, xi, 5)
        close = closes[xi]
        r = score_day(ze, zf, ma5, close, data_ok=ok)
        # 当日 his 未入库：用 home_getinfo(当日实时) + 本地日线补，不再只留空行
        if not ok and d8 == target:
            hb = SW.cached_call(c, cache, "home_getinfo")
            if isinstance(hb, dict) and hb.get("Day") == fmt(d8):
                r = score_nowcast(hb.get("DaBanList") or {}, tdx_local_stats(d8), ma5, close)
        # 涨跌分布用开盘啦 7 档（上涨3档+平盘+下跌3档，2026-12-14 用户定，不再对照交易大师 11 档）。
        # 覆盖 score_day/score_nowcast 里的 21 档 dist；涨跌停家数不动（仍用开盘啦去 ST）。
        # 留档窗口（~42 交易日）以外无 7 档时，保留原 21 档自算，dist_src 标明，口径不混用。
        br = load_breadth_7(fmt(d8), c)
        if br:
            r["dist"] = br["dist"]
            r["dist_src"] = br["source"]
            r["dist_kind"] = "7"
            # 涨跌家数/涨跌比：与分布同源覆盖，保证「分布↔家数↔比值」自洽。
            r["szjs"] = br["up"]
            r["xdjs"] = br["down"]
            r["ratio"] = round(br["up"] / br["down"], 2) if br["down"] else None
        else:
            r["dist_kind"] = "21" if r.get("dist") else None
        r["date"] = fmt(d8)
        r["strong"] = ms_row.get("strong", "")
        r["lbgd"] = ms_row.get("lbgd", "")
        results.append(r)
    SW.save_cache(date_s, cache)
    return results


def run(cfg, client=None, encoding="utf-8-sig"):
    c = client or KPLClient(load_config(None))
    rows = collect(cfg, c)
    last = rows[-1]

    def _v(val, width):
        return ("—" if val is None else str(val)).rjust(width)

    def _dist_str(r):
        d = r.get("dist")
        if not d:
            return "—"
        src = r.get("dist_src") or ""
        if r.get("dist_kind") == "7":
            # 开盘啦 7 档：涨1-3 / 涨4-7 / 涨8-10 / 平盘 / 跌1-3 / 跌4-7 / 跌8-10
            parts = ["%s%d" % (DIST7_LABELS.get(k, k), d.get(k, 0)) for k in DIST7_KEYS]
            return "[%s] %s" % (src, " ".join(parts))
        neg = sum(d.get(k, 0) for k in range(-10, 0))   # 下跌家数（负档合计）
        pos = sum(d.get(k, 0) for k in range(1, 11))    # 上涨家数（正档合计）
        flat = d.get(0, 0)
        return "跌%d/平%d/涨%d[%s] -10..10:%s" % (
            neg, flat, pos, src,
            ",".join(str(d.get(k, 0)) for k in range(-10, 11)))

    print(f"赚钱效应（ima 三层体系 + 综合打分卡） | 复盘日 {cfg['date']} | 近 {len(rows)} 交易日")
    print(f"{'日期':<12}{'昨涨停%':>8}{'晋级%':>7}{'封板%':>7}{'R值':>7}{'涨跌比':>7}{'总分':>5}  判定")
    for r in rows:
        print(f"{r['date']:<12}{_v(r['yzt'], 8)}{_v(r['jinji'], 7)}{_v(r['fengban'], 7)}"
              f"{_v(r['rval'], 7)}{_v(r['ratio'], 7)}{_v(r['total'], 5)}  {r['verdict']}")

    print(f"\n===== 复盘日 {last['date']} 明细 =====")
    if not last.get("data_ok", True):
        print("  ⚠️ 涨停表现(zt_expression) / 涨跌幅分布(zhangfu_detail) 当日尚未入库，"
              "打分卡不可计算；不填充 0、不推算封板率/R值。")
        print(f"  仅可得：平均股价收 {last['close']} / MA5 {last['ma5']}（{last['ma5_env'] or 'n/a'}）。"
              "赚钱效应当日待补，请用已入库交易日的趋势判断。")
    else:
        if last.get("source") == "nowcast":
            print("  ℹ️ 当日 his 统计未入库，本行用 home_getinfo(当日实时) + 本地日线拼出：")
            print("     官方口径：昨涨停今表现=ZRZTJ(801900 指数涨幅)、封板率=tFengBan、涨停/跌停/涨跌家数、情绪强度=ZHQD")
            print("     自算口径：连板晋级率、跌幅>5%家数（本地日线，ST 按 10% 计，误差 ±1~3 只；官方入库后应覆盖）")
        print("第一层 全市场（大环境）：")
        print(f"  涨跌家数比 {last['ratio']}（涨{last['szjs']}/跌{last['xdjs']}）| "
              f"涨停/跌停比 {_v(last['ztdt'], 1)}（{last['zt']}/{last['dt']}）| "
              f"平均股价5日线 {last['ma5_env'] or 'n/a'}（收{last['close']} / MA5 {last['ma5']}）")
        print(f"  涨跌分布：{_dist_str(last)}")
        if last.get("dist_kind") == "7":
            print("    （7档=开盘啦收盘播报 21 档折叠：涨 0~3/3~7/7~10% + 平盘 + 跌镜像；"
                  "档位等宽 1%、不含涨停跌停，去ST家数见上方「涨停/跌停比」）")
        print("第二层 短线接力（打板/接力）：")
        print(f"  昨日涨停今表现 {last['yzt']:+.2f}% | 连板晋级率 {last['jinji']}% | "
              f"封板率 {last['fengban']}%（炸板{last['zhaban']}%）| R值 {last['rval']} | "
              f"大面率代理 {_v(last['sjdt'], 1)}/{last['zt']}（实际跌停/涨停）")
        print("综合打分卡（0-2分/项）：")
        labels = [("①昨涨停涨幅", "s1"), ("②连板晋级率", "s2"), ("③封板率", "s3"),
                  ("④R值", "s4"), ("⑤涨跌家数比", "s5")]
        print("  " + " | ".join(f"{n} {last[k]}" for n, k in labels) + f" = {last['total']}分 → {last['verdict']}")

    # 趋势提示（ima：单日≠趋势，看3-5天）；缺失日不参与
    valid = [r for r in rows if r.get("total") is not None]
    tot = [r["total"] for r in valid]
    if len(tot) >= 3:
        trend = "回升" if tot[-1] > tot[0] else ("走弱" if tot[-1] < tot[0] else "平稳")
        note = f"（复盘日未入库，按已入库 {len(tot)} 日）" if len(valid) < len(rows) else ""
        print(f"\n近{len(rows)}日有效总分 {tot} → {trend}{note}（ima 提醒：看3-5天趋势，勿用单日极端值下结论）")

    if cfg.get("out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["out"])) or ".", exist_ok=True)
        cols = ["日期", "昨涨停今表现%", "连板晋级率%", "炸板率%", "封板率%",
                "涨停家数(去ST)", "跌停家数(去ST)",
                "上涨家数", "下跌家数", "涨跌家数比", "涨停跌停比", "跌幅>5家数", "R值",
                "涨跌分布7档(开盘啦)", "涨跌分布21档(-10~10)", "分布来源",
                "收盘价", "MA5", "均线环境", "情绪强度", "连板高度",
                "①分", "②分", "③分", "④分", "⑤分", "总分", "判定"]
        with open(cfg["out"], "w", encoding=encoding, newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for r in rows:
                d = r.get("dist") or {}
                if r.get("dist_kind") == "7":
                    d7 = ",".join(str(d.get(k, 0)) for k in DIST7_KEYS)
                    d21 = ""
                else:
                    d7 = ""
                    d21 = ",".join(str(d.get(k, 0)) for k in range(-10, 11)) if d else ""
                w.writerow([r["date"], r["yzt"], r["jinji"], r["zhaban"], r["fengban"],
                            r["zt"], r["dt"], r["szjs"], r["xdjs"], r["ratio"], r["ztdt"],
                            r["dn5"], r["rval"], d7, d21, r.get("dist_src") or "",
                            r["close"], r["ma5"], r["ma5_env"],
                            r["strong"], r["lbgd"], r["s1"], r["s2"], r["s3"], r["s4"], r["s5"],
                            r["total"], r["verdict"]])
        print(f"[OK] CSV -> {cfg['out']} ({len(rows)} 行)")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description="赚钱效应分析（ima 三层体系+综合打分卡）")
    ap.add_argument("--date", required=True, help="复盘日 YYYY-MM-DD")
    ap.add_argument("--days", type=int, default=5, help="回溯交易日数（默认5，ima建议看3-5天）")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    run({"date": args.date, "days": args.days, "refresh": args.refresh, "out": args.out})


if __name__ == "__main__":
    main()
