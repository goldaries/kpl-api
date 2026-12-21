#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
复盘「三 板块」块（2026-12-09 定稿，2026-12-13 加谱系定位，2026-12-15 两分支格式对齐）：纯结论、无推理。

  分支1（二选一）：有主线（mainline 总分≥9 且容量门槛过 且【未结束】）→ 主线：<题材(分)、…>
                  无主线 → 今日无主线 + 当日最强题材：<题材（涨停家数）>（当日强度第一 today_top[0]）
  分支2（两分支都显示）：近3日综合 Top3（短线三维：宽度/高度/强度，见下）
  末尾：谱系定位 + 盘面亮点——都只针对上面分支1/分支2出现的板块；主线已单列，不重复归类。

2026-12-15 调整（用户定）：两分支统一格式——有主线去掉「今日最强题材」行、两分支都加「近3日综合 Top3」；
谱系定位与盘面亮点都收敛到「上面出现过的板块」，不再对全部入选板块展开。

⚠️ 主线结束即不再显示（用户 2026-12-09 定）：先用 lineend 口径过滤——
   ①end_point 确认已终结（结束点非空）→ 剔除；
   ②复盘日健康分≤3（"终结·撤离"档）→ 剔除。
   只有「结束点为空 且 复盘日健康分>3」的主线才算仍在运行、进"有主线"分支。

⚠️ 综合最强用短线三维、不再用3日强度合计（用户 2026-12-09 定）：
   宽度＝板块梯队是否完整（连板层数：≥3层=2 / 2层=1 / 1层=0）
   高度＝板块内最高连板是否打开上升空间（≥4板=2 / 3板=1 / ≤2板=0）
   强度＝板块内是否存在一字板（≥2只=2 / 1只=1 / 0只=0）
   取候选主题材在窗口内各交易日算三维，取**窗口内三维总分最高的那一天**（并列取较近一日），
   按总分→最高连板→一字板→该日涨停家数降序取 Top3。
   （2026-12-16 用户反馈修正：原「只取最近一个有涨停数据日」会让连续3天涨停前2、
     但当日全是首板的高标断板题材得 0 分落榜；如 12-15 机器人概念 13 家涨停全首板→0 分。）

较旧版移除：情绪状态五态、周期阶段四档、昨涨停表现、强度值显示。

全部复用 mainline.collect（含 sector_watch 缓存）抓取的数据，不额外取数；
强度值取 plate_history.List[1]（仅用于排序，不显示）；涨停家数取 zt_tianti.ZhuShuList；
短线三维取 zt_tianti.StockList（连板数/一字板）。

用法：
  python section_plate.py --date 2026-12-09
  python section_plate.py --date 2026-12-09 --refresh      # 忽略缓存重取
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import mainline as ML  # noqa: E402
import sector_watch as SW  # noqa: E402
from kpl_client import KPLClient, load_config  # noqa: E402

fmt = lambda d8: f"{d8[:4]}-{d8[4:6]}-{d8[6:]}"
fmtmd = lambda d8: f"{d8[4:6]}-{d8[6:]}"


def day_top3(ctx, d8):
    """某交易日按强度值降序的题材 Top3：[{name,strength,zt_cnt,code}, ...]（强度仅用于排序，不显示）。"""
    zt_by = ctx.get("zt_by_day", {})
    str_by = ctx.get("strength_by", {})
    name_of = ctx.get("name_of", {})
    items = []
    for code, zcnt in zt_by.get(d8, {}).items():
        s = str_by.get(code, {}).get(d8)
        nm = name_of.get(code, code)
        items.append({"name": nm, "strength": s, "zt_cnt": zcnt, "code": code})
    items.sort(key=lambda x: (x["strength"] is not None, x["strength"] or 0,
                              x["zt_cnt"] or 0), reverse=True)
    return items[:3]


def theme_structure(cache, c, d8):
    """某日各题材的个股结构：code -> {name, levels:set(连板层), max_lb, yizi(一字板数), cnt}。"""
    t = SW.cached_call(c, cache, "zt_tianti", Date=fmt(d8))
    res = {}
    for grp in (t.get("StockList") or []):
        for s in (grp or []):
            if not isinstance(s, (list, tuple)) or len(s) < 7:
                continue
            code = str(s[4]).strip()
            if not code:
                continue
            lb = s[2] if isinstance(s[2], int) else None
            yz = s[6]
            nm = str(s[5]).strip()
            r = res.setdefault(code, {"name": nm, "levels": set(), "max_lb": 0,
                                      "yizi": 0, "cnt": 0})
            r["cnt"] += 1
            if lb:
                r["levels"].add(lb)
                r["max_lb"] = max(r["max_lb"], lb)
            if yz == 1:
                r["yizi"] += 1
    return res


def short_score(st):
    """短线三维打分：返回 (宽度, 高度, 强度, 总分, 最高连板, 一字板数, 连板层数)。"""
    L = len(st["levels"])
    h = st["max_lb"]
    y = st["yizi"]
    w = 2 if L >= 3 else (1 if L == 2 else 0)
    gh = 2 if h >= 4 else (1 if h == 3 else 0)
    sy = 2 if y >= 2 else (1 if y == 1 else 0)
    return w, gh, sy, w + gh + sy, h, y, L


def composite_top3(ctx, days, cache, c):
    """近3日综合最强 Top3：短线三维（宽度/高度/强度），取候选主题材窗口内得分最高一天的三维排序。

    2026-12-16 修正：候选主题材在窗口内各交易日分别算三维，取总分最高的一天（并列取较近一日），
    不再只看最近一个有数据日（避免 3 日持续强、当日断板成首板潮的题材被清零落榜）。
    """
    # 候选 = 近3日每日Top3 的题材并集（保持出现顺序去重）
    cand, seen = [], set()
    for d8 in days:
        for t in day_top3(ctx, d8):
            if t["code"] not in seen:
                seen.add(t["code"])
                cand.append(t)
    # 预取各日结构
    struct_by_day = {d8: theme_structure(cache, c, d8) for d8 in days}
    ranked = []
    for t in cand:
        code = t["code"]
        # 窗口内逐日算三维，取总分最高的一天（并列取较近一日：逆序 + 严格 >）
        best = None
        for d8 in reversed(days):
            st = struct_by_day[d8].get(code)
            if not st or st["cnt"] <= 0:
                continue
            w, gh, sy, total, h, y, L = short_score(st)
            if best is None or total > best[0]:
                best = (total, d8, (w, gh, sy, total, h, y, L), st["cnt"])
        if not best:
            continue
        _, d8, (w, gh, sy, total, h, y, L), cnt = best
        ranked.append({"name": t["name"], "code": code, "w": w, "gh": gh, "sy": sy,
                       "total": total, "max_lb": h, "yizi": y, "levels": L,
                       "day": d8, "cnt": cnt})
    ranked.sort(key=lambda x: (x["total"], x["max_lb"], x["yizi"], x["cnt"]), reverse=True)
    return ranked[:3]


def focus_highlights(c, date_s, focus_codes):
    """按关注题材代码过滤当日盘面亮点（pmsl_pmld）：返回 [{name, highlights:[...], risks:[...]}]。
    标签属性：2=机会/1=中性/0=风险（人气股杀跌等）。亮点取 2/1，风险取 0。"""
    try:
        rows = c.pmld_rows(date_s, st="100")
    except Exception:
        return []
    by_code = {}
    for r in rows:
        code = str(r.get("题材代码") or "").strip()
        if code not in focus_codes:
            continue
        nm = str(r.get("题材名称") or "").strip()
        detail = str(r.get("亮点描述") or "").strip()
        # 去掉描述里重复的题材名前缀，读起来更短
        if nm and detail.startswith(nm):
            detail = detail[len(nm):].strip("，、 ")
        attr = r.get("标签属性")
        d = by_code.setdefault(code, {"name": nm, "highlights": [], "risks": []})
        (d["risks"] if attr == 0 else d["highlights"]).append(detail or r.get("股票名称", ""))
    # 按关注顺序输出
    out = []
    for code in focus_codes:
        if code in by_code:
            d = by_code[code]
            d["code"] = code          # 供谱系"退位活跃"判定复用（当日有无杀跌标签）
            out.append(d)
    return out


# ===== 板块谱系定位（ima《板块的完整分类谱系》9类 · 2026-12-13 用户加） =====
# 规则的五步优先级（ima《非主线谱系的简答判定标准》）：
#   容量门槛 → 持续性 → 高度与梯队 → 分歧抗跌 → 驱动属性。
# 只用可自动获取的数据（容量门槛/打分/涨停结构）；事件驱动④、超跌反弹⑥、独立逻辑⑦、
# 容量型趋势主线⑧依赖"驱动属性/前期跌幅/资金属性"，数据无法唯一确定——能靠结构判的
# 才自动归类，其余在依据里提示需人工确认，避免静态贴标签（ima 明确要求动态判断）。
LINEAGE = {
    1: "市场主线", 2: "强支线/候选", 3: "题材级主线(容量不足)", 4: "事件驱动支线",
    5: "轮动支线/防御", 6: "超跌反弹支线", 7: "独立逻辑(个股型)",
    8: "容量型趋势主线", 9: "脉冲噪音",
}
# 退潮＝原主线结束后回落，属生命周期概念(lineend)，与谱系第9类「脉冲活跃/噪音」不同：
#   脉冲＝当日新启动、无梯队的一日游题材（如 DeepSeek 首日）；退潮＝曾是主线、现已终结（如算力 12-08）。
#   两者虽都归第9类编号，但标签必须分开，避免把首日题材误标为退潮。
RETREAT_LABEL = "退潮(原主线结束)"
# 2026-12-15 用户定：原主线"结束"是相对生命周期巅峰（健康度≤3），不等于当日亏钱效应。
#   若该板块当日仍强（涨停家数进当日Top3、资金承接、盘面无杀跌标签），则不当退潮，
#   归第2类"退位活跃(原主线)"——承认过了巅峰，但保留其当日仍是活跃强势题材的事实。
#   只有 ended 且当日确实走弱才标 RETREAT_LABEL。
REACTIVE_LABEL = "退位活跃(原主线)"
# 2026-12-16 用户定：谱系不再单独出一行「谱系定位」，改为在正文板块名后内联标注，用短标签
INLINE_LABEL = {
    1: "主线", 2: "强支线/候选", 3: "题材级主线", 4: "事件驱动支线",
    5: "轮动支线/防御", 6: "超跌反弹支线", 7: "独立逻辑", 8: "容量型趋势主线", 9: "脉冲噪音",
}


def inline_label(no, label):
    """谱系内联短标签（去掉括号补充说明，便于塞进板块名后）。"""
    if label == REACTIVE_LABEL:
        return "退位活跃"
    if label == RETREAT_LABEL:
        return "退潮(原主线)"
    return INLINE_LABEL.get(no, label)
# 防御性/消费类题材：ima 谱系归第5类轮动支线（旅游、农业、电力、消费原文点名）。
# 这类靠避险补涨驱动、非产业趋势；容量未过时即使涨停结构强也按轮动定位（旅游原文即此）。
DEFENSIVE = ("旅游", "农业", "种业", "食品", "饮料", "酿酒", "零售", "商业",
             "电力", "消费", "家电", "医药", "医疗", "酒店", "餐饮", "纺织", "服装")


def classify_lineage(r, cap_passed, zt_cnt, ended=False, still_active=False):
    """给板块自动定谱系位，返回 (编号, 类别名, 依据短语)。
    r=mainline.score_one 结果；cap_passed=容量门槛①②是否过；zt_cnt=复盘日涨停家数；
    ended=是否已被 lineend 判为主线结束；
    still_active=ended 板块当日是否仍强（涨停进当日Top3且盘面无杀跌标签）。

    2026-12-15：ended 不再无脑=退潮。life-cycle结束(健康≤3)是相对巅峰，
    当日仍强则归"退位活跃"(第2类)，确实走弱才标退潮(第9类)。
    """
    total = r["总分"]
    sustain = r["①持续天数"]
    max_lb = r["②最高连板"]
    tier = r["②依据"] or ""
    rate = r["③晋级率"] or 0
    conc = r["④集中度%"] or 0
    nm = r["题材名称"] or ""

    # 原主线已结束 → 二次判断：当日仍强=退位活跃，确实走弱=退潮
    if ended:
        if still_active:
            return 2, REACTIVE_LABEL, f"原主线退位但当日仍强({zt_cnt}家涨停/资金承接)"
        return 9, RETREAT_LABEL, "原主线结束点确认或健康终结"
    # ① 市场主线：总分≥9 且 容量过
    if total >= 9 and cap_passed:
        return 1, LINEAGE[1], f"{total}分·容量达标"
    # ⑨ 脉冲前置：单日、高度≤2、无梯队（不论容量——一日游题材容量可能虚高）
    if sustain <= 1 and max_lb <= 2:
        return 9, LINEAGE[9], f"单日·{max_lb}板·无梯队"

    if not cap_passed:
        # ⑤ 防御性消费板块容量未过：即使结构强也按轮动（旅游/农业原文第5类，避险补涨驱动）
        if any(k in nm for k in DEFENSIVE):
            return 5, LINEAGE[5], f"防御性消费·容量未过·{sustain}天·{max_lb}板"
        # ⑦ 独立逻辑：当日仅1-2只涨停、密度低（个股型，非板块）
        if zt_cnt is not None and zt_cnt <= 2 and conc < 5:
            return 7, LINEAGE[7], f"当日仅{zt_cnt}只涨停·密度{conc}%"
        # ③ 题材级主线：容量不过但质量高（持续≥3 或 高标≥5 或 密度≥10）
        if sustain >= 3 or max_lb >= 5 or conc >= 10:
            return 3, LINEAGE[3], f"{sustain}天·{max_lb}板·密度{conc}%·容量未达标"
        # ⑤ 轮动支线：持续≤2、高度≤3、晋级<20（跷跷板/避险补涨）
        if sustain <= 2 and max_lb <= 3 and rate < 20:
            return 5, LINEAGE[5], f"{sustain}天·{max_lb}板·晋级{rate}%"
        # 排除规则：容量/持续/高度/晋级 多项不达标 → 脉冲
        weak = sum([sustain < 3, max_lb < 4, rate < 20])
        if weak >= 3:
            return 9, LINEAGE[9], "容量/持续/高度/晋级多项不达标"
        return 3, LINEAGE[3], f"{sustain}天·{max_lb}板·容量未达标"

    # 容量过但不够主线线
    if total >= 6:
        return 2, LINEAGE[2], f"{total}分·容量达标·待升级"
    # 容量过、总分≤5：连板低+持续强 → 容量型趋势主线倾向（需人工确认机构资金）
    if sustain >= 3 and max_lb <= 3:
        return 8, LINEAGE[8], "容量达标·连板低·持续强(需确认机构资金)"
    if sustain <= 2:
        return 5, LINEAGE[5], f"{sustain}天·{max_lb}板·晋级{rate}%"
    return 2, LINEAGE[2], f"{total}分·容量达标"


def lineage_line(ctx, row_by_code, cap_by_code, ended_codes, codes, still_active_codes=None):
    """把给定板块按谱系分组，压成一行文本：'③题材级主线 量子科技；⑤轮动支线 旅游；9脉冲噪音 DeepSeek'。
    按 (编号, 细分标签) 分组——同属第9类的「脉冲噪音」与「退潮(原主线结束)」分开显示。
    still_active_codes=ended 板块中当日仍强者（涨停进当日Top3且无杀跌标签）→ 退位活跃而非退潮。"""
    still_active_codes = still_active_codes or set()
    groups = {}
    for code in codes:
        r = row_by_code.get(code)
        if not r:
            continue
        cap_passed, _cap_d = cap_by_code.get(code, (False, {}))
        zt_cnt = (ctx.get("zt_by_day", {}).get(ctx["lb_dates"][-1], {}) or {}).get(code)
        no, label, why = classify_lineage(
            r, cap_passed, zt_cnt, code in ended_codes, code in still_active_codes)
        groups.setdefault((no, label), []).append(f"{r['题材名称']}({r['总分']}分)")
    if not groups:
        return ""
    parts = []
    for (no, label) in sorted(groups):
        names = "、".join(groups[(no, label)])
        parts.append(f"{no}{label} {names}")
    return "；".join(parts)


def run(args):
    cfg = {
        "date": args.date,
        "days": 3,           # 近3日窗口（同时也是主线判定入选窗口）
        # 2026-12-18 注：lookback 保持22。曾试60想让状态机起点更稳，但副作用大——
        #   "本轮启动日"随窗口拉长漂到9月、打分卡①②③④口径全变、历史日要补抓大量数据变慢，
        #   且状态机 active 判定在22/32窗口下本就一致，确认日仅±1天窗口敏感(既有confirm_date也如此)。
        "lookback": 22,
        "strength_min": 5000,
        "zt_min": 5,
        "refresh": args.refresh,
    }
    c = KPLClient(load_config(None))
    ctx = ML.collect(cfg, c)
    cache = SW.load_cache(args.date, False)   # collect 已落盘，直接复用

    # 主线判定（ima 两层漏斗 · 2026-12-13）：总分≥9 且容量门槛过；并按 lineend 过滤已结束主线
    rows = [ML.score_one(code, ctx) for code in ctx["selected"]]
    lb = ctx["lb_dates"]
    row_by_code = {r["题材代码"]: r for r in rows}
    # 容量门槛对所有入选板块算一遍（谱系定位①②也要用），带缓存、幂等
    cap_by_code = {r["题材代码"]: ML.capacity_gate(r["题材代码"], ctx) for r in rows}
    # 2026-12-18 用户改口径：主线是「确认→持续→结束」状态机，不再看当日打分。
    #   旧逻辑要求"当日总分≥9"导致主线隔日跳变（如算力12-10后掉8分就掉出）；
    #   新逻辑：确认过(首次≥9且容量过)且未结束(健康连续2日≤3)→ 一直算主线，分数波动不影响；
    #   结束不锁定——结束后打分重回≥9可再进(如芯片12-04结束、12-08再进)。
    active_mains, ended_mains = [], []
    state_log = []   # 主线状态台账行（2026-12-18 用户要"记录确认起点"）
    for r in rows:
        code = r["题材代码"]
        cap_ok = cap_by_code.get(code, (False,))[0]
        st = ML.state_now(code, ctx, cap_ok)
        # 只记录确认过的板块（有 rounds）进台账；未确认的不记
        if st["rounds"]:
            rounds_str = " → ".join(
                f"{x['确认']}" + (f"~{x['结束']}" if x.get("结束") else "~进行中") for x in st["rounds"])
            state_log.append({
                "日期": args.date, "题材代码": code, "题材名称": r["题材名称"],
                "主线状态": "进行中" if st["active"] else "已结束",
                "当前确认日": fmt(st["confirm_date"]) if st["confirm_date"] else "",
                "最近结束日": fmt(st["end_date"]) if st["end_date"] else "",
                "轮次历史": rounds_str, "当日打分": st["total"],
                "当日健康分": st["health"], "容量过": "是" if cap_ok else "否",
            })
        if not st["rounds"]:
            continue   # 从未确认过 → 非主线（归入谱系③题材级，走谱系定位显示）
        h_now = ML.health_one(code, ctx)
        if st["active"]:
            active_mains.append((r, st["confirm_date"], h_now["总分"], h_now["判定"]))
        else:
            # 确认过但当前已结束：带结束日，供谱系退位/退潮判定
            ended_mains.append((r, st["end_date"] or "", h_now["总分"], h_now["判定"]))
    mains = [t[0] for t in active_mains]
    mains.sort(key=lambda r: (-r["总分"], -r["①持续天数"]))

    days = ctx["window_dates"]        # 近3个交易日 yyyymmdd
    today = days[-1]
    today_top = day_top3(ctx, today)

    # 已结束主线走 stderr 备注，不污染板块块结论（用户要纯结论）
    if ended_mains:
        note = "、".join(f"{r['题材名称']}({r['总分']}分,{'结束'+ed if ed else '健康'+str(sc)+'分·终结态'})"
                        for r, ed, sc, _jd in ended_mains)
        sys.stderr.write(f"[已结束主线不再显示] {note}\n")

    date_cn = args.date
    shown_codes = []          # 正文实际出现的板块（保序去重）——谱系定位/盘面亮点都只取这些
    def add_shown(code):
        if code and code not in shown_codes:
            shown_codes.append(code)

    # 分支1：有主线→主线；无主线→今日无主线 + 当日最强题材
    strong = today_top[0] if today_top else None
    # 先把分支1/分支2出现的板块收集齐（shown_codes），供谱系内联标签/盘面亮点复用
    for r in mains:
        add_shown(r["题材代码"])
    if not mains and strong:
        add_shown(strong["code"])
    # 分支2（两分支都显示）：近3日综合 Top3
    comp = composite_top3(ctx, days, cache, c)
    for x in comp:
        add_shown(x["code"])

    active_codes = {r["题材代码"] for r in mains}
    ended_codes = {r["题材代码"] for r, *_e in ended_mains}
    # shown_codes 里可能有没进 mainline 入选 rows 的题材，补算打分/容量以保证谱系能归类
    for code in shown_codes:
        if code not in row_by_code:
            try:
                _r = ML.score_one(code, ctx)
                row_by_code[code] = _r
                cap_by_code[code] = ML.capacity_gate(code, ctx)
            except Exception:
                pass
    lineage_codes = [c for c in shown_codes if c not in active_codes]

    # 盘面亮点提前取一次（谱系"退位活跃"判定与亮点输出共用，不重复请求）
    hl = focus_highlights(c, args.date, shown_codes) if shown_codes else []
    # 当日涨停 Top3 代码——ended 板块若涨停进 Top3 = 当日仍强
    top3_codes = {x["code"] for x in today_top}
    # 有杀跌/风险标签的代码（属性0）——ended 板块有风险标签则不判"退位活跃"
    risk_codes = {g["code"] for g in hl if g.get("risks")}
    still_active_codes = {
        cd for cd in ended_codes
        if cd in top3_codes and cd not in risk_codes
    }

    # 谱系内联标签（2026-12-16 用户定：不再单独输出「谱系定位」一行，直接标在各板块名后；主线已单列不重复）
    inline = {}
    for code in lineage_codes:
        r = row_by_code.get(code)
        if not r:
            continue
        cap_passed, _cap_d = cap_by_code.get(code, (False, {}))
        zt_cnt = (ctx.get("zt_by_day", {}).get(ctx["lb_dates"][-1], {}) or {}).get(code)
        no, label, _why = classify_lineage(
            r, cap_passed, zt_cnt, code in ended_codes, code in still_active_codes)
        inline[code] = inline_label(no, label)

    if mains:
        # 2026-12-18 用户定：主线后带起点。启动日=首次放量(watch口径)，确认日=首次打分≥9(状态机起点)
        confirm_of = {t[0]["题材代码"]: fmt(t[1]) if t[1] else "" for t in active_mains}   # 第2项=当前轮确认日
        mstr = "、".join(
            f"{r['题材名称']}({r['总分']}分·启动{r['本轮启动日']}·确认{confirm_of.get(r['题材代码'], '')})"
            for r in mains)
        print(f"三 板块｜主线：{mstr}")
    else:
        print("三 板块｜今日无主线")
        if strong:
            tag = inline.get(strong["code"])
            sstr = f"{strong['name']}（{strong['zt_cnt']} 家涨停" + (f"·{tag}" if tag else "") + "）"
        else:
            sstr = "数据缺失"
        print(f"        当日最强题材：{sstr}")

    if comp:
        def _comp_fmt(x):
            tag = inline.get(x["code"])
            inner = f"宽{x['w']}·高{x['gh']}·强{x['sy']}={x['total']}" + (f"·{tag}" if tag else "")
            return f"{x['name']}({inner})"
        cstr = " / ".join(_comp_fmt(x) for x in comp)
        print(f"        近3日综合 Top3（宽度/高度/强度）：{cstr}")
    else:
        print("        近3日综合 Top3：数据缺失")

    # 盘面亮点（只取上面出现的板块）——放在板块分析下面
    if hl:
        print("        ▸ 盘面亮点：")
        for g in hl:
            if g["highlights"]:
                print(f"          {g['name']}：" + "；".join(g["highlights"]))
            if g["risks"]:
                print(f"          {g['name']}·风险：" + "；".join(g["risks"]))

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(f"板块块 · {date_cn}\n")
        print(f"[OK] -> {args.out}")

    # 2026-12-15 新增：把正文出现的板块（shown_codes）以可机读 JSON 输出，
    # 供 sector_profit.py 打分卡复用同一批板块，保证复盘第三/第四块板块一致。
    if getattr(args, "json_out", ""):
        import json as _json
        name_of = ctx.get("name_of", {})
        jrows = [{"code": code, "name": name_of.get(code, code)} for code in shown_codes]
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)) or ".", exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            _json.dump({"date": args.date, "boards": jrows}, f, ensure_ascii=False, indent=2)
        print(f"[OK] json -> {args.json_out}")

    # 2026-12-18 主线状态台账：按日记录"确认起点/结束/轮次"，跨日可查(按日去重覆盖)。
    if state_log:
        import csv as _csv
        arch_dir = os.path.join(os.path.expanduser("~"), "WorkBuddy", "Claw", "data", "mainline_state")
        os.makedirs(arch_dir, exist_ok=True)
        arch = os.path.join(arch_dir, "mainline_state_archive.csv")
        cols = ["日期", "题材代码", "题材名称", "主线状态", "当前确认日", "最近结束日",
                "轮次历史", "当日打分", "当日健康分", "容量过"]
        old = []
        if os.path.isfile(arch):
            with open(arch, encoding="utf-8-sig") as f:
                old = [x for x in _csv.DictReader(f) if x.get("日期") != args.date]
        with open(arch, "w", encoding="utf-8-sig", newline="") as f:
            w = _csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(old + state_log)
        print(f"[OK] 主线状态台账 -> {arch} (+{len(state_log)}条)")


def main():
    ap = argparse.ArgumentParser(description="复盘板块块：主线(≥9+容量)/今日最强题材 或 无主线+Top3+综合最强；末尾非主线按谱系归位")
    ap.add_argument("--date", default="2026-12-09", help="复盘日 YYYY-MM-DD")
    ap.add_argument("--refresh", action="store_true", help="忽略缓存重取")
    ap.add_argument("--out", default="", help="输出标记文件路径")
    ap.add_argument("--json-out", default="", help="板块列表JSON输出（供打分卡复用）:[{code,name}]")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
