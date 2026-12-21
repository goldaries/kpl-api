#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
数据同步 · 通达信自定义板块（复盘 skill 板块分析口径，2026-12-08 定稿）

写盘 = 全量重建（继承老复盘 aitrade/tdx_blocks.py 的固定板块功能）：
  - 保留不动：index / board / board2 / ETF + 任何「显示名为纯数字」的自定义板块
  - 删除：其余所有自定义板块（旧 FX / 旧 TK 题材块 / 其它手工块）
  - 固定板块：1板/2板/3板/多板（当日涨停梯队，成交额降序）+ 跌停/炸板/大长腿候选（收盘快照，剔ST；
    炸板=原「炸板票」，2026-12-09 改名并上移到跌停之后；大长腿候选加「2亿<当日成交额<15亿」过滤），
    口径与老复盘 tdx_blocks.py 完全一致
  - FX 板块（新增）：板块来源 = 本次复盘 watch 入选池；成分 = 启动日→复盘日期间有过涨停的票；
    入库日 = 该票在该板块池首次涨停日；排序（2026-12-21 用户定）= 复盘日**当日涨停**的票置顶
    （按连板身位降序，同身位按当日成交额降序），其余未涨停票维持原「入库日收盘→复盘日收盘涨幅降序」

流程：
  1) 读 watch 汇总CSV(板块清单/启动日) + 个股涨停明细CSV(--stock-out) → FX 板块
  2) 复用 tdx_blocks.py 取当日涨停梯队 + 收盘快照 → 固定板块（--skip-fixed 可跳过）
  3) 对每只 FX 票取日线(**优先本地通达信 .day，不复权同口径**；本地缺该股/该日才回退交易大师接口)，
     算 入库日收盘→复盘日收盘 涨幅
  4) 全量重建：保留块 + 固定块 + FX 块 一次写 .blk/cfg/clr；默认预览，--apply/--auto 才写通达信
     （写前自动备份 cfg/clr + 待删 .blk，--auto 下客户端运行则只更 .blk 不动索引）

用法：
  python sync_tdx.py --date 2026-12-04 --summary <汇总.csv> --stocks <涨停明细.csv>
  python sync_tdx.py --date 2026-12-04 --summary ... --stocks ... --apply   # 写入通达信
"""
import argparse
import csv
import json
import os
import re
import shutil
import ssl
import struct
import sys
import time
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
CACHE_DIR = os.path.join(SKILL_DIR, "_cache", "sync_tdx")
# 通达信自定义板块目录 / 老复盘模块目录：均可用环境变量覆盖（2026-12-21 开源改造）
TDX_BLOCKNEW = os.environ.get("KPL_TDX_BLOCKNEW", r"C:\new_tdx\T0002\blocknew")
AITRADE_DIR = os.environ.get("KPL_AITRADE_DIR", os.path.join(SKILL_DIR, "aitrade"))  # 老复盘 tdx_blocks.py（固定板块口径）

BLK_ALL = "FX00"          # 全部入选板块成分股（去重）
BLK_PREFIX = "FX"         # 板块编号前缀
# 全量重建时永久保留的板块：用户点名的 3 指数块 + ETF 关注块；系统块 zxg/tjg 不在 cfg 里但也不动
KEEP_FILES = {"INDEX", "BOARD", "BOARD2", "ETF"}
KEEP_EXTRA_FILES = {"ZXG", "TJG"}
API_BASE = "https://trade-api.jiaoyidashi.net"   # 仅本地日线缺失时兜底
TDX_LDAY = os.environ.get("KPL_TDX_VIPDOC", r"C:\new_tdx\vipdoc")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


# ---------------- 基础工具 ----------------
def market_prefix(code):
    """通达信 blk 行首市场位：沪=1 深=0 北=2"""
    c = str(code).zfill(6)
    if c.startswith(("60", "68", "90", "50", "51", "58", "56", "11")):
        return "1"
    if c.startswith(("4", "8", "920")):
        return "2"
    return "0"


def blk_code(code):
    return market_prefix(code) + str(code).zfill(6)


def fit_gbk(s, maxbytes=20):
    """GBK 逐字追加，避免半个汉字"""
    out = b""
    for ch in s:
        b = ch.encode("gbk", "ignore")
        if len(out) + len(b) > maxbytes:
            break
        out += b
    return out


def block_name(name):
    """板块显示名：去特殊字符，控制长度"""
    s = re.sub(r"[\s()（）·/\\]", "", str(name))
    return s


def read_csv(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def api_get(path, retry=3):
    err = None
    for i in range(retry):
        try:
            req = urllib.request.Request(API_BASE + path, headers=UA)
            with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            err = e
            time.sleep(0.6 * (i + 1))
    return {"ERR": str(err)}


def load_bar_cache():
    p = os.path.join(CACHE_DIR, "bars.json")
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_bar_cache(cache):
    os.makedirs(CACHE_DIR, exist_ok=True)
    json.dump(cache, open(os.path.join(CACHE_DIR, "bars.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


def cache_fresh(cache, d1):
    """缓存是否已含复盘日 d1 的行情：同一天内复用，跨日自动重取（否则涨幅会全空）。"""
    if cache.get("__asof__") == d1:
        return True
    vals = [v for k, v in cache.items() if k != "__asof__" and isinstance(v, dict)]
    if vals and sum(1 for v in vals if d1 in v) >= 0.8 * len(vals):
        cache["__asof__"] = d1
        return True
    return False


def tdx_day_path(code):
    """本地通达信日线路径。

    ⚠️ 判定顺序有坑：北交所有 920xxx 段，若先判 `code[0] in "69"` 会被误认成沪市
    （'9' 也在 "69" 里）→ 必须先判北交所。`aitrade/tdx_blocks.py::_day_path` 有同一处坑。
    """
    c = str(code).zfill(6)
    if c.startswith(("92", "4", "8")):
        mkt = "bj"
    elif c.startswith(("60", "68", "69", "90")):
        mkt = "sh"
    else:
        mkt = "sz"
    return os.path.join(TDX_LDAY, mkt, "lday", "%s%s.day" % (mkt, c))


def local_day_closes(code):
    """读本地 .day → {YYYY-MM-DD: 收盘}（不复权，与交易大师 adjust=none 同口径）。

    2026-12-14 起本函数成为主源（去交易大师依赖）：.day 就是不复权原始价，
    FX 板块「入池日→复盘日涨幅」用它算与原接口逐字一致；读不到返回 {}。
    """
    p = tdx_day_path(code)
    if not os.path.exists(p):
        return {}
    raw = open(p, "rb").read()
    out = {}
    for i in range(len(raw) // 32):
        d, _o, _h, _l, c = struct.unpack("<IIIII", raw[i * 32:i * 32 + 20])
        s = str(d)
        if len(s) == 8 and c:
            out["%s-%s-%s" % (s[:4], s[4:6], s[6:])] = c / 100.0
    return out


def local_day_amount(code, date):
    """读本地通达信 .day 的当日成交额（元，不复权）；读不到返回 None。

    .day 每条 32 字节 = <IIIIIfI>：日期/开/高/低/收/成交额(float)/成交量。
    成交额与固定梯队 local_limit_items 的 turnover 同源同口径（2026-12-21 加，供 FX 涨停票同身位排序）。
    """
    c = str(code).zfill(6)
    p = tdx_day_path(c)
    if not os.path.exists(p):
        return None
    d8 = str(date).replace("-", "")
    raw = open(p, "rb").read()
    for i in range(len(raw) // 32):
        d, _o, _h, _l, _c, amt, _v = struct.unpack_from("<IIIIIfI", raw, i * 32)
        if str(d) == d8:
            return float(amt)
    return None


def get_bars(code, cache, d1=None, retried=None):
    """取个股不复权日线 -> {日期: 收盘}。

    主源：本地通达信 `.day`（零联网、零付费）；本地缺该代码/缺 d1 时回退交易大师接口
    （带磁盘缓存，`retried` 集合避免同一轮重复请求）。
    """
    key = str(code).zfill(6)
    local = local_day_closes(key)
    if local and (d1 is None or d1 in local):
        return local
    cached = cache.get(key)
    if isinstance(cached, dict) and (d1 is None or d1 in cached):
        return cached
    if retried is not None and key in retried:
        return local or cached or {}
    if retried is not None:
        retried.add(key)
    d = api_get(f"/api/instruments/stock/{key}/bars?period=1d&adjust=none&limit=400")
    closes = {}
    for x in (d.get("data") or []):
        ts = str(x.get("timestamp") or "")[:10]
        if ts and x.get("close") is not None:
            closes[ts] = float(x["close"])
    if closes:
        cache[key] = closes
    return local or closes


def pct_from(closes, d0, d1):
    """d0→d1 收盘涨幅%；无数据返回 None"""
    c0, c1 = closes.get(d0), closes.get(d1)
    if c0 is None or c1 is None or c0 == 0:
        return None
    return round((c1 - c0) / c0 * 100, 2)


def fx_sort_key(rec, day_zt):
    """FX 板块成分排序键（2026-12-21 用户定）：
    复盘日当日涨停的票置顶——按连板身位(streak)降序，同身位按当日成交额(amt)降序；
    其余未涨停票排后面，维持原「入库日→复盘日涨幅降序」，无涨幅(数据缺失)排末尾。
    day_zt: {code: {"streak": 连板数, "amt": 当日成交额}}，非当日涨停票不在其中。
    """
    zt = day_zt.get(rec["code"])
    if zt:
        return (0, -zt["streak"], -zt["amt"])
    return (1, rec["pct"] is None, -(rec["pct"] or 0))


def tdx_running():
    """检测通达信客户端是否在运行（运行中写 cfg 会在客户端退出时被内存覆盖）。"""
    try:
        import subprocess
        out = subprocess.check_output(["tasklist", "/FO", "CSV", "/NH"],
                                      stderr=subprocess.DEVNULL, timeout=12)
        s = out.decode("gbk", "ignore").lower()
        return any(k in s for k in ("tdxw.exe", "new_tdx", "tdx.exe", "通达信"))
    except Exception:
        return False


# ---------------- 通达信 cfg 读写（全量重建板块用，格式同 tdx_blocks.py） ----------------
NAME_LEN = 50
FILE_LEN = 70
REC = 120


def read_cfg_records(outdir):
    """读 blocknew.cfg -> [(显示名, 文件名)]，120字节/条，名[0:50]GBK、文件名[50:120]ASCII。"""
    p = os.path.join(outdir, "blocknew.cfg")
    if not os.path.exists(p):
        return []
    raw = open(p, "rb").read()
    recs = []
    for i in range(0, len(raw) - REC + 1, REC):
        r = raw[i:i + REC]
        nm = r[:NAME_LEN].split(b"\x00")[0].decode("gbk", "ignore")
        fn = r[NAME_LEN:NAME_LEN + FILE_LEN].split(b"\x00")[0].decode("gbk", "ignore")
        if nm or fn:
            recs.append((nm, fn))
    return recs


def is_keep_block(name, fname):
    """是否保留不动：index/board/board2/ETF，或板块名(显示名)为纯数字。"""
    fu = fname.strip().upper()
    if fu in KEEP_FILES or fu in KEEP_EXTRA_FILES:
        return True
    nm = re.sub(r"\s", "", str(name))
    return bool(nm) and nm.isdigit()


def make_cfg_bytes(recs):
    """[(显示名, 文件名)] -> cfg 字节；名/文件名分别落在 [0:50]/[50:120]，\0 填充。"""
    buf = bytearray()
    for nm, fn in recs:
        rec = bytearray(REC)
        nb = fit_gbk(nm, NAME_LEN - 1)
        rec[0:len(nb)] = nb
        fb = fit_gbk(fn, FILE_LEN - 1)
        rec[NAME_LEN:NAME_LEN + len(fb)] = fb
        buf += rec
    return bytes(buf)


# ---------------- 固定板块（继承老复盘 tdx_blocks.py 口径） ----------------
def build_fixed_blocks(date, snap=None):
    """复用老复盘 aitrade/tdx_blocks.py 的取数与口径生成固定板块：
      1板/2板/3板/多板（当日涨停梯队，成交额降序）+ 跌停/炸板/大长腿候选（收盘快照，剔 ST；
      大长腿限 2亿<当日成交额<15亿）。
    返回 [(显示名, 文件名, [6位代码...])]，取数失败返回 []。
    date: YYYY-MM-DD; snap 可由外部传入以复用（{code:{name,price,prev,amt,high}}）。"""
    if AITRADE_DIR not in sys.path:
        sys.path.insert(0, AITRADE_DIR)
    # 开源版可能不带老复盘 aitrade/tdx_blocks.py；缺失时按「取数失败返回 []」既有契约降级，不阻断主流程
    try:
        import tdx_blocks as tb
    except ImportError:
        print(f"[WARN] 未找到 tdx_blocks（KPL_AITRADE_DIR={AITRADE_DIR}），跳过固定梯队板块生成")
        return [], None

    days, pools = tb.walk_days(date, 13)      # 回看13个交易日算连板
    if not days:
        return [], None
    today = days[-1]
    today_items = list(pools[today])
    if snap is None:
        try:
            snap = tb.fetch_eod_snapshot()
            if len(snap) < 1000:
                snap = None
        except Exception:
            snap = None
    if not today_items:                        # 当日涨停池滞后 → 本地日线/同花顺兜底
        today_items = tb.local_limit_items(today.replace("-", ""))
        if not today_items:
            today_items = tb.ths_limit_items(today)
    if snap:
        for x in today_items:
            x["name"] = x.get("name") or (snap.get(x["code"]) or {}).get("name", "")
            if not x.get("turnover"):
                x["turnover"] = (snap.get(x["code"]) or {}).get("amt", 0)
    try:
        tb.fix_streaks(today_items, today)
    except Exception:
        pass
    ladder = tb.plan_blocks([], today_items, False, False)[:4]   # 只要梯队四块，不含题材块
    extra = tb.extra_blocks_from_snapshot(snap) if snap else []
    blocks = ladder + extra
    names = tb.build_name_map(snap, {}, today_items)
    blocks, _ = tb.drop_st(blocks, names)       # 统一剔 ST
    return [(label, fn, codes) for label, fn, codes, note in blocks], snap


# ---------------- 主逻辑 ----------------
def build(date, summary_csv, stocks_csv, cache):
    summ = read_csv(summary_csv)
    stocks = read_csv(stocks_csv)
    date = date.replace("-", "")
    d1 = f"{date[:4]}-{date[4:6]}-{date[6:]}"

    # 复盘日当日涨停票 → {code: {"streak": 连板数, "amt": 当日成交额}}（2026-12-21 加）
    # 来源：stocks 涨停明细里日期==复盘日的记录；连板数取最大值兜底多题材重复行；
    # 成交额读本地 .day 当日值（取不到记 0，同身位时稳定保持原相对顺序）。
    day_zt = {}
    for r in stocks:
        d = str(r.get("日期") or "").strip().replace("-", "")
        if d != date:
            continue
        sc = str(r.get("股票代码") or "").strip().zfill(6)
        if not sc:
            continue
        try:
            streak = int(r.get("连板数") or 1)
        except (ValueError, TypeError):
            streak = 1
        if sc not in day_zt or streak > day_zt[sc]["streak"]:
            day_zt[sc] = {"streak": streak, "amt": None}
    for sc in day_zt:
        day_zt[sc]["amt"] = local_day_amount(sc, d1) or 0

    # 板块清单 + 启动日
    plates = {}
    for r in summ:
        code = str(r.get("题材代码") or "").strip()
        if not code:
            continue
        plates[code] = {
            "code": code,
            "name": str(r.get("题材名称") or "").strip(),
            "start": str(r.get("本轮启动日") or "").strip(),
        }

    # 每只票在每板块池的入库日 = 最早涨停出现日；记录名称
    pool = {}  # (plate_code, stock_code) -> {"name", "in_date"}
    for r in stocks:
        pc = str(r.get("题材代码") or "").strip()
        sc = str(r.get("股票代码") or "").strip().zfill(6)
        d = str(r.get("日期") or "").strip().replace("-", "")
        if not pc or not sc or not d or pc not in plates:
            continue
        d = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        k = (pc, sc)
        if k not in pool or d < pool[k]["in_date"]:
            pool[k] = {"name": str(r.get("股票名称") or "").strip(), "in_date": d}

    # 唯一的股票代码集合 -> 取行情（缓存缺复盘日收盘则重取，跨日复盘不会算空）
    all_codes = sorted({sc for _, sc in pool})
    print(f"板块 {len(plates)} 个 | (板块,个股) 组合 {len(pool)} | 不同个股 {len(all_codes)} 只 | 当日涨停置顶 {len(day_zt)} 只")
    print(f"取日线（缓存 {len(cache) - (1 if '__asof__' in cache else 0)} 只）...")
    bars = {}
    retried = set()
    for i, sc in enumerate(all_codes, 1):
        bars[sc] = get_bars(sc, cache, d1, retried)
        if i % 50 == 0 or i == len(all_codes):
            print(f"  {i}/{len(all_codes)}", flush=True)
    if retried:
        print(f"  本轮重取 {len(retried)} 只（缓存缺 {d1} 收盘）")
    missing = sum(1 for sc in all_codes if d1 not in bars.get(sc, {}))
    if missing:
        print(f"  ⚠ {missing} 只无 {d1} 收盘价（停牌/接口缺口），涨幅记空并排末尾")
    cache["__asof__"] = d1
    save_bar_cache(cache)

    # 按板块组织，涨幅降序
    by_plate = {pc: [] for pc in plates}
    all_rows = []
    for (pc, sc), info in pool.items():
        closes = bars.get(sc, {})
        # 入库日若无收盘(停牌等)，回退到该股首个>=入库日的交易日
        d0 = info["in_date"]
        if d0 not in closes:
            later = sorted(k for k in closes if k >= d0)
            d0 = later[0] if later else d0
        pct = pct_from(closes, d0, d1)
        rec = {"code": sc, "name": info["name"], "in_date": info["in_date"],
               "d0": d0, "pct": pct}
        by_plate[pc].append(rec)
        all_rows.append(dict(rec, plate=pc, plate_name=plates[pc]["name"]))

    for pc in by_plate:
        # 当日涨停置顶（身位降序→同身位成交额降序）；其余维持涨幅降序，无涨幅排末尾
        by_plate[pc].sort(key=lambda x: fx_sort_key(x, day_zt))

    # 板块编号：按 watch 汇总顺序（已按强度/涨停排序）FX01..
    files = {}
    names = {}
    order = [str(r.get("题材代码") or "").strip() for r in summ
             if str(r.get("题材代码") or "").strip() in plates]
    seen = set()
    order = [c for c in order if not (c in seen or seen.add(c))]
    for i, pc in enumerate(order, 1):
        fid = f"{BLK_PREFIX}{i:02d}"
        files[fid] = [blk_code(r["code"]) for r in by_plate[pc]]
        names[fid] = f"{fid} {block_name(plates[pc]['name'])}"
    # 总表
    seen_codes, all_codes_sorted = set(), []
    for pc in order:
        for r in by_plate[pc]:
            if r["code"] not in seen_codes:
                seen_codes.add(r["code"])
                all_codes_sorted.append(r)
    all_codes_sorted.sort(key=lambda x: fx_sort_key(x, day_zt))
    files[BLK_ALL] = [blk_code(r["code"]) for r in all_codes_sorted]
    names[BLK_ALL] = "FX总池"

    return files, names, all_rows, order


def export(files, names, all_rows, outdir, apply_to_tdx, write_cfg=True, detail_out=None,
           fixed_blocks=None, apply_date=None):
    """全量重建板块：保留 index/board/board2/ETF + 纯数字名板块，删其余自定义板块，
    再写固定板块（梯队+跌停/炸板/大长腿）+ FX 板块。fixed_blocks=[(显示名,文件名,[代码...])]。"""
    os.makedirs(outdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fixed_blocks = fixed_blocks or []

    # 本轮要写入的板块：固定块 + FX 块 -> fname -> (显示名, codes)
    new_blocks = {}
    for label, fn, codes in fixed_blocks:
        new_blocks[fn.upper()] = (label, [blk_code(c) for c in codes])
    for fid in files:
        new_blocks[fid.upper()] = (names.get(fid, fid), list(files[fid]))
    new_fnames = {f.upper() for f in new_blocks}

    # 全量重建时不动的板块（读现有 cfg）；预览目录无 cfg -> kept 为空
    kept = []
    removed = []
    if apply_to_tdx:
        for nm, fn in read_cfg_records(outdir):
            if is_keep_block(nm, fn):
                kept.append((nm, fn))
            else:
                removed.append((nm, fn))
        # 保留块若与本轮新块同名，以新块为准（去重）
        kept = [(nm, fn) for nm, fn in kept if fn.upper() not in new_fnames]
        removed = [(nm, fn) for nm, fn in removed if fn.upper() not in new_fnames]

    if apply_to_tdx and write_cfg:
        bak = os.path.join(outdir, f"_bak_{stamp}")
        os.makedirs(bak, exist_ok=True)
        for f in ("blocknew.cfg", "blocknew.clr"):
            p = os.path.join(outdir, f)
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(bak, f))
        # 备份即将被删除的 .blk（含系统块之外全部自定义块）
        for nm, fn in removed:
            p = os.path.join(outdir, fn + ".blk")
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(bak, fn + ".blk"))
        print(f"已备份 cfg/clr + 待删 .blk → {bak}")

    # 1) 写 .blk（成分股；客户端运行时也安全，不会被内存回写覆盖）
    for fn, (_, codes) in new_blocks.items():
        with open(os.path.join(outdir, fn + ".blk"), "w", encoding="ascii", newline="") as f:
            f.write("".join(c + "\r\n" for c in codes))

    # 涨幅明细 CSV（预览/核对）
    detail = detail_out or os.path.join(SKILL_DIR, "fx_涨幅明细.csv")
    os.makedirs(os.path.dirname(detail), exist_ok=True)
    with open(detail, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["板块代码", "板块名称", "股票代码", "股票名称", "入库日", "计价起始日", "入库至今涨幅%"])
        for r in sorted(all_rows, key=lambda x: (x["plate"], x["pct"] is None, -(x["pct"] or 0))):
            w.writerow([r["plate"], r["plate_name"], r["code"], r["name"],
                        r["in_date"], r["d0"], "" if r["pct"] is None else r["pct"]])
    print(f"涨幅明细 CSV -> {detail}")

    if not apply_to_tdx:
        # 预览目录：清掉非本轮的残留 FX .blk，便于核对
        for fn in os.listdir(outdir):
            if fn.lower().endswith(".blk") and os.path.splitext(fn)[0].upper() not in new_fnames:
                os.remove(os.path.join(outdir, fn))
        print(f"blk 已生成 → {outdir}（固定 {len(fixed_blocks)} + FX {len(files)}，未写入通达信）")
        return

    if not write_cfg:
        print(f"⚠ 通达信客户端运行中：{len(new_blocks)} 个 .blk 成分已更新，跳过 blocknew.cfg/clr 写入，"
              f"也暂不删除旧板块（客户端退出时会用内存覆盖索引）。"
              f"关闭客户端后重跑一次 sync --apply 即可完成全量重建。")
        return

    # 2) 全量重建 blocknew.cfg：保留块 + 固定块 + FX 块
    cfg = os.path.join(outdir, "blocknew.cfg")
    recs = list(kept)
    for fn, (nm, _) in new_blocks.items():
        recs.append((nm, fn))
    open(cfg, "wb").write(make_cfg_bytes(recs))

    # 3) 删除被移除板块的 .blk
    for nm, fn in removed:
        p = os.path.join(outdir, fn + ".blk")
        if os.path.exists(p) and fn.upper() not in KEEP_EXTRA_FILES:
            os.remove(p)

    # 4) blocknew.clr 补齐
    clr = os.path.join(outdir, "blocknew.clr")
    craw = open(clr, "rb").read() if os.path.exists(clr) else b""
    cur = len(craw) // 40
    if len(recs) > cur:
        with open(clr, "ab") as f:
            f.write(b"\0" * 40 * (len(recs) - cur))

    print(f"板块全量重建完成：保留 {len(kept)} 个（index/board/board2/ETF + 纯数字名），"
          f"删除 {len(removed)} 个，写入 固定 {len(fixed_blocks)} + FX {len(files)}，共 {len(recs)} 组")
    if removed:
        print(f"  已删除自定义板块：{'、'.join(nm or fn for nm, fn in removed)}")
    print("⚠ 需重启通达信才能在自定义板块里看到变更")


def main(argv=None):
    ap = argparse.ArgumentParser(description="数据同步：复盘板块分析结果 → 通达信自定义板块")
    ap.add_argument("--date", required=True, help="复盘日 YYYY-MM-DD")
    ap.add_argument("--summary", required=True, help="watch 板块关注池汇总CSV")
    ap.add_argument("--stocks", required=True, help="watch 个股涨停明细CSV(--stock-out)")
    ap.add_argument("--apply", action="store_true", help="写入通达信 blocknew（强制，需先关闭客户端）；否则只导出预览")
    ap.add_argument("--auto", action="store_true",
                    help="复盘默认模式：始终写入 .blk 成分；客户端未运行则连 cfg/clr 索引一起更新，"
                         "客户端运行中则跳过索引写入并提示（不会被内存覆盖）")
    ap.add_argument("--detail-out", help="涨幅明细 CSV 输出路径（默认 skill/fx_涨幅明细.csv）")
    ap.add_argument("--out", default=os.path.join(SKILL_DIR, "fx_blk_out"),
                    help="预览导出目录（--apply/--auto 时忽略，直接写 TDX_BLOCKNEW）")
    ap.add_argument("--skip-fixed", action="store_true",
                    help="不重建固定板块（梯队+跌停/炸板/大长腿），仅做 FX 板块；一般不用")
    args = ap.parse_args(argv)

    cache = load_bar_cache()
    files, names, all_rows, order = build(args.date, args.summary, args.stocks, cache)
    print(f"\nFX 板块清单：{'、'.join(names[f] for f in files if f != BLK_ALL)}")
    print(f"FX 总池 {len(files[BLK_ALL])} 只")

    # 固定板块（老复盘口径）：1板/2板/3板/多板 + 跌停/炸板/大长腿候选（2亿~15亿）
    fixed_blocks = []
    if not args.skip_fixed:
        try:
            fixed_blocks, _ = build_fixed_blocks(args.date)
            print(f"固定板块：{'、'.join(f'{lb}({len(cs)})' for lb, fn, cs in fixed_blocks)}")
        except Exception as e:
            print(f"⚠ 固定板块生成失败（{e}）：本次只写 FX 板块")

    if args.apply or args.auto:
        write_cfg = True
        if args.auto and not args.apply and tdx_running():
            write_cfg = False
            print("[auto] 检测到通达信客户端正在运行 → 本次只更新成分 .blk，不动索引 cfg/clr")
        elif args.auto:
            print("[auto] 通达信客户端未运行 → 成分 + 板块索引一并更新（全量重建）")
        export(files, names, all_rows, TDX_BLOCKNEW, True, write_cfg, args.detail_out, fixed_blocks)
    else:
        export(files, names, all_rows, args.out, False, True, args.detail_out, fixed_blocks)


if __name__ == "__main__":
    main()
