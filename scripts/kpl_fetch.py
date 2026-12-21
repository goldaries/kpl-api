#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开盘啦数据抓取 CLI。

    python kpl_fetch.py apis                      列出全部接口与参数
    python kpl_fetch.py init --legacy <kplapi.py> 从原抓包代码迁移凭据
    python kpl_fetch.py selftest                 连通性自检（需已 init）
    python kpl_fetch.py nodes                    行情节点发现（getIPList）
    python kpl_fetch.py fields                   查看中文字段对照表
    python kpl_fetch.py detail --stock 000001   个股龙虎榜完整详情（含席位明细）
    python kpl_fetch.py call <api> [参数]        调单个接口，输出 JSON
    python kpl_fetch.py daily  --list <kpl_list.csv> --out <dir>
    python kpl_fetch.py lhb    --out <dir>
    python kpl_fetch.py plates --codes 000001,600000 --out <csv>
    python kpl_fetch.py history --plate 801584 --date 2026-12-01 --out <csv>
    python kpl_fetch.py history --plate 801584 --from 2026-11-24 --to 2026-12-04 --out <csv>
    python kpl_fetch.py history --plate 801584 --date 2026-12-01 --rstart 1000 --rend 1030 --out <csv>
    python kpl_fetch.py review --date 2026-12-04 --out <dir>      复盘 6 类盯盘数据一次性落盘
    python kpl_fetch.py review --from 2026-12-03 --to 2026-12-04 --out <dir>
    python kpl_fetch.py tianti  --date 2026-12-03 --out <dir>      涨停天梯（梯队个股 + 题材汇总）
    python kpl_fetch.py pmld    --date 2026-12-03 --out <dir>      盘面亮点（标签+个股+描述）
    python kpl_fetch.py weather --date 2026-12-03 --out <dir>      风向标历史（向上/向下各3只+题材，Day回溯）
    python kpl_fetch.py avgprice --out <csv>                      平均股价(SH880003)当日分时（涨跌幅分档，仅当日）
    python kpl_fetch.py kline --date 2026-12-03                   指数日K：定位指定日（涨跌幅+量能档位）
    python kpl_fetch.py kline --type w --out <csv>                周K落盘；--type m 月K / 5/30/60 分钟K
    python kpl_fetch.py emotion --days 5 --out <csv>              板块情绪（ima框架）：最近5天最强题材+情绪状态+周期阶段
    python kpl_fetch.py mood --out <dir>                          情绪页当日实时（涨跌家数/涨跌停/量能，免等历史入库）

所有写盘默认 UTF-8 BOM（Excel 直开不乱码）；加 --encoding gbk 可兼容
E:/WYTrader/data 下的老 CSV。批量请求默认间隔 1.0 秒，可用 --sleep 调整。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from datetime import date as _date, timedelta as _td
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kpl_client import (  # noqa: E402
    APIS, PANKOU_COLS, PLATE_INFO_COLS, STOCK_PLATE_COLS,
    KPLApiError, KPLClient, add_exchange_suffix, config_from_legacy,
    load_config, rename_cn, field_rows, cn_name,
    LEGACY_HOSTS, LEGACY_NODE_DISCOVERY_URL,
)

CONFIG_CANDIDATES = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "kpl_config.json"),
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kpl_config.json"),
    os.path.expanduser("~/.workbuddy/kpl_config.json"),
]


def _default_config_path() -> str:
    """配置默认放用户目录，与 skill 目录分离，避免凭据随 skill 被打包/同步。"""
    user_cfg = os.path.expanduser("~/.workbuddy/kpl_config.json")
    if os.path.isfile(user_cfg):
        return user_cfg
    for p in CONFIG_CANDIDATES:
        if os.path.isfile(p):
            return p
    os.makedirs(os.path.dirname(user_cfg), exist_ok=True)
    return user_cfg


def _client(args) -> KPLClient:
    cfg = load_config(getattr(args, "config", None))
    if getattr(args, "sleep", None) is not None:
        cfg["sleep"] = args.sleep
    # 2026-12-05 主域迁移：默认全量 kaipanla.com；--legacy-domain 一键回退旧域（排障用）
    if getattr(args, "legacy_domain", False):
        cfg["legacy_domain"] = True
        cfg["hosts"] = dict(LEGACY_HOSTS)
        cfg["node_url"] = LEGACY_NODE_DISCOVERY_URL
    return KPLClient(cfg, verbose=getattr(args, "verbose", False))


def _write_csv(path: str, rows: List[Dict[str, Any]], encoding: str = "utf-8-sig"):
    if not rows:
        print(f"[WARN] 无数据，未写文件：{path}")
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    cols: List[str] = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with open(path, "w", encoding=encoding, newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"[OK] 写入 {len(rows)} 行 -> {path}")


def _read_plate_list(path: str):
    """板块清单可能是 GBK（WYTrader 老文件）或 UTF-8，自动探测。

    --encoding 只控制「输出」CSV，不能拿来读清单，否则用 utf-8-sig 读 GBK
    会让「板块」列变成乱码、整批被静默跳过（2026-12-03 实测踩到）。
    """
    for enc in ("utf-8-sig", "gbk", "gb18030", "utf-8"):
        try:
            with open(path, "r", encoding=enc, errors="strict", newline="") as f:
                rows = list(csv.DictReader(f))
            if rows and any((r.get("板块") or r.get("PlateID")) for r in rows):
                return rows, enc
        except (UnicodeDecodeError, LookupError):
            continue
    raise KPLApiError(f"无法识别板块清单编码或缺少「板块」列：{path}")


def _dump(obj: Any, out: str = "", encoding: str = "utf-8"):
    text = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    if out:
        with open(out, "w", encoding=encoding) as f:
            f.write(text)
        print(f"[OK] JSON -> {out}")
    else:
        print(text)


# ---------------- 子命令 ----------------
def cmd_apis(args):
    c = _client(args)
    legacy = bool(c.cfg.get("legacy_domain"))
    dom = "longhuvip.com（旧域回退）" if legacy else "kaipanla.com"
    tip = "（去掉该参数即回到默认新域）" if legacy else "（加 --legacy-domain 可临时回退旧域）"
    print(f"当前主域：{dom}  {tip}\n")
    print(f"共 {len(APIS)} 个接口（详见 references/api.md）\n")
    for name, s in APIS.items():
        req = ", ".join(s["required"]) or "（无）"
        opt = ", ".join(s["optional"]) or "（无）"
        print(f"  {name:18s} {s['desc']}")
        print(f"  {'':18s} host={s['host']}  a={s['a']}  c={s['c']}  apiv={s['apiv']}"
              f"  auth={'Y' if s['auth'] else 'N'}")
        print(f"  {'':18s} 必填: {req} | 可选: {opt} | 返回: {', '.join(s['result'])}\n")
    print("附加通道：nodes（getIPList 行情节点发现，公开无认证）")
    print("板块历史：plate_history 走独立子域 apphis.kaipanla.com（Date 生效、无需 Token），见 api.md §9")
    print("当日实时：realtime（竞价涨停委买/市场雷达/尾盘抢筹，l2 域不等入库）、sentiment（情绪分时+阈值）")
    print("复盘加料：review --extra（再抓急跌/大面、涨跌统计、打板头、情绪标签汇总 4 个 his 接口）")
    print("复盘 6 类：index_data / market_capacity / market_sentiment / weight_perf / zhangfu_detail / zt_expression")
    print("涨停天梯：zt_tianti（GetZhangTingTianTi_W47 @ FuPanLa，his 域 w50，Date 生效、无需 Token）")
    print("盘面亮点：pmsl_pmld（GetPMSL_PMLD @ FuPanLa，his 域 w50，Date 生效、无需 Token，抓包 GET/实测 POST 等价）")
    print("          同走 his 子域、w44 + Token，一次抓齐用 `review --date YYYY-MM-DD --out <dir>`，见 api.md §10")
    print("TLS + Protobuf 通道（Cmd 3007 / 2103）仅登记知识、未实现，见 references/socket-protocol.md")
    print("版本基线：本配置 w40/w44（客户端 5.19/5.23）；历史接口 w50 / 6.5.30.0；2026-08-04 观测已到 w47 / 6.2.30.2\n")


def cmd_nodes(args):
    """行情节点发现：TLS 通道的 Node Resolver 第一步。

    默认裸调（历史行为，实测返回 errcode=-1/ipList=null）；加 --auth 按 2026-12-08 抓包
    带认证参数，实测返回 errcode=0 + 6 节点 + 完整域名清单。
    """
    c = _client(args)
    d = c.node_ips(authenticated=getattr(args, "auth", False))
    print(f"节点发现 {d['url']}")
    if d.get("errcode") is not None:
        print(f"  errcode={d['errcode']}  默认IP={d.get('default_ip') or '-'}")
    if d["nodes"]:
        for n in d["nodes"]:
            print("  " + n)
    else:
        print("  未解析出 IP，原始响应：")
        print("  " + d["raw"][:500].replace("\n", " "))
    eps = d.get("endpoints") or {}
    if eps:
        print("\n  域名清单：")
        for k, v in eps.items():
            print(f"    {k}: {v}")
    print(f"\n共 {len(d['nodes'])} 个 | {d['note']}")
    if args.out:
        _dump(d, args.out)


def cmd_fields(args):
    """打印中文字段对照表（人工核对底稿）。"""
    rows = field_rows(args.api)
    print(f"{'适用接口':22s} {'原键':22s} {'中文名':26s} {'单位':12s} 判定")
    print("-" * 108)
    for scope, key, cn, unit, flag in rows:
        print(f"  {scope:20s} {key:22s} {cn:26s} {unit:12s} {flag}")
    print(f"\n共 {len(rows)} 条 | 完整核对依据与待确认项见 references/field-audit.md")
    if args.out:
        _write_csv(args.out, [
            {"适用接口": s, "原键": k, "中文名": c, "单位": u, "判定": f}
            for s, k, c, u, f in rows
        ], args.encoding)


def cmd_detail(args):
    """个股龙虎榜完整详情：顶层字段 + 买卖席位明细（可指定历史日期）。"""
    c = _client(args)
    d = c.lhb_detail(args.stock, args.time)
    print(f"{d.get('Name')} | 上榜日期 {d.get('Time')} | 买入额 {d.get('BuyIn')} | "
          f"历史上榜 {len(d.get('OnTimeList') or [])} 次 | 明细 {len(d.get('List') or [])} 组")
    rows: List[Dict[str, Any]] = []
    for blk in (d.get("List") or []):
        for side, key in (("买入", "BuyList"), ("卖出", "SellList")):
            for s in (blk.get(key) or []):
                r = dict(s)
                r["方向"] = side
                r["上榜原因"] = blk.get("UpReason")
                r["买入合计"] = blk.get("BuyTotal")
                r["卖出合计"] = blk.get("SellTotal")
                rows.append(r)
    if args.cn:
        rows = rename_cn(rows, "seat")
    if args.out:
        _write_csv(args.out, rows, args.encoding)
    else:
        show = {cn_name("stock_lhb_dates", k): v for k, v in d.items()} if args.cn else d
        print(json.dumps(show, ensure_ascii=False, indent=2, default=str)[:4000])


def cmd_init(args):
    cfg = config_from_legacy(args.legacy)
    path = args.out or _default_config_path()
    missing = [k for k in ("device_id", "token") if not cfg.get(k)]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print(f"[OK] 配置已写入 {path}")
    print(f"     DeviceID = {cfg['device_id'][:8]}...{cfg['device_id'][-4:] if cfg['device_id'] else ''}")
    print(f"     Token    = {'已提取' if cfg['token'] else '未找到'}")
    print(f"     UserID   = {cfg.get('user_id') or '未找到'}")
    print(f"     VerSion  = {cfg['version']}（老接口 {cfg['version_legacy']}）")
    if missing:
        print("[WARN] 有凭据未提取到；请手动编辑配置，或设置环境变量 KPL_DEVICE_ID / KPL_TOKEN")
    print("[提示] kpl_config.json 含个人凭据，不要提交到公开仓库。")


def cmd_selftest(args):
    c = _client(args)
    cfg = c.cfg
    dom = "longhuvip.com（旧域回退）" if cfg.get("legacy_domain") else "kaipanla.com"
    print(f"DeviceID: {(cfg['device_id'] or '未配置')[:12]}...  Token: {'已配置' if cfg['token'] else '未配置'}")
    print(f"主域: {dom} | hq={cfg['hosts']['hq'].split('/')[2]}")
    checks = [
        ("plate_info", dict(PlateID="801001")),
        ("plate_pankou", dict(StockID="801001")),
        ("lhb_list", dict()),
        # 2026-12-05 抓包命中的板块历史：独立域名、无需 Token。用一个固定历史交易日探测，
        # 避免用「今天」（盘中/未收盘/周末会返回 1020）。
        ("plate_history", dict(PlateID="801584", Date="2026-12-01")),
        # 2026-12-05 整合的 6 个 HisHomeDingPan 系列（原 D:/QClaw/stock/fetch_*.py）
        ("index_data",      dict(Day="2026-12-04")),
        ("market_capacity", dict(Date="2026-12-04")),
        ("market_sentiment",dict(st="5")),
        ("weight_perf",     dict(Day="2026-12-04")),
        ("zhangfu_detail",  dict(Day="2026-12-04")),
        ("zt_expression",   dict(Day="2026-12-04")),
        # 2026-12-05 用户抓包命中：涨停天梯（controller FuPanLa，w50，Date 真回溯）
        ("zt_tianti",       dict(Date="2026-12-03")),
        ("pmsl_pmld",       dict(Date="2026-12-03")),
        # 2026-12-06 用户抓包命中：平均股价分时（免 Token，仅当日，无日期参数）
        ("zs_trend",        dict()),
        # 2026-12-06 用户抓包命中：指数K线（免 Token，Type=d 日K，历史序列）
        ("zs_kline",        dict(Type="d", st="5")),
    ]
    ok = 0
    for api, kw in checks:
        try:
            d = c.call(api, **kw)
            keys = APIS[api]["result"]
            hit = [k for k in keys if d.get(k) not in (None, "", [])]
            print(f"[OK]   {api:16s} 响应字段 {hit or '空'}  长度={len(json.dumps(d, ensure_ascii=False))}")
            ok += 1
        except KPLApiError as e:
            print(f"[FAIL] {api:16s} {e}")
    print(f"\n结果 {ok}/{len(checks)} 通过。")
    if ok == len(checks):
        print("HTTP 侧 w40/w44 仍正常（2026-12-03 实测 9/9 通过，返回当日快照）。")
        print(f"当前走 {dom}；2026-12-05 已默认全量切到 kaipanla.com（8/8 接口新旧域逐字节等价），"
              f"排障可加 --legacy-domain 回退。")
        print("板块历史 plate_history 走独立子域 apphis.kaipanla.com（Date 生效、无需 Token）。")
        print("复盘 6 类接口（HisHomeDingPan 系列）2026-12-05 实测 6/6 可用、Day/Date 回溯 5/5 生效。")
        print("涨停天梯 zt_tianti（FuPanLa/w50）2026-12-05 实测可用、Date 回溯 3 日互异、无需 Token。")
        print("盘面亮点 pmsl_pmld（FuPanLa/w50）2026-12-05 实测 GET/POST 等价、Date 回溯 3 日互异、无需 Token。")
        print("w47 是并行的实时通道，不是替代品；两套分工见 references/field-audit.md §1。")
    else:
        print("排障顺序见 references/api.md §6；注意 GetNewOneStockInfo 的 Time 参数可回溯历史，")
        print("plate_history 的 Date 在 apphis 域生效，而主行情 plate_info 的 Date、lhb_list 的 index/st 服务端一律忽略。")
    return 0 if ok else 1


def cmd_call(args):
    c = _client(args)
    kw = {}
    for pair in args.param or []:
        if "=" not in pair:
            raise KPLApiError(f"参数格式应为 KEY=VALUE：{pair}")
        k, v = pair.split("=", 1)
        kw[k] = v
    if args.plate:
        kw.setdefault("PlateID", args.plate)
        kw.setdefault("StockID", args.plate)
    if args.stock:
        kw["StockID"] = args.stock
    if args.date:
        # 老接口用 Date、HisHomeDingPan 系列用 Day；两个都填，由 APIS 的 allowed 列表各取所需
        kw["Date"] = args.date
        kw["Day"] = args.date
    d = c.call(args.api, **kw)
    _dump(d, args.out)


def cmd_daily(args):
    """批量抓板块全景 + 盘口，拼成每日 CSV（对齐 kplmrg.download_daily 的输出）。"""
    c = _client(args)
    enc = args.encoding
    plates, list_enc = _read_plate_list(args.list)
    print(f"板块清单 {len(plates)} 个（源文件编码 {list_enc}）| "
          f"限速 {c.cfg['sleep']}s/次 | 输出编码 {enc}")

    rows: List[Dict[str, Any]] = []
    date_str = args.date or ""
    for i, p in enumerate(plates, 1):
        pid = str(p.get("板块") or p.get("PlateID") or "").strip()
        name = str(p.get("题材") or "").strip()
        if not pid:
            continue
        try:
            d, info_rows = c.plate_info_rows(pid, date=args.date or None)
            if d and not date_str:
                date_str = d
            if not info_rows:
                print(f"[{i}/{len(plates)}] {pid} {name} 全景为空，跳过")
                continue
            row = dict(info_rows[0])
            try:
                row.update(c.plate_pankou_row(pid))
            except KPLApiError as e:
                print(f"[{i}/{len(plates)}] {pid} 盘口失败（不阻断）：{e}")
            row["板块"] = pid
            row["题材"] = name
            rows.append(row)
            print(f"[{i}/{len(plates)}] {pid} {name} 强度={row.get('强度')} 成交额={row.get('成交额')}")
        except KPLApiError as e:
            print(f"[{i}/{len(plates)}] {pid} {name} 失败：{e}")
        if args.limit and len(rows) >= args.limit:
            print(f"已达 --limit {args.limit}，提前结束")
            break

    tag = (date_str or time.strftime("%Y-%m-%d")).replace("-", "")
    out = os.path.join(args.out, f"{tag}.csv")
    if os.path.exists(out) and not args.force:
        print(f"[SKIP] 目标文件已存在：{out}（加 --force 覆盖）")
        return
    if args.cn:
        rows = rename_cn(rows, ["plate_info", "plate_pankou"])
    _write_csv(out, rows, enc)


def cmd_lhb(args):
    c = _client(args)
    date_str, items, meta = c.lhb_list()
    print(f"龙虎榜 {date_str} 共 {len(items)} 只（服务端 Total={meta.get('总数')}；index/st 实测无效，一次返回全量）")
    codes: List[str] = []
    for it in items:
        if isinstance(it, dict) and it.get("ID"):
            code = add_exchange_suffix(str(it["ID"]))
            it["ID"] = code
            codes.append(code)
    if args.cn:
        items = rename_cn(items, "lhb_list.list")
    _write_csv(os.path.join(args.out, f"{date_str or time.strftime('%Y%m%d')}.csv"), items, args.encoding)
    if args.with_dates:
        out2 = os.path.join(args.out, "stock_lhb_dates")
        for code in (codes[: args.date_limit] if args.date_limit else codes):
            try:
                dates = c.lhb_dates(code)
                _write_csv(os.path.join(out2, f"{code}.csv"), [{"trade_data": d} for d in dates], args.encoding)
            except KPLApiError as e:
                print(f"[WARN] {code} 上榜日期失败：{e}")


def cmd_plates(args):
    c = _client(args)
    codes = [x.strip() for x in args.codes.split(",") if x.strip()]
    rows: List[Dict[str, Any]] = []
    for i, code in enumerate(codes, 1):
        try:
            for r in c.stock_plate_rows(code):
                r = dict(r)
                r["ts_code"] = add_exchange_suffix(code)
                rows.append(r)
            print(f"[{i}/{len(codes)}] {code} OK")
        except KPLApiError as e:
            print(f"[{i}/{len(codes)}] {code} 失败：{e}")
    if args.cn:
        rows = rename_cn(rows, "stock_plates")
    _write_csv(args.out, rows, args.encoding)


def _history_dates(args) -> List[str]:
    """--date / --dates / --from..--to 三种写法归一成日期列表。"""
    out: List[str] = []
    if args.dates:
        out += [x.strip() for x in args.dates.split(",") if x.strip()]
    if args.date:
        out.append(args.date.strip())
    if args.date_from:
        end = args.date_to or _date.today().isoformat()
        d, e = _date.fromisoformat(args.date_from), _date.fromisoformat(end)
        step = _td(days=1)
        cur = d
        while cur <= e:
            if not args.skip_weekend or cur.weekday() < 5:
                out.append(cur.isoformat())
            cur += step
    # 去重保序
    seen = set()
    return [x for x in out if not (x in seen or seen.add(x))]


def _zstrend_grade(pct: float) -> str:
    """涨跌幅分档（2026-12-06 用户拍板）：<1% 小涨 / 1~3% 大涨 / >3% 暴涨；跌幅对称。"""
    a = abs(pct)
    word = "涨" if pct >= 0 else "跌"
    if a < 1:
        return f"小{word}"
    if a <= 3:
        return f"大{word}"
    return f"暴{word}"


def cmd_avgprice(args):
    """平均股价（SH880003）当日分时：+ 涨跌幅分档 + 最高/昨收，落盘 CSV。

    ⚠️ GetZsTrend 服务端忽略一切日期参数、只能取最近交易日当日分时，
    不支持 --date 回溯；传 --date 时明确提示并把请求日与返回日都打出来供核对。
    """
    c = _client(args)
    kw = {"StockID": args.stock} if args.stock else {}
    d = c.call("zs_trend", **kw)
    if d.get("errcode") not in (0, "0", None):
        raise KPLApiError(f"zs_trend 返回 errcode={d.get('errcode')}，可能非交易时段或接口改版")

    code = d.get("code", "SH880003")
    day = str(d.get("day") or "")
    pre = float(d.get("preclose_px") or 0)
    last = float(d.get("lprice") or 0)
    high = float(d.get("hprice") or 0)
    pct = (last - pre) / pre * 100 if pre else 0.0
    trend = d.get("trend") or []

    # --date 核对：接口不认日期，返回的一定是最近交易日；若与用户指定日不符则明确提示
    if args.date:
        want = args.date.replace("-", "")
        if day and day != want:
            print(f"[提示] 本接口不支持指定日期：请求 {want}，但服务端只返回最近交易日 {day} 的分时。"
                  f"如需历史日K请另抓历史接口。")

    day_fmt = f"{day[:4]}-{day[4:6]}-{day[6:]}" if len(day) == 8 else day
    print(f"平均股价 {code} | 数据日 {day_fmt} | 昨收 {pre:.2f} 收盘 {last:.2f} 最高 {high:.2f} "
          f"| 涨跌幅 {pct:+.2f}% → {_zstrend_grade(pct)} | 分时 {len(trend)} 点")

    if args.out:
        rows: List[Dict[str, Any]] = []
        for pt in trend:
            rows.append({
                "指数代码": code, "数据日期": day_fmt,
                "时间": pt[0], "分钟价": pt[1], "均价": pt[2],
                "分钟成交量": pt[3], "标识": pt[4],
            })
        rows = rename_cn(rows, "zs_trend")
        _write_csv(args.out, rows, args.encoding)
    elif not args.out:
        print("（加 --out <csv> 落盘分时明细）")


INDEX_IDS = [
    ("SH000001", "上证指数"),
    ("SZ399001", "深证成指"),
    ("SZ399006", "创业板指"),
    ("SH000688", "科创50"),
]


def cmd_indices(args):
    """四大指数当日涨跌幅：zs_kline 换 StockID 直取，免等 index_data 盘后入库。

    review 的 index_data(GetZsReal/StockL2History) 收盘后常延迟 1~3h 才入库（errcode=1020），
    而 zs_kline 主域当日K线已就绪；y[i]=[开,收,高,低]，用第 2 位收盘价算
    (收-前收)/前收×100。2026-12-07 实测四大指数均有 12-07 数据。
    """
    c = _client(args)
    target = args.date.replace("-", "")
    rows = []
    for sid, name in INDEX_IDS:
        d = c.call("zs_kline", StockID=sid, Type="d", st=args.st)
        xs = [str(x) for x in (d.get("x") or [])]
        ys = d.get("y") or []
        base = {"指数": name, "代码": sid, "日期": args.date}
        if target not in xs:
            rows.append(dict(base, 收盘="", 前收="", **{"涨跌幅%": ""}, 状态="当日数据缺失"))
            continue
        i = xs.index(target)
        if i < 1 or len(ys) <= i or not isinstance(ys[i], (list, tuple)) or len(ys[i]) < 2:
            rows.append(dict(base, 收盘="", 前收="", **{"涨跌幅%": ""}, 状态="无前收"))
            continue
        prev, cur = float(ys[i - 1][1]), float(ys[i][1])
        pct = (cur - prev) / prev * 100 if prev else 0.0
        rows.append(dict(base, 收盘=round(cur, 2), 前收=round(prev, 2),
                         **{"涨跌幅%": round(pct, 2)}, 状态="OK"))

    print(f"四大指数涨跌幅 | {args.date}（zs_kline 直取，index_data 未入库时的兜底）")
    for r in rows:
        pct = r["涨跌幅%"]
        shown = f"{pct:+.2f}" if isinstance(pct, (int, float)) else "—"
        print(f"  {r['指数']:<8} 收 {str(r['收盘']):>10}  {shown:>7}%  {r['状态']}")
    ok = [r for r in rows if r["状态"] == "OK"]
    if ok:
        up = max(ok, key=lambda r: r["涨跌幅%"])
        dn = min(ok, key=lambda r: r["涨跌幅%"])
        print(f"  领涨 {up['指数']} {up['涨跌幅%']:+.2f}% | 领跌 {dn['指数']} {dn['涨跌幅%']:+.2f}%")
    if args.out:
        _write_csv(args.out, rows, args.encoding)
    return rows


def cmd_kline(args):
    """指数K线（GetZhiShuKLine，默认平均股价 SH880003 日K）：历史序列，可指定日期定位。

    涨跌幅 = (收-前收)/前收×100，分档 <1% 小涨 / 1~3% 大涨 / >3% 暴涨（跌幅对称）；
    量能分档 = 成交额环比 >20% 放量 / >50% 放巨量（与复盘 skill 阈值一致）。
    MA10 = 最近10根收盘价均值（含当日）；收盘 > MA10 = 多头环境、< = 空头环境（2026-12-06 用户指定）。
    择时打分（用户规格 tdx_average_price_bull_bear_v1，AMOUNT=bal）：量能分(满65)=D5>D20+30 / D20上行+25 / 额>D20+10；
    价格分(满35)=C>MA10+10 / MA10上行+15 / C>昨收+10。打分各项用严格 >（得5的倍数）、状态档位用 >=：
    total>=75 多头档 / >=51 转势档 / <=50 空头档；display=多头档且没跌→多(2)、多头档但跌→转(1)、转势档→转(1)、空头档→空(0)。
    用户三态「多/转/空」与官方 display_signal 一致（早期误写成红点/黄点/无点，2026-12-07 用户指出后改正）；官方历史3604天回归零误差。MA20 需 ≥20 根数据，不足则分数不全。
    复盘只呈现真实结果（涨跌幅/量能/MA10环境/择时状态），不含次日预测；预测归盘后推演模块。
    --date 只做「从序列里定位该日」并用该日相对前一日计算，不是给服务端传日期。
    """
    c = _client(args)
    kw = {"Type": args.type, "st": args.st}
    if args.stock:
        kw["StockID"] = args.stock
    d = c.call("zs_kline", **kw)
    if d.get("errcode") not in (0, "0", None):
        raise KPLApiError(f"zs_kline 返回 errcode={d.get('errcode')}，可能非交易时段或接口改版")

    xs = d.get("x") or []
    ys = d.get("y") or []
    vols = d.get("vol") or []
    bals = d.get("bal") or []
    if not xs or not ys:
        raise KPLApiError("zs_kline 返回空序列")

    code = args.stock or "SH880003"
    period = args.type

    closes = [y[1] for y in ys]  # 收盘序列，供 MA10 / REF(C,1) 使用

    def _ma(seq, i, n):
        """以 i 结尾的 n 周期算术均值；数据不足返回 None（对齐通达信 MA 未定义期）"""
        if i < n - 1 or i >= len(seq):
            return None
        return sum(seq[i - n + 1:i + 1]) / n

    def bar(i):
        o, cl, hi, lo = ys[i][:4]
        prev_close = closes[i - 1] if i > 0 else None
        pct = (cl - prev_close) / prev_close * 100 if prev_close else 0.0
        prev_bal = bals[i - 1] if 0 < i < len(bals) and bals[i - 1] else 0
        bal_chg = (bals[i] - prev_bal) / prev_bal * 100 if prev_bal else 0.0
        if bal_chg > 50:
            volg = "放巨量"
        elif bal_chg > 20:
            volg = "放量"
        elif bal_chg < -20:
            volg = "缩量"
        else:
            volg = "平量"
        # MA10 = 最近 10 根收盘价算术平均（含当日）；数据不足 10 根则不算
        ma10 = _ma(closes, i, 10)
        if ma10 is None:
            env = "数据不足"
        elif cl > ma10:
            env = "多头环境"
        elif cl < ma10:
            env = "空头环境"
        else:
            env = "持平"
        dev = round((cl - ma10) / ma10 * 100, 2) if ma10 else None

        # === 择时打分（用户通达信公式，2026-12-06 搬入；AMOUNT=bal 全市场成交额）===
        # 量能分(满65)：D5=MA(AMOUNT,5) / D20=MA(AMOUNT,20)
        d5, d20 = _ma(bals, i, 5), _ma(bals, i, 20)
        prev_d20 = _ma(bals, i - 1, 20)
        amount = bals[i] if i < len(bals) else None
        score_vol = 0
        if d5 is not None and d20 is not None and d5 > d20:
            score_vol += 30
        if d20 is not None and prev_d20 is not None and d20 > prev_d20:
            score_vol += 25
        if amount is not None and d20 is not None and amount > d20:
            score_vol += 10
        # 价格分(满35)：C>MA10 +10 / MA10上行 +15 / C>昨收 +10
        prev_m10 = _ma(closes, i - 1, 10)
        score_px = 0
        if ma10 is not None and cl > ma10:
            score_px += 10
        if ma10 is not None and prev_m10 is not None and ma10 > prev_m10:
            score_px += 15
        if prev_close is not None and cl > prev_close:
            score_px += 10
        total = score_vol + score_px
        no_drop = prev_close is not None and cl >= prev_close  # 没跌 := C>=REF(C,1)
        # 用户三态（tdx_average_price_bull_bear_v1，与官方 display_signal 对齐）：
        #   raw 档（判定用 >=）：total>=75 多头档 / >=51 转势档 / <=50 空头档；
        #   display：多头档且没跌=多(2)，多头档但当日跌=转(1)，转势档=转(1)，空头档=空(0)。
        #   打分各项用严格 >（得5的倍数），状态档位用 >=。官方历史3604天回归零误差。
        #   12-04 总分90(多头档)但跌4% → 转；12-03 总分75(多头档)且没跌 → 多。
        if total >= 75 and no_drop:
            state, state_cn = 2, "多（多头强势）"
        elif total >= 51:  # 含多头档下跌、转势档，都归「转」
            state, state_cn = 1, "转（转势）"
        else:
            state, state_cn = 0, "空（空头弱势）"
        timing_ok = d20 is not None  # MA20 可得才算完整（否则分数不全）

        return {
            "指数代码": code, "周期": period, "日期": xs[i],
            "开盘": o, "收盘": cl, "最高": hi, "最低": lo,
            "涨跌幅": round(pct, 2), "MA10": round(ma10, 3) if ma10 is not None else None,
            "MA10偏离": dev, "均线环境": env,
            "成交量": vols[i] if i < len(vols) else None,
            "成交额": amount,
            "成交额变化率": round(bal_chg, 2), "量能档位": volg,
            "量能分": score_vol, "价格分": score_px, "择时总分": total,
            "择时状态": state, "择时描述": state_cn if timing_ok else "数据不足(<20根)",
        }

    rows = [bar(i) for i in range(len(xs))]
    if args.date:
        want = args.date.replace("-", "")
        hit = [i for i, x in enumerate(xs) if str(x).startswith(want)]
        if not hit:
            print(f"[未找到] 序列 {xs[0]}~{xs[-1]} 内无 {want}（st={args.st} 可能不够，加大 --st 再试）")
        else:
            for i in hit:
                r = rows[i]
                dev_s = f"{r['MA10偏离']:+.2f}%" if r['MA10偏离'] is not None else "n/a"
                print(f"{r['日期']} | 开{r['开盘']} 收{r['收盘']} 高{r['最高']} 低{r['最低']} "
                      f"| 涨跌幅 {r['涨跌幅']:+.2f}% → {_zstrend_grade(r['涨跌幅'])} "
                      f"| MA10 {r['MA10']} ({dev_s}) → {r['均线环境']} "
                      f"| 成交额 {r['成交额']/1e8:.0f}亿 ({r['成交额变化率']:+.1f}%) → {r['量能档位']} "
                      f"| 择时 量能{r['量能分']}+价格{r['价格分']}={r['择时总分']} → {r['择时描述']}")
    else:
        last = rows[-1]
        dev_s = f"{last['MA10偏离']:+.2f}%" if last['MA10偏离'] is not None else "n/a"
        print(f"{code} {period}K | 共 {len(xs)} 根 {xs[0]}~{xs[-1]} | 最新 {last['日期']} "
              f"收{last['收盘']} 涨跌幅 {last['涨跌幅']:+.2f}% → {_zstrend_grade(last['涨跌幅'])} "
              f"| MA10 {last['MA10']} ({dev_s}) → {last['均线环境']} "
              f"| 成交额 {last['成交额']/1e8:.0f}亿 ({last['成交额变化率']:+.1f}%) → {last['量能档位']} "
              f"| 择时 量能{last['量能分']}+价格{last['价格分']}={last['择时总分']} → {last['择时描述']}")

    if args.out:
        _write_csv(args.out, rename_cn(rows, "zs_kline"), args.encoding)


# ============================================================================
# 板块情绪分析（2026-12-06 新增）：按 ima「情绪周期」知识库判定情绪状态 + 周期阶段
# 数据源全来自开盘啦：zt_expression / zt_tianti / plate_history(强度) / 801900(昨涨停表现) / zs_kline(量能)
# ima 参考：01-什么是情绪周期 / 02-如何判定周期阶段 / 03-如何判定情绪状态
# ============================================================================

def _emotion_fetch_day(c: KPLClient, dt: str, top_n: int) -> Dict[str, Any]:
    """取单个交易日的情绪原料：涨停结构/梯队/题材强度/量能。"""
    # 涨停表现：一板/二板/三板/高度板家数、晋级率、炸板率、昨涨停表现
    e = c.call("zt_expression", Day=dt)
    info = e.get("info") or []
    b1, b2, b3, bh = (info[i] if i < len(info) else 0 for i in range(4))
    promo = info[4] if len(info) > 4 else None       # 连板晋级率(%)
    promo2 = info[5] if len(info) > 5 else None
    promo3 = info[6] if len(info) > 6 else None
    broken = info[7] if len(info) > 7 else None      # 炸板率(%)
    yzt_perf = info[8] if len(info) > 8 else None    # 昨日涨停今表现(%) = 801900.List[4]

    # 涨停天梯：连板高度（个股字段[2]）+ 题材榜候选
    t = c.call("zt_tianti", Date=dt)
    boards = []
    for grp in (t.get("StockList") or []):
        for s in grp:
            if isinstance(s, list) and len(s) > 2 and isinstance(s[2], int):
                boards.append(s[2])
    height = max(boards) if boards else 0
    zs = t.get("ZhuShuList") or []  # [[代码,名,涨停数,额,股票串], ...]

    # 候选题材取涨停数前 top_n，逐个用 plate_history 取当日真实强度值
    themes = []
    for z in zs[:top_n]:
        pid, name, zt_cnt = z[0], z[1], z[2]
        try:
            h = c.call("plate_history", PlateID=pid, Date=dt)
            lst = h.get("List") or []
            rank = lst[0] if len(lst) > 0 else "--"
            strength = lst[1] if len(lst) > 1 else None
        except KPLApiError:
            rank, strength = "--", None
        themes.append({"代码": pid, "题材": name, "涨停数": zt_cnt,
                       "强度排名": rank, "强度值": strength})
    # 按开盘啦强度值降序排，取最强题材（强度缺失的排末尾）
    themes_sorted = sorted(themes, key=lambda x: (x["强度值"] is not None, x["强度值"] or 0), reverse=True)
    strongest = themes_sorted[0] if themes_sorted else None

    return {
        "日期": dt, "涨停总数": b1 + b2 + b3 + bh,
        "一板": b1, "二板": b2, "三板": b3, "高度板": bh,
        "连板高度": height, "晋级率": promo, "二板晋级率": promo2, "三板晋级率": promo3,
        "炸板率": broken, "昨涨停表现": yzt_perf,
        "最强题材": strongest["题材"] if strongest else None,
        "最强题材强度": strongest["强度值"] if strongest else None,
        "最强题材涨停数": strongest["涨停数"] if strongest else None,
        "题材榜": themes_sorted,
    }


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _classify_emotion(m: Dict[str, Any], prev: Dict[str, Any] = None) -> Dict[str, Any]:
    """按 ima「03-如何判定情绪状态」量化：五态各列命中条件，取命中最多者。"""
    lim = m["涨停总数"]; h = m["连板高度"]
    yzt = m["昨涨停表现"]; brk = m["炸板率"]; pro = m["晋级率"]
    pyzt = prev.get("昨涨停表现") if prev else None
    ppro = prev.get("晋级率") if prev else None
    plim = prev.get("涨停总数") if prev else None

    hits = {}
    # 冰点：涨停<20 / 高度≤2 / 昨涨停<0 / 炸板>50 / 晋级<10
    hits["冰点"] = [("涨停<20", _num(lim) and lim < 20), ("高度≤2", _num(h) and h <= 2),
                ("昨涨停<0%", _num(yzt) and yzt < 0), ("炸板>50%", _num(brk) and brk > 50),
                ("晋级<10%", _num(pro) and pro < 10)]
    # 分歧：炸板30-50 / 昨涨停0~2 / 晋级率中低(10-30) / 涨停较昨减少
    hits["分歧"] = [("炸板30-50%", _num(brk) and 30 <= brk <= 50),
                ("昨涨停0~2%", _num(yzt) and 0 <= yzt < 2),
                ("晋级10-30%", _num(pro) and 10 <= pro < 30),
                ("涨停较昨减少", _num(lim) and _num(plim) and lim < plim)]
    # 修复：昨涨停>2回升 / 晋级率较昨提高 / 炸板<30 / 涨停较昨增加
    hits["修复"] = [("昨涨停>2%", _num(yzt) and yzt > 2),
                ("昨涨停较昨回升", _num(yzt) and _num(pyzt) and yzt > pyzt),
                ("晋级较昨提高", _num(pro) and _num(ppro) and pro > ppro),
                ("炸板<30%", _num(brk) and brk < 30),
                ("涨停较昨增加", _num(lim) and _num(plim) and lim > plim)]
    # 高潮：单板块涨停≥20或市场≥50 / 晋级>70 / 炸板<10 / 昨涨停>4 / 高度≥5
    hits["高潮"] = [("市场涨停≥50", _num(lim) and lim >= 50),
                ("晋级>70%", _num(pro) and pro > 70),
                ("炸板<10%", _num(brk) and brk < 10),
                ("昨涨停>4%", _num(yzt) and yzt > 4),
                ("高度≥5", _num(h) and h >= 5)]
    # 分化：涨停较昨减少 / 炸板升至20-40 / 昨涨停仍正但晋级回落
    hits["分化"] = [("涨停较昨减少", _num(lim) and _num(plim) and lim < plim),
                ("炸板20-40%", _num(brk) and 20 <= brk <= 40),
                ("昨涨停>0", _num(yzt) and yzt > 0),
                ("晋级较昨回落", _num(pro) and _num(ppro) and pro < ppro),
                ("高度较昨下降", _num(h) and prev and _num(prev.get("连板高度")) and h < prev["连板高度"])]

    scored = [(k, sum(1 for _, ok in v if ok), [n for n, ok in v if ok]) for k, v in hits.items()]
    scored.sort(key=lambda x: x[1], reverse=True)
    best = scored[0]
    # 每条标准都要求"满足2条以上"；不足2条标「混沌/不明」
    state = best[0] if best[1] >= 2 else "不明(不足2条)"
    return {"情绪状态": state, "命中数": best[1], "命中依据": best[2],
            "各态得分": {k: v for k, v, _ in scored}}


def _classify_phase(days: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按 ima「02-如何判定周期阶段」：取最近一日为主，结合序列趋势。"""
    if not days:
        return {"周期阶段": "数据不足", "依据": []}
    last = days[-1]
    h, lim = last["连板高度"], last["涨停总数"]
    yzt, pro, brk = last["昨涨停表现"], last["晋级率"], last["炸板率"]
    ev = []
    # 退潮：晋级骤降<20 / 炸板>45 / 昨涨停大幅为负 / 高度断崖
    retreat = (_num(pro) and pro < 20) + (_num(brk) and brk > 45) + (_num(yzt) and yzt < -3)
    if retreat >= 2:
        return {"周期阶段": "退潮期", "依据": [n for n, ok in [
            ("晋级<20%", _num(pro) and pro < 20), ("炸板>45%", _num(brk) and brk > 45),
            ("昨涨停<-3%", _num(yzt) and yzt < -3)] if ok]}
    # 主升：高度≥5 / 涨停≥50 / 晋级>50 / 昨涨停>3 / 炸板<20
    rise = (_num(h) and h >= 5) + (_num(lim) and lim >= 50) + (_num(pro) and pro > 50) + \
           (_num(yzt) and yzt > 3) + (_num(brk) and brk < 20)
    if rise >= 3:
        ev = [n for n, ok in [("高度≥5", _num(h) and h >= 5), ("涨停≥50", _num(lim) and lim >= 50),
              ("晋级>50%", _num(pro) and pro > 50), ("昨涨停>3%", _num(yzt) and yzt > 3),
              ("炸板<20%", _num(brk) and brk < 20)] if ok]
        return {"周期阶段": "主升期", "依据": ev}
    # 启动：高度≥4 + 板块效应(最强题材涨停≥5) + 昨日涨停表现为正
    strongest_cnt = last.get("最强题材涨停数")
    if _num(h) and h >= 4 and _num(strongest_cnt) and strongest_cnt >= 5:
        ev = [f"高度{h}达4+", f"最强题材{last.get('最强题材')}{strongest_cnt}家(≥5)"]
        if _num(yzt) and yzt > 0:
            ev.append(f"昨涨停{yzt:+.2f}%为正")
        return {"周期阶段": "启动期", "依据": ev}
    # 混沌：高度≤3 且无强板块效应
    ev = [f"高度{ h }", f"涨停{lim}家", f"最强题材{last.get('最强题材')}({strongest_cnt}家)"]
    return {"周期阶段": "混沌期", "依据": ev}


def cmd_emotion(args):
    """板块情绪分析（ima 情绪周期框架）：最近 N 天每天的最强题材(按开盘啦强度值) + 情绪状态 + 周期阶段。

    数据源全来自开盘啦：
      - zt_expression：涨停结构/晋级率/炸板率/昨日涨停表现(info[8])
      - zt_tianti：连板高度(个股连板数) + 候选题材榜
      - plate_history：候选题材当日真实强度值(List[1])，按强度取最强题材
      - 801900 List[4] 已验证 == zt_expression.info[8]（昨日涨停表现，同花顺883900等价）
    情绪状态按 ima「满足2条以上」打分判定，输出命中依据；周期阶段按 02 文档优先级判定。
    """
    c = _client(args)
    n = args.days
    # 用指数K线确定交易日序列 + 量能；取全历史（st=2000≈2020-01 至今），
    # 保证 --date 可回溯任意历史日；近5日均额需要目标日之前至少5根，全序列天然满足。
    kl = c.call("zs_kline", Type="d", st=2000)
    xs = [str(x) for x in (kl.get("x") or [])]
    bals = kl.get("bal") or []
    end = args.date.replace("-", "") if args.date else None
    if end:
        idxs = [i for i, x in enumerate(xs) if x == end]
        if not idxs:
            # 指定日非交易日（周末/节假日）→ 回退到该日之前最近的交易日，
            # 与「指定日期复盘」语义一致（指定周日自动落到周五）。
            prev = [i for i, x in enumerate(xs) if x < end]
            if not prev:
                raise KPLApiError(f"K线序列 {xs[0]}~{xs[-1]} 内无 {end} 及其之前的交易日")
            end_i = prev[-1]
            print(f"[提示] {args.date} 非交易日，自动回退到最近交易日 {xs[end_i]}")
        else:
            end_i = idxs[-1]
    else:
        end_i = len(xs) - 1
    start_i = max(0, end_i - n + 1)
    day_idxs = list(range(start_i, end_i + 1))

    print(f"板块情绪分析 | {n} 个交易日 {xs[start_i]}~{xs[end_i]} | 限速 {c.cfg['sleep']}s/次")
    days: List[Dict[str, Any]] = []
    for i in day_idxs:
        dt = xs[i]
        m = _emotion_fetch_day(c, dt, args.top)
        # 量能：当日成交额 vs 之前5日均额（不含当日）
        if i >= 5 and i < len(bals):
            m["成交额"] = bals[i]
            m["近5日均额"] = sum(bals[i - 5:i]) / 5
            m["量能比"] = round(bals[i] / m["近5日均额"], 3) if m["近5日均额"] else None
        else:
            m["成交额"] = m["近5日均额"] = m["量能比"] = None
        days.append(m)
        print(f"  {dt} OK 涨停{m['涨停总数']} 高度{m['连板高度']} 最强[{m['最强题材']}]"
              f"强度{m['最强题材强度']} 昨涨停{m['昨涨停表现']}")

    # 逐日判情绪状态（带前一日做跨日对比）
    for j, m in enumerate(days):
        em = _classify_emotion(m, days[j - 1] if j > 0 else None)
        m.update(em)
    phase = _classify_phase(days)

    print(f"\n{'='*72}")
    print(f"周期阶段（ima 框架）：{phase['周期阶段']}  |  依据：{', '.join(phase['依据'])}")
    print(f"{'='*72}")
    for m in days:
        vol = f"量比{m['量能比']}" if m['量能比'] is not None else "量比n/a"
        strg = m['最强题材强度']
        strg_s = f"{strg:,}" if _num(strg) else "n/a"
        print(f"{m['日期']} | 涨停{m['涨停总数']:>3} 高度{m['连板高度']} 晋级{m['晋级率']}% "
              f"炸板{m['炸板率']}% 昨涨停{m['昨涨停表现']}% {vol}")
        print(f"         最强题材 [{m['最强题材']}] 强度{strg_s}({m['最强题材涨停数']}家) | "
              f"情绪状态 {m['情绪状态']} (命中{m['命中数']}: {', '.join(m['命中依据'])})")

    rows_out = []
    for m in days:
        r = {k: v for k, v in m.items() if k != "题材榜"}
        r["周期阶段"] = phase["周期阶段"]
        rows_out.append(r)
    if args.out:
        _write_csv(args.out, rows_out, args.encoding)


def cmd_watch(args):
    """板块关注池分析：N天窗内强度>5000或涨停>=5筛选入选板块（只分析这些），
    裁剪到本轮启动日，并统计启动日→复盘日累计涨停家数（只用涨停天梯口径）。"""
    from sector_watch import run_watch
    cfg = {
        "date": args.date or _date.today().isoformat(),
        "days": args.days,
        "lookback": args.lookback,
        "strength_min": args.strength_min,
        "zt_min": args.zt_min,
        "refresh": getattr(args, "refresh", False),
        "out": args.out,
        "summary_out": args.summary_out,
        "stock_out": getattr(args, "stock_out", ""),
    }
    c = _client(args)
    run_watch(cfg, client=c, encoding=getattr(args, "encoding", "utf-8-sig") or "utf-8-sig")


def cmd_mainline(args):
    """主线判定（ima 两层漏斗：容量门槛+6项12分，≥9判主线），给出主线确认日。"""
    from mainline import run as run_mainline
    cfg = {
        "date": args.date or _date.today().isoformat(),
        "days": args.days,
        "lookback": args.lookback,
        "strength_min": args.strength_min,
        "zt_min": args.zt_min,
        "codes": [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None,
        "refresh": getattr(args, "refresh", False),
        "out": args.out,
        "end_out": getattr(args, "end_out", ""),
        "cap_ratio": getattr(args, "cap_ratio", 8.0),
        "cap_amt": getattr(args, "cap_amt", 300.0),
        "cap_leader": getattr(args, "cap_leader", 30.0),
        "no_cap": getattr(args, "no_cap", False),
    }
    c = _client(args)
    run_mainline(cfg, client=c, encoding=getattr(args, "encoding", "utf-8-sig") or "utf-8-sig")


def cmd_lineend(args):
    """主线健康度 & 结束点（ima《怎么判断主线结束》5项打分卡）：对已确认主线逐日回溯找终结日。"""
    from mainline import run_end as run_lineend
    cfg = {
        "date": args.date or _date.today().isoformat(),
        "days": args.days,
        "lookback": args.lookback,
        "strength_min": args.strength_min,
        "zt_min": args.zt_min,
        "codes": [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None,
        "refresh": getattr(args, "refresh", False),
        "end_out": args.end_out,
    }
    c = _client(args)
    run_lineend(cfg, client=c, encoding=getattr(args, "encoding", "utf-8-sig") or "utf-8-sig")


def cmd_lineage(args):
    """主线生命周期报告：对已终结主线输出确认→终结全过程+结束归因+可视化HTML。"""
    from lineage import run_lineage
    cfg = {
        "date": args.date or _date.today().isoformat(),
        "days": args.days,
        "lookback": args.lookback,
        "strength_min": args.strength_min,
        "zt_min": args.zt_min,
        "codes": [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None,
        "refresh": getattr(args, "refresh", False),
        "all": args.all,
        "out": getattr(args, "out", ""),
        "html": getattr(args, "html", ""),
    }
    c = _client(args)
    run_lineage(cfg, client=c, encoding=getattr(args, "encoding", "utf-8-sig") or "utf-8-sig")


def cmd_loss(args):
    """涨停池亏钱效应：上过涨停池的票后来杀跌/跌停了多少（ima 主线结束的中位股批量跌停信号）。"""
    from loss_effect import run_loss
    cfg = {
        "date": args.date or _date.today().isoformat(),
        "days": args.days,
        "lookback": args.lookback,
        "strength_min": args.strength_min,
        "zt_min": args.zt_min,
        "codes": [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None,
        "refresh": getattr(args, "refresh", False),
        "out": getattr(args, "out", ""),
        "summary_out": getattr(args, "summary_out", ""),
    }
    c = _client(args)
    run_loss(cfg, client=c, encoding=getattr(args, "encoding", "utf-8-sig") or "utf-8-sig")


def cmd_profit(args):
    """赚钱效应：ima 三层体系 + 综合打分卡（全市场/短线接力，逐日可回溯）。"""
    from profit import run as run_profit
    cfg = {
        "date": args.date or _date.today().isoformat(),
        "days": args.days,
        "refresh": getattr(args, "refresh", False),
        "out": getattr(args, "out", ""),
    }
    c = _client(args)
    run_profit(cfg, client=c, encoding=getattr(args, "encoding", "utf-8-sig") or "utf-8-sig")


def _sync_dist(c, day: str, encoding: str = "utf-8-sig") -> str:
    """每日数据同步附带：抓当日涨跌分布并留档，返回一行附注（失败不抛、只返回提示）。

    2026-12-14 用户定：7 档（涨 1-3/4-7/8-10 + 跌镜像 + 平盘）挂进每日同步。
    只在收盘播报（15:05~15:12）之后有数；盘中/开盘前跑会拿不到当日，属正常，附注说明即可。
    """
    skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    archive_dir = os.path.join(skill_root, "data", "mood_archive")
    try:
        os.makedirs(archive_dir, exist_ok=True)
        cached = os.path.join(archive_dir, "dist_%s.csv" % day.replace("-", ""))
        row = None
        if os.path.exists(cached):
            with open(cached, encoding=encoding) as f:
                got = list(csv.DictReader(f))
            if got and "日期" in got[0]:          # 中文表头旧档不可回算，直接重抓
                row = c.fill_dist_fold(got[0])
        if row is None:
            row = c.mood_dist_row(day)
            _write_csv(cached, [row], encoding)
        return ("涨跌分布(开盘啦7档) 涨1-3 %s / 涨4-7 %s / 涨8-10 %s ｜ "
                "跌1-3 %s / 跌4-7 %s / 跌8-10 %s ｜ 平盘 %s（涨停%s/跌停%s）"
                % (row.get("涨1-3档"), row.get("涨4-7档"), row.get("涨8-10档"),
                   row.get("跌1-3档"), row.get("跌4-7档"), row.get("跌8-10档"),
                   row.get("平盘档"), row.get("涨停家数"), row.get("跌停家数")))
    except Exception as exc:                           # noqa: BLE001
        msg = str(exc)
        if "未找到" in msg or "首屏无收盘播报" in msg:
            return "涨跌分布(开盘啦7档)：当日收盘播报尚未生成（15:05 后才会有），本次跳过"
        return "涨跌分布(开盘啦7档)：抓取失败 - %s（不影响板块同步）" % msg.splitlines()[0][:90]


def cmd_sync(args):
    """数据同步：板块分析(watch)结果 → 通达信自定义板块（成分股按入库以来涨幅降序）。

    2026-12-14 起附带抓当日涨跌分布 7 档并留档（`--no-dist` 可跳过）。
    """
    from sync_tdx import main as sync_main
    # 直接透传参数给 sync_tdx 的 argparse
    day = args.date or _date.today().isoformat()
    argv = ["--date", day,
            "--summary", args.summary, "--stocks", args.stocks]
    if getattr(args, "apply", False):
        argv.append("--apply")
    if getattr(args, "auto", False):
        argv.append("--auto")
    if getattr(args, "out", None):
        argv += ["--out", args.out]
    if getattr(args, "detail_out", None):
        argv += ["--detail-out", args.detail_out]
    try:
        sync_main(argv=argv)
    finally:
        # 涨跌分布不依赖板块同步成不成功，放在 finally 里保证每次都留档
        if not getattr(args, "no_dist", False):
            print("[附注] " + _sync_dist(_client(args), day,
                                        getattr(args, "encoding", None) or "utf-8-sig"))


def cmd_history(args):
    """抓板块历史全景/强度（apphis 历史域名，Date 生效）。

    2026-12-05 用户抓包命中：a/c 与当日接口相同，但走独立子域 apphis.kaipanla.com
    时 Date 参数真正生效，可取任意交易日快照；无需 Token。
    非交易日/未来/超出该板块历史范围返回 errcode=1020 或空 List，自动跳过。
    """
    c = _client(args)
    plates = [x.strip() for x in args.plate.split(",") if x.strip()]
    dates = _history_dates(args)
    if not plates or not dates:
        raise KPLApiError("history 需要 --plate，以及 --date/--dates/--from 之一")
    if len(dates) > 200:
        raise KPLApiError(f"一次最多 200 个日期，当前 {len(dates)} 个，请分段")

    print(f"板块 {len(plates)} 个 × 日期 {len(dates)} 天 = {len(plates)*len(dates)} 次请求"
          f" | 限速 {c.cfg['sleep']}s/次"
          + (f" | 盘中区间 {args.rstart}~{args.rend}" if args.rstart else ""))
    rows: List[Dict[str, Any]] = []
    skipped: List[str] = []
    for pid in plates:
        for dt in dates:
            try:
                d, info_rows, meta = c.plate_history_rows(
                    pid, dt, rstart=args.rstart or "", rend=args.rend or "")
                if not info_rows:
                    skipped.append(f"{pid}@{dt}(空)")
                    continue
                for r in info_rows:
                    r = dict(r)
                    r["板块"] = pid
                    rows.append(r)
                print(f"  {pid} {d} 强度={info_rows[0].get('强度')} "
                      f"成交额={info_rows[0].get('成交额')} 最早可用={meta.get('最早可用日')}")
            except KPLApiError as e:
                # 1020 = 非交易日/未来/无数据；其余失败也记录跳过，不阻断整批
                skipped.append(f"{pid}@{dt}")
                print(f"  {pid} {dt} 跳过：{str(e)[:70]}")
    if skipped:
        print(f"[跳过 {len(skipped)} 个] 非交易日/无数据/超范围：{', '.join(skipped[:12])}"
              + (" ..." if len(skipped) > 12 else ""))
    if args.cn:
        rows = rename_cn(rows, "plate_history")
    _write_csv(args.out, rows, args.encoding)


def _merge_csv(path: str, rows: List[Dict[str, Any]], encoding: str = "utf-8-sig",
               date_col: str = "日期") -> None:
    """按日期分组去重追加：同一日期的新行整体覆盖旧行，支持一日期多行。

    指数一天 4 行、权重表现一天多板块、涨跌幅分布一天 21 档，不能按『日期』逐行去重，
    否则会把同一天其余行压掉（2026-12-05 实测踩到）。
    """
    existing: List[Dict[str, Any]] = []
    if os.path.exists(path):
        for enc in (encoding, "utf-8-sig", "gbk"):
            try:
                with open(path, "r", encoding=enc, newline="") as f:
                    existing = list(csv.DictReader(f))
                break
            except UnicodeDecodeError:
                continue
    # 同一命令一次带 --cn、一次不带时表头列集合不同（如「日期」vs「数据日期」），
    # 旧行的日期列会取不到而全归到 __nodate，导致同日旧行不被覆盖、行数翻倍
    # （2026-12-05 涨停天梯实测踩到）。表头体系变了就以新数据整体覆盖，不跨表头合并。
    if existing and rows and set(existing[0].keys()) != set(rows[0].keys()):
        existing = []
    sample = rows or existing
    if sample and date_col not in sample[0]:
        # --cn 下 market_capacity 的「日期」会变成「数据日期」，自动适配
        for k in sample[0]:
            if k.endswith("日期"):
                date_col = k
                break
    if not rows and not existing:
        return

    by_date: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for r in existing:
        d = str(r.get(date_col) or "__nodate")
        if d not in by_date:
            by_date[d] = []
            order.append(d)
        by_date[d].append(r)
    new_by_date: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        d = str(r.get(date_col) or "__nodate")
        new_by_date.setdefault(d, []).append(r)
    for d, group in new_by_date.items():
        if d not in by_date:
            order.append(d)
        by_date[d] = group

    out_rows: List[Dict[str, Any]] = []
    for d in order:
        out_rows.extend(by_date[d])
    cols: List[str] = []
    for r in out_rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with open(path, "w", encoding=encoding, newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(out_rows)


def cmd_review(args):
    """一次抓齐 6 类复盘盯盘数据（整合自 D:/QClaw/stock/fetch_*.py）。

    指数 / 市场量能 / 市场情绪 / 权重表现 / 涨跌幅统计 / 涨停表现，
    全部走 his 子域（apphis.kaipanla.com）+ w44 + Token；Day/Date 实测可回溯。
    输出按『类型』分 CSV、按『日期』列去重追加，与原 fetch_review_all.py 的
    6 个 Excel 文件结构对齐；market_sentiment 不带日期参数，一次返回多日序列。
    """
    c = _client(args)
    dates = _history_dates(args)
    if not dates:
        raise KPLApiError("review 需要 --date / --dates / --from 之一")
    if len(dates) > 200:
        raise KPLApiError(f"一次最多 200 个日期，当前 {len(dates)} 个，请分段")
    os.makedirs(args.out, exist_ok=True)

    buckets: Dict[str, List[Dict[str, Any]]] = {
        "index_data": [], "market_capacity": [], "market_sentiment": [],
        "weight_perf": [], "zhangfu_detail": [], "zhangfu_distribution": [],
        "zt_expression": [],
    }
    api_by_bucket = {
        "index_data": "index_data", "market_capacity": "market_capacity",
        "market_sentiment": "market_sentiment", "weight_perf": "weight_perf",
        "zhangfu_detail": "zhangfu_detail", "zhangfu_distribution": "zhangfu_detail",
        "zt_expression": "zt_expression",
    }
    # --extra（2026-12-08 新增）：把赚钱效应相关的 4 个 his 接口一起抓，默认不抓保持旧行为
    extra = bool(getattr(args, "extra", False))
    if extra:
        for key in ("sharp_withdrawal", "market_zdtj", "market_zdtj_dist", "daban_head", "tab_summary"):
            buckets[key] = []
        api_by_bucket.update({
            "sharp_withdrawal": "sharp_withdrawal",
            "market_zdtj": "market_zdtj", "market_zdtj_dist": "market_zdtj",
            "daban_head": "daban_head", "tab_summary": "tab_summary",
        })

    # 情绪序列一次取多日，与日期循环无关
    try:
        tip, srows = c.sentiment_rows(st=args.st)
        buckets["market_sentiment"] = srows
        if tip:
            print(f"[情绪提示] {tip[:120]}")
    except KPLApiError as e:
        print(f"[WARN] market_sentiment 失败：{e}")

    print(f"复盘数据 {len(dates)} 天 | 限速 {c.cfg['sleep']}s/次 | 输出 {args.out}")
    for dt in dates:
        try:
            buckets["index_data"].extend(c.index_rows(dt))
            print(f"  {dt} index_data OK")
        except KPLApiError as e:
            print(f"  {dt} index_data 跳过：{str(e)[:90]}")
        try:
            buckets["market_capacity"].append(c.capacity_row(dt))
            print(f"  {dt} market_capacity OK")
        except KPLApiError as e:
            print(f"  {dt} market_capacity 跳过：{str(e)[:90]}")
        try:
            up, down = c.weight_rows(dt)
            buckets["weight_perf"].extend(up + down)
            print(f"  {dt} weight_perf 上涨{len(up)}/下跌{len(down)}")
        except KPLApiError as e:
            print(f"  {dt} weight_perf 跳过：{str(e)[:90]}")
        try:
            zf_summary, zf_dist = c.zhangfu_rows(dt)
            buckets["zhangfu_detail"].append(zf_summary)
            buckets["zhangfu_distribution"].extend(zf_dist)
            print(f"  {dt} zhangfu_detail OK（分布 {len(zf_dist)} 档）")
        except KPLApiError as e:
            print(f"  {dt} zhangfu_detail 跳过：{str(e)[:90]}")
        try:
            buckets["zt_expression"].append(c.zt_expression_row(dt))
            print(f"  {dt} zt_expression OK")
        except KPLApiError as e:
            print(f"  {dt} zt_expression 跳过：{str(e)[:90]}")
        if extra:
            try:
                rows, num = c.sharp_withdrawal_rows(dt)
                buckets["sharp_withdrawal"].extend(rows)
                print(f"  {dt} sharp_withdrawal OK（{len(rows)} 条/共 {num}）")
            except KPLApiError as e:
                print(f"  {dt} sharp_withdrawal 跳过：{str(e)[:90]}")
            try:
                zt_sum, zt_dist = c.market_zdtj_rows(dt)
                buckets["market_zdtj"].append(zt_sum)
                buckets["market_zdtj_dist"].extend(zt_dist)
                print(f"  {dt} market_zdtj OK（{len(zt_dist)} 档）")
            except KPLApiError as e:
                print(f"  {dt} market_zdtj 跳过：{str(e)[:90]}")
            try:
                buckets["daban_head"].append(c.daban_head_row(dt))
                print(f"  {dt} daban_head OK")
            except KPLApiError as e:
                print(f"  {dt} daban_head 跳过：{str(e)[:90]}")
            try:
                buckets["tab_summary"].append(c.tab_summary_row(dt))
                print(f"  {dt} tab_summary OK")
            except KPLApiError as e:
                print(f"  {dt} tab_summary 跳过：{str(e)[:90]}")

    written = 0
    for key, rows in buckets.items():
        if not rows:
            continue
        out_rows = rename_cn(rows, api_by_bucket[key]) if args.cn else rows
        _merge_csv(os.path.join(args.out, f"{key}.csv"), out_rows, args.encoding)
        written += 1
    print(f"[OK] 复盘数据写入 {written} 个 CSV -> {args.out}")


def cmd_sentiment(args):
    """情绪分时曲线 + 阈值提示（2026-12-08 用户抓包收录，三接口两套通道）。

    - `sentiment_tip`：GetSentimentTip @ l2 域 MarketSentiment，无日期、当日实时，
      tip 原文「盘中情绪>2%代表短线活跃，<-1%代表冰点」坐实阈值 2%/-1%。
    - `sentiment_chart_today`：GetSentimentChart mode=today @ his 域 HisMarketSentiment，
      小写 `date` 参数，历史可回溯；当日 his 未入库报 1020（属正常，不是接口坏了）。
    - `sentiment_chart_five_days`：同接口 mode=five_days @ l2 域 MarketSentiment，
      无日期参数、固定返回最近 5 个交易日，当日就有数据。

    ✅ 2026-12-08 用户页面核对坐实：value/current/highest/lowest 就是页面**「活跃股走势」**
    的分钟值 + 收盘/最高/最低（12-07 收盘 -3.104335 / 最高 +0.444119@0936 / 最低 -3.882421@1436
    逐项吻合），且 current 与 tab_summary「情绪值」逐字一致 → 同一指标。
    阈值两条由 tip 文案坐实（>2% 短线活跃 / <-1% 冰点）。
    """
    c = _client(args)
    out_dir = args.out
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    # 1) 阈值提示（无日期、l2 实时）
    tip_row = None
    try:
        tip_row = c.sentiment_tip_row()
        print(f"[阈值提示] {tip_row['提示文案']}")
        print(f"           短线活跃阈值={tip_row['活跃阈值']}%  冰点阈值={tip_row['冰点阈值']}%")
    except KPLApiError as e:
        print(f"[WARN] sentiment_tip 失败：{str(e)[:120]}")

    # 2) 近5日曲线（无日期、l2 实时）
    five_meta: List[Dict[str, Any]] = []
    five_points: List[Dict[str, Any]] = []
    if not getattr(args, "no_five_days", False):
        try:
            five_meta, five_points = c.sentiment_chart_five_days()
            print(f"[近5日曲线] {len(five_meta)} 天 / {len(five_points)} 点")
            for m in five_meta:
                print(f"   {m['日期']} 当前值={m['当前值']}")
        except KPLApiError as e:
            print(f"[WARN] sentiment_chart_five_days 失败：{str(e)[:120]}")

    # 3) 指定日曲线（his，历史回溯）
    today_rows: List[Dict[str, Any]] = []
    for dt in _history_dates(args):
        try:
            today_rows.extend(c.sentiment_chart_today_points(dt))
            meta = c.sentiment_chart_today_meta(dt)
            print(f"[当日曲线] {dt} 当前值={meta['当前值']} 最高={meta['最高']} 最低={meta['最低']} "
                  f"（{len([r for r in today_rows if r['日期'] == dt])} 点）")
        except KPLApiError as e:
            print(f"  {dt} sentiment_chart_today 跳过：{str(e)[:110]}")

    if not out_dir:
        if not today_rows and not five_points and not tip_row:
            print("[WARN] 无数据可输出")
        return
    written = 0
    if tip_row:
        rows = rename_cn([tip_row], "sentiment_tip") if args.cn else [tip_row]
        _write_csv(os.path.join(out_dir, "sentiment_tip.csv"), rows, args.encoding)
        written += 1
    if today_rows:
        rows = rename_cn(today_rows, "sentiment_chart") if args.cn else today_rows
        _merge_csv(os.path.join(out_dir, "sentiment_today.csv"), rows, args.encoding)
        written += 1
    if five_meta:
        rows = rename_cn(five_meta, "sentiment_chart") if args.cn else five_meta
        _merge_csv(os.path.join(out_dir, "sentiment_five_days_meta.csv"), rows, args.encoding)
        written += 1
    if five_points:
        rows = rename_cn(five_points, "sentiment_chart") if args.cn else five_points
        _merge_csv(os.path.join(out_dir, "sentiment_five_days.csv"), rows, args.encoding)
        written += 1
    print(f"[OK] 情绪数据写入 {written} 个 CSV -> {out_dir}")


def cmd_home(args):
    """首页/复盘总览（GetInfo @ Index @ l2，当日实时、无日期参数）。

    2026-12-08 用户抓包收录。这是**第二条当日实时主通道**（`Day` 恒为当日），
    一次回 11 个模块，其中 `DaBanList` 是打板核心指标，已与 his 域交叉验证：
    上涨/下跌家数 5235/312（本地日线算 5234/312）、涨停 108（=market_sentiment.ztjs）、
    封板率 81.203、昨封板率 68.9189（=12-07 daban_head 精确同值）、情绪强度 84（=strong）。

    ⚠️ 仍待确认：`ZRZTJ`/`ZRLBJ`（昨涨停/昨连板今表现）是否即复盘表对应列、
    `PLZList` 档位、各榜未知列的列义。语义不确定的一律标「待确认」，不拍板。
    `PPJS`=今日平盘家数、三档量能（`szln`/`qscln`/`hsjln` 今日，`s_/q_/hsj_zrtj`= `_zrcs` 同值别名 昨日）已坐实。
    """
    c = _client(args)
    b = c.home_getinfo_blocks()
    core = b.get("打板核心") or {}
    print(f"日期 {b.get('日期')} | 页面 {b.get('页面标题')} | 数据源标记 {b.get('数据源标记')}")
    print("\n[打板核心]")
    for k in ("上涨家数", "下跌家数", "平盘家数", "涨停家数", "跌停家数", "封板率",
              "昨涨停家数(去ST)", "昨跌停家数(去ST)", "昨封板率",
              "情绪强度", "昨涨停今表现", "昨连板今表现"):
        print(f"   {k}: {core.get(k)}")
    print(f"   今日量能(万元) 上证 {core.get('今日上证量能(万元)')} / 沪深 {core.get('今日沪深量能(万元)')}"
          f" / 沪深京 {core.get('今日沪深京量能(万元)')}")
    print(f"   昨日量能(万元) 上证 {core.get('昨日上证量能(万元)')} / 沪深 {core.get('昨日沪深量能(万元)')}"
          f" / 沪深京 {core.get('昨日沪深京量能(万元)')}")

    bf = b.get("板块涨幅榜") or []
    if bf:
        print(f"\n[板块涨幅榜] {len(bf)} 个")
        for r in bf:
            print(f"   {r['板块名称']}({r['板块代码']}) {r['涨跌幅']}%")

    cw = b.get("风向标") or {}
    for side, label in (("上涨", "向上"), ("下跌", "向下")):
        rows = cw.get(side) or []
        if rows:
            print(f"\n[风向标·{label}] {len(rows)} 只")
            for r in rows:
                print(f"   {r['股票代码']} {r['股票名称']} {r['涨跌幅']}% {r['题材']}")

    for key, cols in (("复盘榜", ("股票代码", "股票名称", "涨跌幅", "题材")),
                      ("资金风口", ("股票代码", "股票名称", "第3列(待确认,疑万元)", "涨跌幅")),
                      ("PLZ列表(语义待确认)", ("股票代码", "股票名称", "近10日档位(待确认)",
                                              "连板说明", "涨跌幅", "现价", "昨收"))):
        rows = b.get(key) or []
        print(f"\n[{key}] {len(rows)} 条")
        for r in rows:
            print("   " + "  ".join(f"{r.get(k)}" for k in cols if r.get(k) not in (None, "")))

    empt = b.get("空模块") or []
    if empt:
        print(f"\n[空模块] {', '.join(empt)}（当日无数据，结构仍在）")

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        rows = [{k: v for k, v in core.items()}]
        core_csv = os.path.join(args.out, "home_daban_core.csv")
        head = list(core.keys())
        with open(core_csv, "w", encoding=args.encoding, newline="") as f:
            w = csv.DictWriter(f, fieldnames=head)
            w.writeheader()
            w.writerows(rows)
        print(f"\n[OK] 打板核心 -> {core_csv}")
        for key, name in (("板块涨幅榜", "home_bace_face"), ("复盘榜", "home_phb"),
                          ("资金风口", "home_zqfk"), ("PLZ列表(语义待确认)", "home_plz")):
            data = b.get(key) or []
            if data:
                path = os.path.join(args.out, f"{name}.csv")
                _write_csv(path, data, args.encoding)
                print(f"[OK] {key} -> {path}")


def cmd_tags(args):
    """个股标签（InfoGR @ Theme @ lhb，当日实时、**无日期参数**）。

    2026-12-08 22:37 用户抓包收录（第 29 个接口）。返回 `List{代码: [{ID,Name}]}` + `zdlist`。
    12-08 实测：9 个标的全部挂同一个标签 `ID=99818 / 重点监控`，含 1 只可转债（111012），
    名单跨股票+转债；标的内当日涨跌由 -9.19% 到 +6.06% 不等，是**标签/角标**而非「今日异动榜」。

    ⚠️ Date/Day/date（YYYYMMDD 与 YYYY-MM-DD 两种写法）实测均不生效，只回当前值 → 不可回溯。
    ⚠️ 只见过 99818 一种标签 ID，其他 ID 未知；`Name` 一律原文直读，不推断用途。
    """
    c = _client(args)
    rows = c.stock_tags_rows()
    if not rows:
        print("[WARN] 本次未返回任何标签标的")
        return
    codes = sorted({r["股票代码"] for r in rows})
    by_tag: Dict[Any, List[str]] = {}
    for r in rows:
        by_tag.setdefault((r.get("标签ID"), r.get("标签名称")), []).append(r["股票代码"])
    print(f"[个股标签] {len(codes)} 个标的 / {len(rows)} 条标签记录")
    for (tid, name), cs in by_tag.items():
        print(f"   {name}(ID={tid}) {len(cs)} 只：{' '.join(cs)}")
    print("\n   序号 代码      标签")
    for r in rows:
        print(f"   {r['序号']:>3}  {r['股票代码']:<8}  {r['标签名称']}")
    out_rows = rename_cn(rows, "stock_tags") if args.cn else rows
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        path = os.path.join(args.out, "stock_tags.csv")
        _write_csv(path, out_rows, args.encoding)
    # 每日留档（2026-12-09 用户定）：stock_tags 服务端忽略日期、不可回溯，
    # 故每次抓时按当日交易日另存一份带日期快照；历史复盘可直接读留档。
    try:
        from datetime import datetime
        tag_day = datetime.now().strftime("%Y%m%d")
        skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        archive_dir = os.path.join(skill_root, "data", "tag_archive")
        os.makedirs(archive_dir, exist_ok=True)
        archive_path = os.path.join(archive_dir, "tags_%s.csv" % tag_day)
        _write_csv(archive_path, out_rows, args.encoding)
        print(f"\n[留档] 带日期快照 -> {archive_path}（tags 不可回溯，历史复盘读此留档）")
    except Exception as e:
        print(f"\n[WARN] tags 留档失败：{e}")


def cmd_mood(args):
    """情绪页当日实时数据（2026-12-14 用户分享报告收录，两个 l2 域免 Token 接口）。

    - `mood_breadth`：MoodNumCount @ MarketMood @ l2 —— 一次拿上涨/下跌/涨停/跌停家数
      + 当日/昨日量能 + 变化率 + 颜色标识，当日实时，是 his 域 market_zdtj（当日 1020
      等入库）的**当日实时替代**，正是「不用等开盘啦晚上更新历史」的核心。
    - `mood_limits`：RiseFallAnalysis @ HomeDingPan @ l2 —— 涨跌停第二数据源，
      info[0:2]=涨停/跌停，与 breadth 交叉校验。

    ⚠️ 报告所谓「Socket 复现」实为普通 HTTPS(443/TLS1.2)+标准库，未复现私有长连接；
       其余 history/volume 接口已被 market_sentiment / market_capacity 覆盖，未重复接。
    ⚠️ 待核实字段原样保留：量能 qscln/q_zrcs 单位·缩放·市场范围、bl 同比/环比、color 曲线。
    ⚠️ 两接口无日期参数、当日实时不可回溯 → 每次抓取按当日交易日留档，历史复盘读留档。
    """
    c = _client(args)
    breadth = c.mood_breadth_row()
    limits = c.mood_limits_row()

    print(f"[情绪页·市场宽度 MoodNumCount] 接收 {breadth['接收时间']}")
    print(f"   上涨 {breadth['上涨家数']} / 下跌 {breadth['下跌家数']} | "
          f"涨停 {breadth['涨停家数']} / 跌停 {breadth['跌停家数']}")
    print(f"   实际量能 {breadth['实际量能']} / 昨日量能 {breadth['昨日量能']} | "
          f"变化率 {breadth['量能变化率']} / 颜色 {breadth['颜色标识']}（量能字段口径待核实）")
    print(f"[情绪页·涨跌停核对 RiseFallAnalysis] 日期 {limits['数据日期']} 接收 {limits['接收时间']}")
    print(f"   涨停 {limits['涨停家数']} / 跌停 {limits['跌停家数']} | "
          f"第3~6列(待确认) {limits.get('第3列')}/{limits.get('第4列')}/"
          f"{limits.get('第5列')}/{limits.get('第6列')}")

    # 交叉校验：两接口涨停/跌停应一致（报告实测 [47,7] 与 breadth 交叉吻合）
    zt_ok = str(breadth["涨停家数"]) == str(limits["涨停家数"])
    dt_ok = str(breadth["跌停家数"]) == str(limits["跌停家数"])
    print(f"[交叉校验] 涨停 {'✅一致' if zt_ok else '❌不一致'} / "
          f"跌停 {'✅一致' if dt_ok else '❌不一致'}"
          + ("" if (zt_ok and dt_ok) else "  ← 两源冲突，请核对接口是否限流/口径变化"))

    out_rows_b = rename_cn([breadth], "mood_breadth") if args.cn else [breadth]
    out_rows_l = rename_cn([limits], "mood_limits") if args.cn else [limits]
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        _write_csv(os.path.join(args.out, "mood_breadth.csv"), out_rows_b, args.encoding)
        _write_csv(os.path.join(args.out, "mood_limits.csv"), out_rows_l, args.encoding)

    # 每日留档：两个接口都无日期参数、不可回溯，按当日交易日另存快照供历史复盘。
    from datetime import datetime
    mood_day = limits.get("数据日期") or datetime.now().strftime("%Y-%m-%d")
    stamp = str(mood_day).replace("-", "")
    skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    archive_dir = os.path.join(skill_root, "data", "mood_archive")
    os.makedirs(archive_dir, exist_ok=True)
    _write_csv(os.path.join(archive_dir, f"breadth_{stamp}.csv"), out_rows_b, args.encoding)
    _write_csv(os.path.join(archive_dir, f"limits_{stamp}.csv"), out_rows_l, args.encoding)
    print(f"[留档] 当日快照 -> {archive_dir}（breadth/limits_{stamp}.csv；接口不可回溯，历史读此留档）")


def cmd_dist(args):
    """涨跌分布 21 档（AppNews Type=70 收盘播报内嵌 ZDTJ_info，2026-12-14 用户抓包收录）。

    价值：his 域 `zhangfu_detail` / `market_zdtj` 的当日分档要等晚上入库（12-14 19:00
    仍 1020），而这条**收盘播报 15:05~15:12 就有**，可立刻用于复盘。

    - 无 `--date`：打印最新一条。
    - `--date D`：先查本地留档 `data/mood_archive/dist_YYYYMMDD.csv`，没有才翻页去找。
    - `--scan N`：翻 N 页（每页 15 条）把所有历史收盘播报一次扫全并留档。
    ⚠️ 不是按日期查的接口：只能翻页找当天条目，自带回溯窗口约 42 个交易日
       （实测 2026-10-16~12-14 全覆盖）；更早请用 zhangfu_detail。
    ⚠️ 键位与 zhangfu_detail 同口径；脚本会做「分档合计+涨跌停=涨跌家数」自洽校验，
       并在该日已入库时与 zhangfu_detail 逐字核对。
    """
    c = _client(args)
    skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    archive_dir = os.path.join(skill_root, "data", "mood_archive")
    os.makedirs(archive_dir, exist_ok=True)

    def save(rows):
        out = rename_cn(rows, "mood_dist") if args.cn else rows
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            _write_csv(os.path.join(args.out, "mood_dist.csv"), out, args.encoding)
        # 留档一律英文原始列名（与其它 dist_*.csv 一致，供回读/回算）
        for r in rows:
            stamp = str(r.get("日期") or "").replace("-", "")
            if stamp:
                _write_csv(os.path.join(archive_dir, f"dist_{stamp}.csv"), [r], args.encoding)
        return out

    def show(r):
        ups = [r.get("涨%d档" % i) for i in range(10, 0, -1)]
        dns = [r.get("跌%d档" % i) for i in range(1, 11)]
        print(f"[涨跌分布 21 档] {r['日期']} 播报 {r['播报时间']}（新闻ID {r['新闻ID']}）")
        print(f"   上涨 {r['上涨家数']} / 下跌 {r['下跌家数']} | "
              f"涨停 {r['涨停家数']}（实际 {r['实际涨停']}）/ 跌停 {r['跌停家数']}（实际 {r['实际跌停']}）"
              f" | 平盘 {r['平盘档']}")
        print(f"   [页面 4 档] 涨1-3 {r.get('涨1-3档')} / 涨4-7 {r.get('涨4-7档')} / "
              f"涨8-10 {r.get('涨8-10档')} / 平盘 {r.get('平盘档')}")
        print(f"   [页面 4 档·跌] 跌1-3 {r.get('跌1-3档')} / 跌4-7 {r.get('跌4-7档')} / "
              f"跌8-10 {r.get('跌8-10档')}")
        print("   涨10→1档: " + " ".join(str(x) for x in ups))
        print("   跌1→10档: " + " ".join(str(x) for x in dns))
        print(f"   自洽校验: {r.get('分档核对') or '-'}"
              + ("" if r.get("分档核对") == "OK" else "  ← 分档合计与涨跌家数不一致，请核对口径"))

    if args.scan:
        rows = c.mood_dist_scan(max_pages=args.scan)
        out = save(rows)
        print(f"[扫描] 共 {len(rows)} 个交易日含收盘播报："
              f"{rows[0]['日期'] if rows else '-'} ~ {rows[-1]['日期'] if rows else '-'}")
        if args.cn:
            print("(已按中文列名留档)")
        if args.show_all:
            for r in rows:
                show(r)
        else:
            show(rows[-1]) if rows else None
        print(f"[留档] -> {archive_dir}（dist_YYYYMMDD.csv，每交易日一份）")
        return

    row = None
    if args.date:
        stamp = args.date.replace("-", "")
        cached = os.path.join(archive_dir, f"dist_{stamp}.csv")
        if os.path.exists(cached):
            import csv as _csv
            with open(cached, encoding=args.encoding or "utf-8-sig") as f:
                got = list(_csv.DictReader(f))
            if got and "日期" in got[0]:
                print(f"[缓存] 命中本地留档 {cached}")
                row = c.fill_dist_fold(got[0])   # 旧版留档无 4 档列，按档位回算
        if row is None:
            row = c.mood_dist_row(args.date, max_pages=args.pages)
    else:
        row = c.mood_dist_row(max_pages=args.pages)

    show(row)

    # 与 zhangfu_detail 交叉核对（该日已入库时才有）
    if args.verify and row.get("日期"):
        try:
            off = c.call("zhangfu_detail", Day=row["日期"]).get("info") or {}
            mapping = {"0": "平盘档", "ZT": "涨停家数", "DT": "跌停家数",
                       "SJZT": "实际涨停", "SJDT": "实际跌停",
                       "SZJS": "上涨家数", "XDJS": "下跌家数"}
            for i in range(1, 11):
                mapping[str(i)] = "涨%d档" % i
                mapping[str(-i)] = "跌%d档" % i
            diff = [(k, off.get(k), row.get(col)) for k, col in mapping.items()
                    if str(off.get(k)) != str(row.get(col))]
            print("[核对 zhangfu_detail] " + ("✅ 逐字一致" if not diff else "⚠ 差异 %s" % diff))
        except Exception as e:                          # noqa: BLE001
            print(f"[核对 zhangfu_detail] 跳过（该日尚未入库或接口不可用）：{str(e)[:60]}")

    save([row])
    print(f"[留档] -> {archive_dir}")


def cmd_realtime(args):
    """当日盯盘聚合（ModuleVersatile @ HomeDingPan @ l2，当日实时、无日期参数）。

    这是目前**唯一实锤的当日实时盯盘通道**（2026-12-08 抓包 day=2026-12-08），
    不用等 his 域历史入库。6 块（块名全称 2026-12-08 用户核对页面确认）：
    - `JJZTWM` = 竞价涨停委买：[代码, 名称, 金额(疑封单), 涨幅~10%]
    - `PZLD`   = 市场雷达：status=「封涨大减」、content 含封单金额变化、LBstatus=连板状态；
      接口只给前 3 条，`num` 是总数
    - `WPQC`   = 尾盘抢筹：脱敏股票+金额（show 控制是否展示）
    - `JJYDBK` = 竞价异动板块 / `JJYDGG` = 竞价异动个股 / `JJYDGG2` = 竞价异动个股2
      —— **需积分开通权限，默认账号看不了**；List 空 + isHide 是权限位，不代表「今日无异动」

    ⚠️ 仍待确认的只有 JJZTWM 第 3 列金额口径（已排除成交额、疑封单额）。
    """
    c = _client(args)
    blocks = c.module_versatile_blocks()
    snap = blocks.get("快照时间")
    if snap:
        try:
            snap_txt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(snap)))
        except (ValueError, OSError, OverflowError):
            snap_txt = str(snap)
        print(f"当日盯盘快照时间：{snap_txt}")

    jj = blocks.get("JJZTWM") or []
    print(f"\n[JJZTWM 竞价涨停委买] {len(jj)} 只")
    for r in jj:
        print(f"   {r['股票代码']} {r['股票名称']}  金额={r['金额']}  涨幅={r['涨幅']}")

    pz = blocks.get("PZLD") or []
    print(f"\n[PZLD 市场雷达] 共 {blocks.get('PZLD_total')} 条，接口只给前 {len(pz)} 条")
    for r in pz:
        t = r.get("time")
        try:
            t_txt = time.strftime("%H:%M:%S", time.localtime(int(t))) if t else ""
        except (ValueError, OSError, OverflowError):
            t_txt = str(t)
        print(f"   {t_txt} {r.get('stock_name')}({r.get('stockid')}) {r.get('status')}"
              f" / {r.get('LBstatus')} / {r.get('content')}")

    wp = blocks.get("WPQC") or []
    print(f"\n[WPQC 尾盘抢筹] {len(wp)} 行（脱敏，金额口径待确认）")
    for r in wp:
        print(f"   {r}")

    empty = [k for k in ("JJYDBK", "JJYDGG", "JJYDGG2") if not (blocks.get(k) or {}).get("List")]
    if empty:
        cn = {"JJYDBK": "竞价异动板块", "JJYDGG": "竞价异动个股", "JJYDGG2": "竞价异动个股2"}
        print("\n[空块] " + "、".join(f"{k}={cn[k]}" for k in empty)
              + "：需积分开通权限，默认账号看不了（isHide≠行情状态）")

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        written = 0
        if jj:
            _write_csv(os.path.join(args.out, "module_versatile_jjztwm.csv"), jj, args.encoding)
            written += 1
        if pz:
            pz_rows = []
            for r in pz:
                row = dict(r)
                try:
                    row["时间"] = time.strftime("%H:%M:%S", time.localtime(int(r.get("time"))))
                except (ValueError, OSError, OverflowError, TypeError):
                    row["时间"] = r.get("time")
                pz_rows.append(row)
            _write_csv(os.path.join(args.out, "module_versatile_pzld.csv"), pz_rows, args.encoding)
            written += 1
        if wp:
            wp_rows = []
            for r in wp:
                seq = list(r or [])
                wp_rows.append({f"列{i+1}": v for i, v in enumerate(seq)})
            _write_csv(os.path.join(args.out, "module_versatile_wpqc.csv"), wp_rows, args.encoding)
            written += 1
        _dump(blocks, os.path.join(args.out, "module_versatile_raw.json"), args.encoding)
        print(f"[OK] 当日盯盘写入 {written} 个 CSV + 1 个 JSON -> {args.out}")


def cmd_tianti(args):
    """抓涨停天梯（GetZhangTingTianTi_W47）：按连板梯队分组的个股 + 题材汇总，分两个 CSV。

    走 his 子域 + w50，Date 实测可回溯。输出 zt_tianti_stock.csv（每档梯队每只票一行）
    与 zt_tianti_zhushu.csv（每个题材一行），按日期去重追加。字段里标 ❓ 的列含义待 App 对照。
    """
    c = _client(args)
    dates = _history_dates(args)
    if not dates:
        raise KPLApiError("tianti 需要 --date / --dates / --from 之一")
    if len(dates) > 200:
        raise KPLApiError(f"一次最多 200 个日期，当前 {len(dates)} 个，请分段")
    os.makedirs(args.out, exist_ok=True)
    stock_rows: List[Dict[str, Any]] = []
    zs_rows: List[Dict[str, Any]] = []
    print(f"涨停天梯 {len(dates)} 天 | 限速 {c.cfg['sleep']}s/次 | 输出 {args.out}")
    for dt in dates:
        try:
            s, z = c.tianti_rows(dt)
            stock_rows.extend(s)
            zs_rows.extend(z)
            print(f"  {dt} zt_tianti OK（个股 {len(s)} 只 / 题材 {len(z)} 个）")
        except KPLApiError as e:
            print(f"  {dt} zt_tianti 跳过：{str(e)[:90]}")
    written = 0
    for fname, rows, api in (
        ("zt_tianti_stock.csv", stock_rows, "zt_tianti.stock"),
        ("zt_tianti_zhushu.csv", zs_rows, "zt_tianti.zhushu"),
    ):
        if not rows:
            continue
        out_rows = rename_cn(rows, api) if args.cn else rows
        _merge_csv(os.path.join(args.out, fname), out_rows, args.encoding)
        written += 1
    print(f"[OK] 涨停天梯写入 {written} 个 CSV -> {args.out}")


def cmd_pmld(args):
    """抓盘面亮点（GetPMSL_PMLD）：每条亮点一行（标签+个股+题材+描述）。

    走 his 子域 + w50，Date 真回溯、免 Token；抓包为 GET，实测 POST 等价，按惯例统一 POST。
    输出 pmsl_pmld.csv，按日期去重追加。st 为条数上限，默认 100 尽量拿全。
    """
    c = _client(args)
    dates = _history_dates(args)
    if not dates:
        raise KPLApiError("pmld 需要 --date / --dates / --from 之一")
    if len(dates) > 200:
        raise KPLApiError(f"一次最多 200 个日期，当前 {len(dates)} 个，请分段")
    os.makedirs(args.out, exist_ok=True)
    all_rows: List[Dict[str, Any]] = []
    print(f"盘面亮点 {len(dates)} 天 | 限速 {c.cfg['sleep']}s/次 | 输出 {args.out}")
    for dt in dates:
        try:
            rows = c.pmld_rows(dt, st=str(getattr(args, "st", "100")))
            all_rows.extend(rows)
            print(f"  {dt} pmsl_pmld OK（{len(rows)} 条亮点）")
        except KPLApiError as e:
            print(f"  {dt} pmsl_pmld 跳过：{str(e)[:90]}")
    if all_rows:
        out_rows = rename_cn(all_rows, "pmsl_pmld") if args.cn else all_rows
        path = os.path.join(args.out, "pmsl_pmld.csv")
        _merge_csv(path, out_rows, args.encoding)
        print(f"[OK] 盘面亮点写入 1 个 CSV（{len(all_rows)} 条）-> {path}")
    else:
        print("[OK] 无数据，未写出 CSV")


def cmd_weather(args):
    """抓风向标历史（HisWeatherVane）：top向上/bottom向下各3只+题材，Day 真回溯。

    2026-12-18 用户抓包命中。与 home 当日 CWeatherVaneList 同源（12-17 逐字一致）。
    输出 weather_vane.csv，按日期去重追加。
    """
    c = _client(args)
    dates = _history_dates(args)
    if not dates:
        raise KPLApiError("weather 需要 --date / --dates / --from 之一")
    os.makedirs(args.out, exist_ok=True)
    all_rows: List[Dict[str, Any]] = []
    print(f"风向标历史 {len(dates)} 天 | 限速 {c.cfg['sleep']}s/次 | 输出 {args.out}")
    for dt in dates:
        try:
            rows = c.weather_vane_rows(dt)
            all_rows.extend(rows)
            print(f"  {dt} HisWeatherVane OK（{len(rows)} 条，向上/向下各3）")
        except KPLApiError as e:
            print(f"  {dt} HisWeatherVane 跳过：{str(e)[:90]}")
    if all_rows:
        out_rows = rename_cn(all_rows, "weather_vane_his") if args.cn else all_rows
        path = os.path.join(args.out, "weather_vane.csv")
        _merge_csv(path, out_rows, args.encoding)
        print(f"[OK] 风向标写入 1 个 CSV（{len(all_rows)} 条）-> {path}")
    else:
        print("[OK] 无数据，未写出 CSV")


def main(argv=None):
    ap = argparse.ArgumentParser(description="开盘啦（KPL）App 数据抓取")
    ap.add_argument("--config", help="凭据 JSON 路径（默认自动查找 kpl_config.json）")
    ap.add_argument("--sleep", type=float, help="请求间隔秒数（覆盖配置）")
    ap.add_argument("--encoding", default="utf-8-sig", choices=["utf-8-sig", "gbk", "utf-8"],
                    help="CSV 编码，默认 utf-8-sig（Excel 友好）；接老数据用 gbk")
    ap.add_argument("--cn", action="store_true",
                    help="CSV 表头/输出改用中文全名；默认保持与老 CSV 兼容的原列名")
    ap.add_argument("--legacy-domain", action="store_true",
                    help="临时回退到旧主域 longhuvip.com（默认全量走 kaipanla.com）")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("apis", help="列出接口").set_defaults(func=cmd_apis)

    p = sub.add_parser("nodes", help="行情节点发现（getIPList，默认裸调/--auth 带认证拿真实节点）")
    p.add_argument("--auth", action="store_true", help="按 2026-12-08 抓包带认证参数（errcode=0 + 6节点 + 域名清单）")
    p.add_argument("--out", help="JSON 输出路径")
    p.set_defaults(func=cmd_nodes)

    p = sub.add_parser("fields", help="查看中文字段对照表（人工核对底稿）")
    p.add_argument("--api", help="只看某个接口分组，如 lhb_list.list / seat / plate_info")
    p.add_argument("--out", help="导出对照表 CSV")
    p.set_defaults(func=cmd_fields)

    p = sub.add_parser("detail", help="个股龙虎榜完整详情（含席位明细，可回溯历史）")
    p.add_argument("--stock", required=True, help="6 位股票代码")
    p.add_argument("--time", help="上榜日期 YYYY-MM-DD，实测可回溯历史")
    p.add_argument("--out", help="席位明细 CSV 输出路径")
    p.set_defaults(func=cmd_detail)

    p = sub.add_parser("init", help="从原 kplapi.py 迁移凭据")
    p.add_argument("--legacy", required=True, help="原抓包代码路径，如 E:/WYTrader/download/kplapi.py")
    p.add_argument("--out", help="配置输出路径")
    p.set_defaults(func=cmd_init)

    sub.add_parser("selftest", help="连通性自检").set_defaults(func=cmd_selftest)

    p = sub.add_parser("call", help="调用单个接口")
    p.add_argument("api", choices=list(APIS))
    p.add_argument("--plate", help="板块 ID（同时填 PlateID/StockID）")
    p.add_argument("--stock", help="股票代码（StockID）")
    p.add_argument("--date", help="日期 YYYY-MM-DD")
    p.add_argument("--param", action="append", help="额外参数 KEY=VALUE，可重复")
    p.add_argument("--out", help="JSON 输出路径")
    p.set_defaults(func=cmd_call)

    p = sub.add_parser("daily", help="批量抓板块日度数据")
    p.add_argument("--list", required=True, help="板块清单 CSV，需含 板块/题材 列")
    p.add_argument("--out", required=True, help="输出目录")
    p.add_argument("--date", help="指定日期；不填则用接口返回的 Date")
    p.add_argument("--limit", type=int, help="最多抓 N 个板块（调试用）")
    p.add_argument("--force", action="store_true", help="覆盖已存在的当日文件")
    p.set_defaults(func=cmd_daily)

    p = sub.add_parser("lhb", help="抓龙虎榜清单")
    p.add_argument("--out", required=True, help="输出目录")
    p.add_argument("--with-dates", action="store_true", help="同时抓每只股票的上榜日期")
    p.add_argument("--date-limit", type=int, help="--with-dates 时最多抓 N 只（调试用）")
    p.set_defaults(func=cmd_lhb)

    p = sub.add_parser("plates", help="抓个股所属题材")
    p.add_argument("--codes", required=True, help="逗号分隔的 6 位代码")
    p.add_argument("--out", required=True, help="输出 CSV 路径")
    p.set_defaults(func=cmd_plates)

    p = sub.add_parser("history", help="抓板块历史全景/强度（apphis 历史域名，Date 生效，可回溯）")
    p.add_argument("--plate", required=True, help="板块 ID，逗号分隔可多个")
    p.add_argument("--date", help="单个日期 YYYY-MM-DD")
    p.add_argument("--dates", help="多个日期，逗号分隔")
    p.add_argument("--from", dest="date_from", help="区间起始日期 YYYY-MM-DD（含）")
    p.add_argument("--to", dest="date_to", help="区间结束日期（默认今天）")
    p.add_argument("--skip-weekend", action="store_true", help="区间模式跳过周末")
    p.add_argument("--rstart", help="盘中区间起始 HHMM，如 1000（默认全天 0925~1500）")
    p.add_argument("--rend", help="盘中区间结束 HHMM，如 1030")
    p.add_argument("--out", required=True, help="输出 CSV 路径")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("review", help="一次抓 6 类复盘盯盘数据（指数/量能/情绪/权重/涨跌幅/涨停表现）")
    p.add_argument("--date", help="单个日期 YYYY-MM-DD")
    p.add_argument("--dates", help="多个日期，逗号分隔")
    p.add_argument("--from", dest="date_from", help="区间起始日期 YYYY-MM-DD（含）")
    p.add_argument("--to", dest="date_to", help="区间结束日期（默认今天）")
    p.add_argument("--skip-weekend", action="store_true", help="区间模式跳过周末")
    p.add_argument("--st", default="1000", help="market_sentiment 返回条数（默认 1000）")
    p.add_argument("--extra", action="store_true",
                   help="额外抓赚钱效应相关的 4 个 his 接口：急跌/大面股、涨跌统计、打板头、情绪标签汇总")
    p.add_argument("--out", required=True, help="输出目录（按类型分 CSV，按日期去重追加）")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("sentiment", help="情绪分时曲线（当日/近5日）+ 情绪阈值提示（活跃2 冰点-1）")
    p.add_argument("--date", help="指定历史日 YYYY-MM-DD（today 曲线走 his，当日未入库会报 1020）")
    p.add_argument("--dates", help="多个日期，逗号分隔")
    p.add_argument("--from", dest="date_from", help="区间起始日期 YYYY-MM-DD（含）")
    p.add_argument("--to", dest="date_to", help="区间结束日期（默认今天）")
    p.add_argument("--skip-weekend", action="store_true", help="区间模式跳过周末")
    p.add_argument("--no-five-days", action="store_true", help="跳过近5日曲线（只取 tip / 指定日）")
    p.add_argument("--out", help="输出目录（tip/today/five_days 分 CSV；不给只打印）")
    p.set_defaults(func=cmd_sentiment)

    p = sub.add_parser("realtime", help="当日实时盯盘聚合（竞价涨停委买/市场雷达/尾盘抢筹，6 块）")
    p.add_argument("--out", help="输出目录（jjztwm/pzld/wpqc CSV + 原始 JSON）")
    p.set_defaults(func=cmd_realtime)

    p = sub.add_parser("home", help="首页/复盘总览（打板核心指标+板块榜+复盘榜，当日实时）")
    p.add_argument("--out", help="输出目录（打板核心 CSV + 各榜 CSV）")
    p.set_defaults(func=cmd_home)

    p = sub.add_parser("tags", help="个股标签（重点监控等角标，当日不可回溯）")
    p.add_argument("--out", help="输出目录（stock_tags.csv）")
    p.set_defaults(func=cmd_tags)

    p = sub.add_parser("mood", help="情绪页当日实时（涨跌家数/涨跌停/量能，MoodNumCount+RiseFallAnalysis，免等历史入库）")
    p.add_argument("--out", help="输出目录（mood_breadth.csv + mood_limits.csv；另自动按当日留档）")
    p.set_defaults(func=cmd_mood)

    p = sub.add_parser("dist", help="涨跌分布 21 档（AppNews Type=70 收盘播报，收盘后十几分钟即得，免等入库）")
    p.add_argument("--date", help="指定交易日 YYYY-MM-DD（先查本地留档，再翻页找）")
    p.add_argument("--scan", type=int, help="翻 N 页把所有历史收盘播报一次扫全并留档（每页15条，约42个交易日）")
    p.add_argument("--show-all", action="store_true", help="--scan 时逐日打印（默认只打印最新一天）")
    p.add_argument("--pages", type=int, default=70, help="翻页上限（默认70页）")
    p.add_argument("--verify", action="store_true", help="与 zhangfu_detail 逐字核对（该日已入库时）")
    p.add_argument("--out", help="输出目录（mood_dist.csv）")
    p.set_defaults(func=cmd_dist)

    p = sub.add_parser("tianti", help="抓涨停天梯（按连板梯队分组的个股 + 题材汇总）")
    p.add_argument("--date", help="单个日期 YYYY-MM-DD")
    p.add_argument("--dates", help="多个日期，逗号分隔")
    p.add_argument("--from", dest="date_from", help="区间起始日期 YYYY-MM-DD（含）")
    p.add_argument("--to", dest="date_to", help="区间结束日期（默认今天）")
    p.add_argument("--skip-weekend", action="store_true", help="区间模式跳过周末")
    p.add_argument("--out", required=True, help="输出目录（个股/题材两个 CSV，按日期去重追加）")
    p.set_defaults(func=cmd_tianti)

    p = sub.add_parser("pmld", help="抓盘面亮点（标签+个股+题材+描述，Date 真回溯）")
    p.add_argument("--date", help="单个日期 YYYY-MM-DD")
    p.add_argument("--dates", help="多个日期，逗号分隔")
    p.add_argument("--from", dest="date_from", help="区间起始日期 YYYY-MM-DD（含）")
    p.add_argument("--to", dest="date_to", help="区间结束日期（默认今天）")
    p.add_argument("--skip-weekend", action="store_true", help="区间模式跳过周末")
    p.add_argument("--st", default="100", help="返回条数上限（默认 100，抓包原值 20）")
    p.add_argument("--out", required=True, help="输出目录（pmsl_pmld.csv，按日期去重追加）")
    p.set_defaults(func=cmd_pmld)

    p = sub.add_parser("weather", help="抓风向标历史（HisWeatherVane：向上/向下各3只+题材，Day 真回溯）")
    p.add_argument("--date", help="单个日期 YYYY-MM-DD")
    p.add_argument("--dates", help="多个日期，逗号分隔")
    p.add_argument("--from", dest="date_from", help="区间起始日期 YYYY-MM-DD（含）")
    p.add_argument("--to", dest="date_to", help="区间结束日期（默认今天）")
    p.add_argument("--skip-weekend", action="store_true", help="区间模式跳过周末")
    p.add_argument("--out", required=True, help="输出目录（weather_vane.csv，按日期去重追加）")
    p.set_defaults(func=cmd_weather)

    p = sub.add_parser("avgprice", help="平均股价(SH880003)当日分时：涨跌幅分档+最高/昨收，落盘CSV（仅当日不可回溯）")
    p.add_argument("--stock", help="指数代码（默认 SH880003 平均股价）")
    p.add_argument("--date", help="仅用于核对：接口不支持指定日期，返回的一定是最近交易日")
    p.add_argument("--out", help="分时明细 CSV 输出路径（241 点）")
    p.set_defaults(func=cmd_avgprice)

    p = sub.add_parser("kline", help="指数K线（默认SH880003日K）：Type切d/w/m/5/30/60，历史可回溯，--date定位指定日")
    p.add_argument("--type", default="d", choices=["d", "w", "m", "5", "30", "60"], help="周期：d日/w周/m月/5/30/60分钟（默认 d）")
    p.add_argument("--stock", help="指数代码（默认 SH880003 平均股价）")
    p.add_argument("--st", default="600", help="取多少根K线（默认600，st=2000 可取 2020-01 至今）")
    p.add_argument("--date", help="定位指定日期 YYYY-MM-DD（从序列里找，非传给服务端）")
    p.add_argument("--out", help="K线明细 CSV 输出路径")
    p.set_defaults(func=cmd_kline)

    p = sub.add_parser("emotion", help="板块情绪分析（ima框架）：最近N天每天最强题材(按开盘啦强度值)+情绪状态+周期阶段")
    p.add_argument("--days", type=int, default=5, help="回溯交易日数（默认5）")
    p.add_argument("--date", help="结束交易日 YYYY-MM-DD（默认最近交易日）")
    p.add_argument("--top", type=int, default=8, help="每天取涨停天梯前N个题材候选算强度（默认8）")
    p.add_argument("--out", help="CSV 输出路径（每天一行）")
    p.set_defaults(func=cmd_emotion)

    p = sub.add_parser("watch", help="板块关注池分析：N天窗强度>5000或涨停>=5入选(只分析这些)+启动日→复盘日累计涨停")
    p.add_argument("--date", help="复盘日 YYYY-MM-DD（默认今天）")
    p.add_argument("--days", type=int, default=3, help="N 天入选窗口（默认3）")
    p.add_argument("--lookback", type=int, default=22, help="近1月明细交易日数（默认22）")
    p.add_argument("--strength-min", type=float, default=5000, help="强度阈值 >（默认5000）")
    p.add_argument("--zt-min", type=int, default=5, help="涨停阈值 >=（默认5）")
    p.add_argument("--refresh", action="store_true", help="强制重取接口（忽略缓存）")
    p.add_argument("--out", help="明细 CSV 路径（每天一行）")
    p.add_argument("--summary-out", help="汇总 CSV 路径（每板块一行，含累计涨停）")
    p.add_argument("--stock-out", help="个股涨停明细 CSV 路径（启动日→复盘日每板块涨停个股+连板）")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("mainline", help="主线判定（ima 两层漏斗：容量门槛+6项12分）：≥9且容量过判主线并给确认日")
    p.add_argument("--date", help="复盘日 YYYY-MM-DD（默认今天）")
    p.add_argument("--days", type=int, default=3, help="入选窗口 N 天（默认3）")
    p.add_argument("--lookback", type=int, default=22, help="回溯交易日数（默认22）")
    p.add_argument("--strength-min", type=float, default=5000, help="入选强度阈值 >（默认5000）")
    p.add_argument("--zt-min", type=int, default=5, help="入选涨停阈值 >=（默认5）")
    p.add_argument("--codes", help="只评指定板块(逗号分隔)，跳过筛选")
    p.add_argument("--refresh", action="store_true", help="强制重取接口（忽略缓存）")
    p.add_argument("--out", help="主线打分 CSV 路径")
    p.add_argument("--cap-ratio", type=float, default=8.0, help="容量①占全市场比例门槛%%（默认8）")
    p.add_argument("--cap-amt", type=float, default=300.0, help="容量②日均成交额门槛亿（默认300）")
    p.add_argument("--cap-leader", type=float, default=30.0, help="容量③龙头成交额门槛亿（默认30，软提示）")
    p.add_argument("--no-cap", action="store_true", help="跳过容量门槛只看分数（调试用）")
    p.add_argument("--end", action="store_true", help="判定主线健康度与结束点")
    p.add_argument("--end-out", help="健康度/结束点 CSV 路径")
    p.set_defaults(func=cmd_mainline)

    p = sub.add_parser("lineend", help="主线健康度&结束点（ima《怎么判断主线结束》）：找主线终结日")
    p.add_argument("--date", help="复盘日 YYYY-MM-DD（默认今天）")
    p.add_argument("--days", type=int, default=3, help="入选窗口 N 天（默认3）")
    p.add_argument("--lookback", type=int, default=22, help="回溯交易日数（默认22）")
    p.add_argument("--strength-min", type=float, default=5000)
    p.add_argument("--zt-min", type=int, default=5)
    p.add_argument("--codes", help="只评指定板块(逗号分隔)，跳过筛选")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--end-out", help="健康度/结束点 CSV 路径")
    p.set_defaults(func=cmd_lineend)

    p = sub.add_parser("lineage", help="主线生命周期报告：确认→终结全过程+结束归因+可视化HTML")
    p.add_argument("--date", help="复盘日 YYYY-MM-DD（默认今天）")
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--lookback", type=int, default=22)
    p.add_argument("--strength-min", type=float, default=5000)
    p.add_argument("--zt-min", type=int, default=5)
    p.add_argument("--codes", help="只出指定板块(逗号分隔)")
    p.add_argument("--all", action="store_true", help="出全部主线（含未终结），默认只看已终结")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--out", help="逐日快照 CSV 路径")
    p.add_argument("--html", help="可视化 HTML 报告路径")
    p.set_defaults(func=cmd_lineage)

    p = sub.add_parser("loss", help="涨停池亏钱效应：上过涨停池的票后来杀跌/跌停了多少")
    p.add_argument("--date", help="复盘日 YYYY-MM-DD（默认今天）")
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--lookback", type=int, default=22, help="涨停池/杀跌回溯交易日数（默认22）")
    p.add_argument("--strength-min", type=float, default=5000)
    p.add_argument("--zt-min", type=int, default=5)
    p.add_argument("--codes", help="只看指定板块(逗号分隔)")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--out", help="亏钱效应明细 CSV 路径")
    p.add_argument("--summary-out", help="亏钱效应逐日汇总 CSV 路径（惯性对比用：每日涨停池杀跌/跌停家数）")
    p.set_defaults(func=cmd_loss)

    p = sub.add_parser("profit", help="赚钱效应：ima 三层体系+综合打分卡（全市场/短线接力，逐日可回溯）")
    p.add_argument("--date", help="复盘日 YYYY-MM-DD（默认今天）")
    p.add_argument("--days", type=int, default=5, help="回溯交易日数（默认5，ima建议看3-5天趋势）")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--out", help="逐日打分 CSV 路径")
    p.set_defaults(func=cmd_profit)

    p = sub.add_parser("indices", help="四大指数当日涨跌幅（zs_kline 换 StockID 兜底，免等 index_data 入库）")
    p.add_argument("--date", required=True, help="复盘日 YYYY-MM-DD")
    p.add_argument("--st", default="10", help="取最近K线根数（默认10）")
    p.add_argument("--out", help="指数涨跌幅 CSV 路径")
    p.add_argument("--refresh", action="store_true")
    p.set_defaults(func=cmd_indices)

    p = sub.add_parser("sync", help="数据同步：板块分析(watch)结果→通达信自定义板块，成分股按入库以来涨幅降序")
    p.add_argument("--date", required=True, help="复盘日 YYYY-MM-DD")
    p.add_argument("--summary", required=True, help="watch 板块关注池汇总CSV")
    p.add_argument("--stocks", required=True, help="watch 个股涨停明细CSV(--stock-out)")
    p.add_argument("--apply", action="store_true", help="写入通达信 blocknew（强制，需先关闭客户端）；否则只导出预览")
    p.add_argument("--auto", action="store_true",
                   help="复盘默认模式：始终写 .blk 成分；客户端未运行才连 cfg/clr 索引一起更新，运行中则跳过索引并提示")
    p.add_argument("--detail-out", dest="detail_out", help="涨幅明细 CSV 输出路径")
    p.add_argument("--out", help="预览导出目录（默认 skill/fx_blk_out）")
    p.add_argument("--no-dist", dest="no_dist", action="store_true",
                   help="跳过末尾的涨跌分布 7 档抓取留档（2026-12-14 起默认附带）")
    p.set_defaults(func=cmd_sync)

    # 允许全局参数写在子命令之后（argparse 默认只认子命令前的位置）。
    # 用 SUPPRESS 避免子解析器的默认值覆盖父解析器已解析出的值。
    for sp in sub.choices.values():
        sp.add_argument("--cn", action="store_true", default=argparse.SUPPRESS,
                        help="CSV 表头/输出改用中文全名")
        sp.add_argument("--encoding", choices=["utf-8-sig", "gbk", "utf-8"],
                        default=argparse.SUPPRESS, help="CSV 编码")
        sp.add_argument("--sleep", type=float, default=argparse.SUPPRESS, help="请求间隔秒数")
        sp.add_argument("--config", default=argparse.SUPPRESS, help="凭据 JSON 路径")
        sp.add_argument("--legacy-domain", action="store_true", default=argparse.SUPPRESS,
                        help="临时回退到旧主域 longhuvip.com")
        sp.add_argument("-v", "--verbose", action="store_true", default=argparse.SUPPRESS,
                        help="打印请求参数")

    args = ap.parse_args(argv)
    try:
        return args.func(args) or 0
    except KPLApiError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n[中断] 已停止", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
