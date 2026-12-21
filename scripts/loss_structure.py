#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""亏钱结构每日固化：三路负向数据源按题材归并，落盘留档 + 输出复盘正文一行。

用户 2026-12-18 定稿：跌停去 ST、风向标主要看题材。三路负向源全部走开盘啦：
  1) 大幅回撤 sharp_withdrawal（his，Day 可回溯+Is_New=1，带题材串、当日回撤%、涨跌幅）
  2) 杀跌明细 pmld 标签属性=0（his，Date 可回溯，带题材名、标签、描述）
  3) 风向标向下 HisWeatherVane（his，Day 可回溯，bottom 向下3只带题材）——2026-12-18
     用户抓包命中历史接口，取代 home 当日 CWeatherVaneList.XD，**历史全可回溯**；
     实测 12-17 bottom 与当日 home XD 逐字一致（同源），11-05~12-17 各日 Day 回显正确。看题材。
  4) 去ST跌停家数：优先级 --dt-n > --profit-csv（读「实际跌停家数」列）> home 当日 tDieTing
     （caliber 第2条：收盘价=跌停价、去 ST；三处实测同值，12-17=8）

落盘（默认写到 --out）：
  loss_D.csv              当日三源明细（来源/题材/代码/名称/幅度/标签/描述）
  loss_struct_D.txt       当日复盘正文一行（▸ 亏钱结构：…）
  loss_struct_archive.csv 跨日累积台账（每日一行，按日去重追加；固定写 data/loss_archive/）

用法：
  python loss_structure.py --date 2026-12-17 --dt-n 58 --out <复盘目录>/loss/
  python loss_structure.py --date 2026-12-17 --out <复盘目录>/loss/   # 当日不传 dt-n 则 home 取

纪律：只读当日事实、不预测；题材按"去重股票数"计数（同一只票多题材各计 1、同题材同票只计 1）；
      三源均按 Day 回溯、历史全可回溯（风向标 2026-12-18 起改走 HisWeatherVane 历史接口）；
      取数失败标缺失不编数。
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import date as _date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kpl_client import KPLClient, load_config  # noqa: E402

# 亏钱结构归档目录：默认落在项目 data/ 下，可用环境变量覆盖到任意位置（2026-12-21 开源改造）
ARCHIVE_DIR = os.environ.get(
    "KPL_LOSS_ARCHIVE_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "loss_archive"),
)
SEP_CHARS = ("、", ",", "，", "/", "|")


def _today_str() -> str:
    return _date.today().isoformat()


def _split_themes(s: str) -> list[str]:
    """题材串拆分成题材列表（顿号/逗号/斜杠分隔），去空去重保序。"""
    if not s:
        return []
    t = str(s)
    for ch in SEP_CHARS:
        t = t.replace(ch, "|")
    out, seen = [], set()
    for x in t.split("|"):
        x = x.strip()
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _write_csv(path: str, rows: list[dict]):
    if not rows:
        return False
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    cols: list[str] = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return True


def _append_archive(path: str, row: dict):
    """按日期去重追加一行（同日重写，不同日追加）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    key = row.get("日期", "")
    rows = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as f:
            rows = [r for r in csv.DictReader(f) if r.get("日期") != key]
    cols = list(row.keys())
    rows.append(row)
    rows.sort(key=lambda r: r.get("日期", ""))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _dt_count_from_home(c: KPLClient):
    """当日去ST跌停家数（home 打板核心 tDieTing，去ST口径）。"""
    try:
        b = c.home_getinfo_blocks()
        core = b.get("打板核心") or {}
        v = core.get("跌停家数")
        return (b.get("日期"), None if v in (None, "") else v)
    except Exception:
        return (None, None)


def build(date_str: str, dt_n, out_dir: str, archive: str) -> dict:
    c = KPLClient(load_config())
    detail: list[dict] = []
    # 题材 -> {代码: 名称}（去重计数用）
    theme_stocks: dict[str, dict[str, str]] = {}
    themes_down: list[str] = []
    missing: list[str] = []
    home_date = None

    def add(theme, code, name):
        if not theme:
            return
        theme_stocks.setdefault(theme, {})[code] = name

    # 1) 大幅回撤（可回溯）
    try:
        rows, num = c.sharp_withdrawal_rows(date_str)
        for r in rows:
            code = str(r.get("股票代码", ""))
            name = r.get("股票名称", "")
            for th in _split_themes(r.get("题材", "")):
                add(th, code, name)
            detail.append({
                "日期": date_str, "来源": "大幅回撤", "题材串": r.get("题材", ""),
                "股票代码": code, "股票名称": name,
                "幅度": r.get("当日涨跌幅", ""), "回撤": r.get("当日回撤", ""),
                "标签": "", "描述": "",
            })
    except Exception as e:
        missing.append(f"大幅回撤({str(e)[:30]})")

    # 2) 杀跌明细 pmld（可回溯，标签属性=0）
    try:
        prows = c.pmld_rows(date_str, st="100")
        for r in prows:
            if str(r.get("标签属性")) != "0":
                continue
            code = str(r.get("股票代码", ""))
            name = r.get("股票名称", "")
            th = r.get("题材名称", "")
            add(th, code, name)
            detail.append({
                "日期": date_str, "来源": "杀跌明细", "题材串": th,
                "股票代码": code, "股票名称": name,
                "幅度": "", "回撤": "", "标签": r.get("亮点标签", ""),
                "描述": r.get("亮点描述", ""),
            })
    except Exception as e:
        missing.append(f"杀跌明细({str(e)[:30]})")

    # 3) 风向标向下 HisWeatherVane（Day 可回溯，bottom 向下3只，看题材）
    #    2026-12-18 用户抓包命中历史接口，取代 home 当日接口；11-05~12-17 实测回显正确。
    try:
        vrows = c.weather_vane_rows(date_str)
        down = [r for r in vrows if r.get("方向") == "向下"]
        for r in down:
            code = str(r.get("股票代码", ""))
            name = r.get("股票名称", "")
            th = r.get("题材", "")
            add(th, code, name)
            if th and th not in themes_down:
                themes_down.append(th)
            detail.append({
                "日期": date_str, "来源": "风向标向下", "题材串": th,
                "股票代码": code, "股票名称": name,
                "幅度": r.get("涨跌幅", ""), "回撤": "", "标签": "",
                "描述": "风向标向下",
            })
    except Exception as e:
        missing.append(f"风向标({str(e)[:30]})")

    # 去ST跌停兜底：home 当日实时（仅当 home 回显日期==复盘日才用，历史日不冒充）
    if dt_n in (None, ""):
        home_date, home_dt = _dt_count_from_home(c)
        if home_date == date_str and home_dt not in (None, ""):
            dt_n = home_dt
    if dt_n in (None, ""):
        missing.append("去ST跌停家数(未提供且home未取到)")

    # 题材按去重股票数排序
    ranked = sorted(theme_stocks.items(), key=lambda kv: -len(kv[1]))
    ranked = [(th, codes) for th, codes in ranked if th]

    # 组装一行文本（读数 → 强弱定位，不预测）
    dt_txt = f"去ST跌停{dt_n}家" if dt_n not in (None, "") else "去ST跌停缺失"
    if ranked:
        theme_txt = "·".join(f"{th}{len(codes)}" for th, codes in ranked[:6])
        top3 = sum(len(codes) for _, codes in ranked[:3])
        allcnt = sum(len(codes) for _, codes in ranked)
        conc = f"前三占{top3}/{allcnt}只→负向集中" if allcnt and top3 / allcnt >= 0.5 else "负向分散"
    else:
        theme_txt = "无"
        conc = "负向数据缺失"
    fx_txt = "/".join(themes_down) if themes_down else "无"
    miss_txt = ("｜缺：" + ",".join(missing)) if missing else ""
    line = f"▸ 亏钱结构：{dt_txt}｜负向题材(去重股票数)：{theme_txt}｜风向标向下：{fx_txt} → {conc}{miss_txt}"

    # 落盘
    os.makedirs(out_dir, exist_ok=True)
    loss_csv = os.path.join(out_dir, f"loss_{date_str.replace('-', '')}.csv")
    _write_csv(loss_csv, detail)
    txt_path = os.path.join(out_dir, f"loss_struct_{date_str.replace('-', '')}.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(line + "\n")
    _append_archive(archive, {
        "日期": date_str, "去ST跌停家数": dt_n, "负向题材(去重股票数)": theme_txt,
        "风向标向下题材": fx_txt, "集中度": conc, "缺失": ",".join(missing), "正文行": line,
    })

    return {"line": line, "detail": len(detail), "csv": loss_csv,
            "txt": txt_path, "archive": archive, "missing": missing}


def main():
    ap = argparse.ArgumentParser(description="亏钱结构每日固化（三路负向源按题材归并）")
    ap.add_argument("--date", default=_today_str(), help="复盘日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--dt-n", default=None, help="去ST跌停家数（最高优先级）")
    ap.add_argument("--profit-csv", default=None,
                    help="赚钱效应CSV（含「实际跌停家数」列）——复盘流程传入，历史日也能取去ST跌停")
    ap.add_argument("--out", required=True, help="输出目录（loss_D.csv / loss_struct_D.txt）")
    ap.add_argument("--archive", default=os.path.join(ARCHIVE_DIR, "loss_struct_archive.csv"),
                    help="跨日累积台账路径")
    args = ap.parse_args()
    dt_n = int(args.dt_n) if args.dt_n not in (None, "") else None
    # 次级来源：赚钱CSV「实际跌停家数」（去ST，历史可回溯）
    if dt_n is None and args.profit_csv and os.path.isfile(args.profit_csv):
        try:
            with open(args.profit_csv, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    if r.get("日期") == args.date:
                        # profit.py 列名 2026-12-16 起为「跌停家数(去ST)」，兼容旧名「实际跌停家数/实际跌停」
                        v = (r.get("跌停家数(去ST)") or r.get("实际跌停家数")
                             or r.get("实际跌停") or r.get("跌停家数"))
                        if v not in (None, ""):
                            dt_n = int(float(v))
                        break
        except Exception:
            pass
    res = build(args.date, dt_n, args.out, args.archive)
    print(res["line"])
    print(f"[OK] 明细 {res['detail']} 条 -> {res['csv']}")
    print(f"[OK] 正文行 -> {res['txt']}")
    print(f"[OK] 累积台账 -> {res['archive']}")


if __name__ == "__main__":
    main()
