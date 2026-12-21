#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
板块局部赚钱效应打分卡（ima《局部赚钱效应打分卡》，2026-12-15 定稿；2026-12-16 移至第三块板块）

复盘第三块「板块」的收尾项（2026-12-16 用户定：从第四块赚钱效应移回板块块）：
按板块拆碎看「钱在哪个题材里能赚」。给复盘第三块出现的板块逐块打五项分，每项 0~2。

分母统一为 10：缺失项不推算、按 0 计分并标「缺X」，保证板块间分数可比（不再出现 6/10 与 2/8 混用）。

五项（各 0~2，总分 10）——数据源全部实测可取（2026-12-15 打通）：
  ①涨停家数        limit_reason_his 按板块 ZSCode/num（当日该题材封住涨停数）
  ②7%以上家数排名  stock_range(全市场个股涨幅榜) 遍历涨幅≥7%、按题材串拆分计数、跨题材排名
  ③最高连板+梯队   limit_reason_his 的 StockList 连板数（华新精科4板等）
  ④板块炸板率      broken_stocks_all(破板76只按题材) → 破板/(封板+破板)
  ⑤分歧日资金维护  pmsl_pmld 盘面亮点标签属性（2=弱转强/领先身位，0=权重杀跌）

阈值（2026-12-15 按 ima 文章示范反推，非文章明文，可按需调）：
  ①涨停家数：≥5家=2 / 3~4家=1 / ≤2家=0
  ②7%家数排名：全市场题材榜 前3=2 / 4~10=1 / >10或0家=0
  ③梯队：有高度且层数连续(4/2/1)=2 / 有高度但断档=1 / 无涨停=0
  ④炸板率：<20%=2 / 20~40%=1 / ≥40%=0（无封板无破板记缺失）
  ⑤资金：全属性2(弱转强/领先身位)=2 / 混合=1 / 含权重杀跌(属性0)=0（无标签记缺失）

板块列表：默认读 --boards JSON（section_plate.py --json-out 产出），保证与复盘第三块
「正文出现的板块」完全一致；也可 --names 直接给板块名（逗号分隔）。

终端默认只输出一行正文用：`        ▸ 板块赚钱效应：机器人概念 6、电力 2`（分母10省略、0分不列、全0写「无」）；
逐项明细见 --out CSV（--verbose 终端也打明细）。

用法：
  python section_plate.py --date 2026-12-14 --json-out boards.json
  python sector_profit.py --date 2026-12-14 --boards boards.json
  python sector_profit.py --date 2026-12-14 --names 机器人概念,DeepSeek,酿酒
"""
import argparse
import csv
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from kpl_client import KPLClient, load_config  # noqa: E402

# ---- 阈值常量（按文章示范反推，非明文，可按需调整）----
ZT_HIGH, ZT_MID = 5, 3          # ①涨停家数
RANK_HIGH, RANK_MID = 3, 10     # ②7%家数排名
BREAK_GOOD, BREAK_MID = 20, 40  # ④炸板率(%)，越小越好

# 题材串别名：接口里题材串用词与板块名不完全一致（酿酒板块→白酒个股）
THEME_ALIAS = {
    "酿酒": ["酿酒", "白酒"],
    "人工智能(DeepSeek)": ["DeepSeek", "人工智能"],
    "机器人概念": ["机器人概念", "机器人"],
}


def theme_keys(name):
    """板块名 → 题材串匹配关键词集合。"""
    keys = {name}
    for alias in THEME_ALIAS.get(name, []):
        keys.add(alias)
    return list(keys)


def hit_theme(theme_str, name):
    """题材串是否命中板块（含别名）。"""
    ts = str(theme_str or "")
    return any(k in ts for k in theme_keys(name))


def fetch_inputs(c, date):
    """一次抓齐五项所需数据。单个接口失败不中断，记 None 由打分处标缺失。

    broken_stocks_all 已内置当日 his→hq 兜底；其余 his 接口当日未入库时会失败，
    对应打分项（①/③ 或 ⑤）记缺失，其余项照常出分——遵循「缺数据不硬凑」。
    """
    def safe(fn, label):
        try:
            return fn()
        except Exception as e:
            print(f"[WARN] {label} 取数失败，对应项记缺失：{type(e).__name__} {str(e)[:80]}")
            return None

    lr = safe(lambda: c.call("limit_reason_his", Date=date, st="1000"), "①③涨停/梯队")          # ①③
    sr = safe(lambda: c.call("stock_range", DStart=date, DEnd=date,              # ②
                Type="2", Index="0", st="6000", Order="1"), "②7%家数")
    bk = safe(lambda: c.broken_stocks_all(date), "④破板")                         # ④
    pm = safe(lambda: c.call("pmsl_pmld", Date=date, st="100"), "⑤盘面亮点")       # ⑤
    return lr, sr, bk, pm


def count7_by_theme(stock_rows):
    """②全市场涨幅≥7%个股，按题材串拆分计数 → {题材: 家数}。"""
    cnt = Counter()
    for x in stock_rows:
        if isinstance(x[3], (int, float)) and x[3] >= 7:
            for t in str(x[10] or "").split("、"):
                if t.strip():
                    cnt[t.strip()] += 1
    return cnt


def rank_of(cnt, name):
    """板块在 7%家数榜的排名（同名题材取最大计数位次）。返回(家数, 排名, 榜长)。"""
    ranked = sorted(cnt.items(), key=lambda z: -z[1])
    keys = theme_keys(name)
    best_n, best_rank = 0, None
    for i, (t, n) in enumerate(ranked, 1):
        if t in keys and n > best_n:
            best_n, best_rank = n, i
    return best_n, best_rank, len(ranked)


def score_board(name, code, lr, sr, bk, pm, cnt7, missing=None):
    """给单个板块打五项分，返回 dict（含每项数值+分+依据）。

    missing 为取数失败的接口集合（①/②/③/④/⑤），对应项强制记缺失——
    尤其④破板取数失败不能当破板0（会算出炸板率0%误给2分）。
    """
    missing = missing or set()
    lr = lr or {"list": []}
    bk = bk or []
    pm = pm or {"List": []}
    # ①涨停家数 + ③梯队：limit_reason_his 先按 ZSCode 精确匹配，退而按 ZSName/题材串
    board = None
    for b in (lr.get("list") or []):
        if code and str(b.get("ZSCode")) == str(code):
            board = b
            break
    if board is None:
        for b in (lr.get("list") or []):
            if hit_theme(b.get("ZSName") or "", name):
                board = b
                break
    zt_cnt = int(board.get("num") or 0) if board else 0
    stocklist = (board or {}).get("StockList") or []
    # 按题材串再补一遍（有的个股题材串带板块名但被归到别的板块）
    matched_stocks = []
    for s in stocklist:
        if hit_theme(s[11] if len(s) > 11 else "", name):
            matched_stocks.append(s)
    if matched_stocks:
        zt_cnt = max(zt_cnt, len(matched_stocks))

    s1 = 2 if zt_cnt >= ZT_HIGH else (1 if zt_cnt >= ZT_MID else 0)

    # ③梯队：连板数集合（列10），最高连板 + 层数连续性
    levels = sorted({int(s[10]) for s in matched_stocks
                     if len(s) > 10 and isinstance(s[10], (int, float)) and s[10] > 0})
    max_lb = max(levels) if levels else 0
    if not levels:
        s3, s3_note = 0, "无涨停梯队"
    elif max_lb >= 3 and all(x in levels for x in range(1, max_lb + 1)):
        s3, s3_note = 2, f"梯队连续(最高{max_lb}板)"
    elif max_lb >= 3:
        s3, s3_note = 1, f"有高度{max_lb}板但断档"
    else:
        s3, s3_note = 1 if max_lb >= 2 else 0, f"最高{max_lb}板"

    # ②7%以上家数排名
    n7, r7, rlen = rank_of(cnt7, name)
    if n7 == 0:
        s2, s2_note = 0, "0家"
    elif r7 is not None and r7 <= RANK_HIGH:
        s2, s2_note = 2, f"{n7}家·全市场第{r7}"
    elif r7 is not None and r7 <= RANK_MID:
        s2, s2_note = 1, f"{n7}家·第{r7}"
    else:
        s2, s2_note = 0, f"{n7}家·第{r7}" if r7 else f"{n7}家"

    # ④炸板率：破板数按题材串统计（含别名）；封板数用①zt_cnt。
    #   ⚠️ 若该板块当日零封板(zt_cnt=0)，炸板率无意义，记缺失——避免白酒1只破板被误算成
    #   酿酒"1/1=100%"（酿酒板块 num=0、无对应封板，破板接口的"白酒"是另一题材归类）。
    if zt_cnt == 0:
        s4, s4_note = None, "无封板(不计算)"
    else:
        bk_cnt = sum(1 for x in bk if hit_theme(x.get("题材串") or "", name))
        denom = zt_cnt + bk_cnt
        rate = bk_cnt / denom * 100
    if zt_cnt == 0:
        pass
    elif rate < BREAK_GOOD:
        s4, s4_note = 2, f"{bk_cnt}/{denom}={rate:.1f}%"
    elif rate < BREAK_MID:
        s4, s4_note = 1, f"{bk_cnt}/{denom}={rate:.1f}%"
    else:
        s4, s4_note = 0, f"{bk_cnt}/{denom}={rate:.1f}%"

    # ⑤分歧日资金维护：pmsl_pmld 按 ZSName 命中板块，看标签属性
    attrs = []
    tag_names = []
    for item in (pm.get("List") or []):
        zs = str(item.get("ZSName") or "")
        if hit_theme(zs, name):
            a = item.get("TagShuXing")
            if a is not None:
                attrs.append(a)
                tag_names.append(item.get("TagName") or "")
    if not attrs:
        s5, s5_note = None, "无盘面标签"
    elif all(a == 2 for a in attrs):
        s5, s5_note = 2, "全线弱转强/领先身位"
    elif 0 in attrs:
        s5, s5_note = 0, "含权重杀跌(属性0)"
    else:
        s5, s5_note = 1, "标签混合"

    # 取数失败的接口 → 对应项强制记缺失（覆盖上面算出的分，避免 0 分/误给满分）
    for m in missing:
        if m == "①":
            s1 = None
        elif m == "②":
            s2, s2_note = None, "取数失败"
        elif m == "③":
            s3, s3_note = None, "取数失败"
        elif m == "④":
            s4, s4_note = None, "取数失败"
        elif m == "⑤":
            s5, s5_note = None, "取数失败"

    scores = [s1, s2, s3, s4, s5]
    # 分母统一 /10：缺失项按 0 计分（不推算），另标缺失项供说明
    return {
        "板块": name, "代码": code,
        "①涨停家数": (zt_cnt, s1), "②7%家数排名": (s2_note, s2),
        "③最高连板+梯队": (s3_note, s3), "④板块炸板率": (s4_note, s4),
        "⑤分歧日资金维护": (s5_note, s5),
        "总分": sum(s for s in scores if s is not None), "满分": 10,
        "缺失项": [k for k, v in zip("①②③④⑤", scores) if v is None],
        "_attrs": attrs, "_tags": tag_names,
    }


def load_boards(args):
    if args.boards:
        with open(args.boards, encoding="utf-8") as f:
            return [(b["name"], b.get("code", "")) for b in json.load(f)["boards"]]
    if args.names:
        return [(n.strip(), "") for n in args.names.split(",") if n.strip()]
    raise ValueError("需指定 --boards 或 --names")


def run(args):
    c = KPLClient(load_config(None))
    boards = load_boards(args)
    lr, sr, bk, pm = fetch_inputs(c, args.date)
    # 取数失败的接口集合 → 传进打分处标缺失
    missing = set()
    if lr is None:
        missing |= {"①", "③"}
    if sr is None:
        missing.add("②")
    if bk is None:
        missing.add("④")
    if pm is None:
        missing.add("⑤")
    cnt7 = count7_by_theme((sr or {}).get("List") or [])

    results = [score_board(name, code, lr, sr, bk, pm, cnt7, missing) for name, code in boards]
    results.sort(key=lambda r: -r["总分"])

    # 2026-12-16 用户定：正文只出一行「▸ 板块赚钱效应：板块 分子、…」——分母固定 10 故省略，0 分不显示。
    # 逐项明细仍在 --out CSV 里。可用 --verbose 在终端看逐项明细。
    pos = [r for r in results if r["总分"] > 0]
    line = ("、".join(f"{r['板块']} {r['总分']}" for r in pos)) if pos else "无"
    print(f"        ▸ 板块赚钱效应：{line}")
    if args.verbose:
        for r in results:
            miss = ("（缺" + "".join(r["缺失项"]) + "）") if r["缺失项"] else ""
            print(f"  [明细] {r['板块']}｜"
                  f"①{r['①涨停家数'][0]}家({r['①涨停家数'][1]}) "
                  f"②{r['②7%家数排名'][0]}({r['②7%家数排名'][1]}) "
                  f"③{r['③最高连板+梯队'][0]}({r['③最高连板+梯队'][1]}) "
                  f"④{r['④板块炸板率'][0]}({r['④板块炸板率'][1]}) "
                  f"⑤{r['⑤分歧日资金维护'][0]}({r['⑤分歧日资金维护'][1]}) "
                  f"→ {r['总分']}/10{miss}")

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["日期", "板块", "代码", "①涨停家数", "①分", "②7%家数排名", "②分",
                        "③梯队", "③分", "④炸板率", "④分", "⑤资金维护", "⑤分",
                        "总分", "满分", "缺失项"])
            for r in results:
                w.writerow([args.date, r["板块"], r["代码"],
                            r["①涨停家数"][0], r["①涨停家数"][1],
                            r["②7%家数排名"][0], r["②7%家数排名"][1],
                            r["③最高连板+梯队"][0], r["③最高连板+梯队"][1],
                            r["④板块炸板率"][0], r["④板块炸板率"][1],
                            r["⑤分歧日资金维护"][0], r["⑤分歧日资金维护"][1],
                            r["总分"], r["满分"], "".join(r["缺失项"])])
        print(f"[OK] -> {args.out}")


def main():
    ap = argparse.ArgumentParser(description="板块局部赚钱效应打分卡（ima 五项×0-2）")
    ap.add_argument("--date", required=True, help="复盘日 YYYY-MM-DD（历史日；当日 his 未入库会失败）")
    ap.add_argument("--boards", default="", help="板块列表JSON（section_plate.py --json-out 产出）")
    ap.add_argument("--names", default="", help="板块名逗号分隔（与 --boards 二选一）")
    ap.add_argument("--out", default="", help="逐项CSV输出路径")
    ap.add_argument("--verbose", action="store_true", help="终端额外打印逐项明细")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
