#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
主线生命周期报告（lineage）—— 把一条主线「从确认到终结」的全过程摊开看。

对 mainline 判出的主线（或 --ended 只看已终结的），逐日回溯健康度打分卡，输出：
  1) 逐日快照：涨停家数 / 连板梯队 / 5项健康分 / 总分 / 主力净额
  2) 关键节点：启动日 → 确认日 → 涨停高峰 → 健康高点 → 转折日 → 终结日
  3) 结束归因：对比「健康期(总分≥7)」与「终结期(总分≤3)」各项均分，找出恶化最狠的指标=死因
  4) 可视化 HTML：健康度总分曲线 + 5分项曲线 + 逐日明细表 + 归因卡

复用 mainline.collect / health_one / confirm_date / end_point / _tiers_on。
口径与 lineend 完全一致（连续2日≤3 确认终结）；①②无个股跌停用梯队近似。

用法：
  python kpl_fetch.py lineage --date 2026-12-04 --html report.html
  python mainline.py --lineage --date 2026-12-04 --html report.html
  python lineage.py --date 2026-12-04 --ended --html report.html --out snap.csv
"""
import argparse
import csv
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import mainline as ML          # noqa: E402
import sector_watch as SW      # noqa: E402
from kpl_client import KPLClient, load_config  # noqa: E402

fmt = ML.fmt


def build_lifecycle(code, ctx):
    """返回一条主线的完整生命周期数据 dict；未确认主线的返回 None。"""
    lb = ctx["lb_dates"]
    # 亏钱效应：每日该题材(含子板块)的涨停池杀跌/跌停数
    loss_by_day = {}
    for e in ctx.get("events", []):
        if not e["in_pool"]:
            continue
        zs = e["zscode"]
        if zs == code or ctx["U"].top(zs) == code:
            r = loss_by_day.setdefault(e["date"], {"kill": 0, "stop": 0})
            r["kill"] += 1
            if e["kind"] in ("一字跌停", "跌停", "触及跌停"):
                r["stop"] += 1
    cd8, _ = ML.confirm_date(code, ctx)
    if not cd8:
        return None
    si = lb.index(cd8)
    ed8, escore = ML.end_point(code, ctx, si)
    ei = lb.index(ed8) if ed8 and ed8 in lb else len(lb) - 1

    # 启动日（qualified 首次达标）
    start = next((d for d in lb if ctx["qualified"](code, d)), lb[0])
    nm = ctx["U"].name(code) or ctx["name_of"].get(code, "?")
    topc = ctx["U"].top(code)
    topnm = ctx["U"].name(topc) if topc else ""

    snaps = []
    for i in range(si, ei + 1):
        d8 = lb[i]
        h = ML.health_one(code, ctx, end_idx=i)
        zt = int(ctx["zt_by_day"].get(d8, {}).get(code, 0) or 0)
        mx, lv = ML._tiers_on(code, ctx, d8)
        caps = [ctx["capital_by"].get(code, {}).get(x) for x in lb[max(0, i - 2):i + 1]]
        caps = [float(c) for c in caps if isinstance(c, (int, float)) and not isinstance(c, bool)]
        cap3 = sum(caps) / 1e8 if caps else 0.0
        lk = loss_by_day.get(d8, {"kill": 0, "stop": 0})
        snaps.append({
            "date": fmt(d8), "d8": d8, "zt": zt, "mx": mx,
            "tiers": "/".join(str(x) for x in sorted(lv, reverse=True)) or "-",
            "s1": h["①龙头态"], "s2": h["②梯队"], "s3": h["③家数趋势"],
            "s4": h["④抗跌"], "s5": h["⑤资金"], "total": h["总分"],
            "verdict": h["判定"], "cap3": round(cap3, 1),
            "kill": lk["kill"], "stop": lk["stop"],
            "d1": h["①依据"], "d2": h["②依据"], "d3": h["③依据"],
            "d4": h["④依据"], "d5": h["⑤依据"],
        })

    # 关键节点
    peak_zt = max(snaps, key=lambda s: s["zt"])
    peak_h = max(snaps, key=lambda s: s["total"])
    # 转折日：健康高点之后，总分首次跌破7（掉出健康区）
    turn = None
    for s in snaps:
        if s["date"] > peak_h["date"] and s["total"] < 7:
            turn = s
            break
    nodes = [
        ("启动", fmt(start), ""),
        ("确认", fmt(cd8), "首次健康分≥6"),
        ("涨停高峰", peak_zt["date"], f"{peak_zt['zt']}家"),
        ("健康高点", peak_h["date"], f"{peak_h['total']}分"),
    ]
    if turn:
        nodes.append(("转折", turn["date"], "跌出健康区(<7)"))
    if ed8:
        nodes.append(("终结", fmt(ed8), f"{escore}分·连续2日≤3"))
    else:
        nodes.append(("当前", snaps[-1]["date"], f"{snaps[-1]['total']}分·未确认终结"))

    # 结束归因：健康期(≥7) vs 终结期(≤3) 各项均分差
    healthy = [s for s in snaps if s["total"] >= 7]
    ending = [s for s in snaps if s["total"] <= 3]
    cause = []
    labels = [("s1", "①龙头状态"), ("s2", "②梯队完整"), ("s3", "③家数趋势"),
              ("s4", "④分歧抗跌"), ("s5", "⑤资金流向")]
    if healthy and ending:
        for key, name in labels:
            hv = sum(s[key] for s in healthy) / len(healthy)
            ev = sum(s[key] for s in ending) / len(ending)
            cause.append({"name": name, "healthy": round(hv, 2), "ending": round(ev, 2),
                          "drop": round(hv - ev, 2)})
        cause.sort(key=lambda x: -x["drop"])
    else:
        for key, name in labels:
            cause.append({"name": name, "healthy": None, "ending": None, "drop": None})

    total_kill = sum(s["kill"] for s in snaps)
    total_stop = sum(s["stop"] for s in snaps)
    end_kill = sum(s["kill"] for s in snaps[-2:]) if ending else sum(s["kill"] for s in snaps[-2:])
    end_stop = sum(s["stop"] for s in snaps[-2:])
    return {
        "code": code, "name": nm, "top": topnm, "snaps": snaps, "nodes": nodes,
        "confirmed": fmt(cd8), "ended": fmt(ed8) if ed8 else "",
        "end_score": escore, "cause": cause,
        "n_days": len(snaps), "peak_zt": peak_zt["zt"], "peak_h": peak_h["total"],
        "cur_total": snaps[-1]["total"], "cur_verdict": snaps[-1]["verdict"],
        "total_kill": total_kill, "total_stop": total_stop,
        "end_kill": end_kill, "end_stop": end_stop,
    }


# ---------- HTML 渲染 ----------

def _chart(series, labels, refs=(), ymin=0, ymax=10, W=920, H=300, title=""):
    """通用折线图 SVG。series=[{name,color,values}], refs=[(y,color,label)]"""
    ml, mr, mt, mb = 46, 132, 30, 56
    pw, ph = W - ml - mr, H - mt - mb
    n = len(labels)

    def X(i):
        return ml + (pw * i / (n - 1) if n > 1 else pw / 2)

    def Y(v):
        return mt + ph * (ymax - v) / (ymax - ymin)

    o = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px">']
    if title:
        o.append(f'<text x="{ml}" y="18" font-size="13" font-weight="600" fill="#334">{title}</text>')
    # 网格 & 刻度
    for v in range(ymin, ymax + 1, 2):
        y = Y(v)
        o.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml+pw}" y2="{y:.1f}" stroke="#eef1f5"/>')
        o.append(f'<text x="{ml-7}" y="{y+4:.1f}" font-size="11" fill="#889" text-anchor="end">{v}</text>')
    # 参考线
    for rv, color, lab in refs:
        y = Y(rv)
        o.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml+pw}" y2="{y:.1f}" stroke="{color}" '
                 f'stroke-dasharray="6 4" stroke-width="1.4"/>')
        o.append(f'<text x="{ml+pw+6}" y="{y+4:.1f}" font-size="11" fill="{color}">{lab}</text>')
    # 折线
    for s in series:
        pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(s["values"]))
        o.append(f'<polyline points="{pts}" fill="none" stroke="{s["color"]}" stroke-width="2.4" '
                 f'stroke-linejoin="round"/>')
        for i, v in enumerate(s["values"]):
            o.append(f'<circle cx="{X(i):.1f}" cy="{Y(v):.1f}" r="3.6" fill="{s["color"]}"/>')
            o.append(f'<text x="{X(i):.1f}" y="{Y(v)-8:.1f}" font-size="10" fill="{s["color"]}" '
                     f'text-anchor="middle">{v:g}</text>')
    # x 轴日期
    for i, lbl in enumerate(labels):
        o.append(f'<text x="{X(i):.1f}" y="{mt+ph+18}" font-size="10.5" fill="#778" '
                 f'text-anchor="middle" transform="rotate(-32 {X(i):.1f} {mt+ph+18})">{lbl}</text>')
    # 图例
    lx, ly = ml + pw + 12, mt + 4
    for s in series:
        o.append(f'<rect x="{lx}" y="{ly}" width="12" height="4" fill="{s["color"]}"/>')
        o.append(f'<text x="{lx}" y="{ly+15}" font-size="10.5" fill="#445">{s["name"]}</text>')
        ly += 26
    o.append('</svg>')
    return "".join(o)


def render_html(reports, date_s, out_path):
    cards = []
    for lc in reports:
        snaps = lc["snaps"]
        labels = [s["date"][5:] for s in snaps]
        ended = bool(lc["ended"])
        status = "已终结" if ended else "预警·未确认终结"
        status_c = "#c0392b" if ended else "#d68910"

        # 关键节点时间线
        node_html = []
        for kind, dt, note in lc["nodes"]:
            node_html.append(
                f'<div class="node"><div class="node-k">{kind}</div>'
                f'<div class="node-d">{dt}</div><div class="node-n">{note}</div></div>')
        node_html = '<div class="arrow">→</div>'.join(node_html)

        # 总分曲线
        total_chart = _chart(
            [{"name": "健康总分", "color": "#2563eb", "values": [s["total"] for s in snaps]}],
            labels, refs=[(7, "#1a9850", "健康线7"), (3, "#d73027", "终结线3")],
            title="健康度总分走势（0-10，越低越接近终结）")

        # 5分项曲线
        item_series = [
            {"name": "①龙头", "color": "#e41a1c", "values": [s["s1"] for s in snaps]},
            {"name": "②梯队", "color": "#ff7f00", "values": [s["s2"] for s in snaps]},
            {"name": "③家数", "color": "#4daf4a", "values": [s["s3"] for s in snaps]},
            {"name": "④抗跌", "color": "#984ea3", "values": [s["s4"] for s in snaps]},
            {"name": "⑤资金", "color": "#377eb8", "values": [s["s5"] for s in snaps]},
        ]
        item_chart = _chart(item_series, labels, title="五项分项目标走势（各0-2分）")

        # 逐日明细表
        rows = []
        for s in snaps:
            vcolor = "#1a9850" if s["total"] >= 7 else ("#d68910" if s["total"] >= 4 else "#c0392b")
            cap = f"{s['cap3']:+.1f}"
            capc = "#1a9850" if s["cap3"] > 0 else "#c0392b"
            killc = "#c0392b" if s.get("stop", 0) > 0 else "#667"
            rows.append(
                f'<tr><td>{s["date"]}</td><td class="num">{s["zt"]}</td>'
                f'<td class="num">{s["mx"]}板/{s["tiers"]}</td>'
                f'<td class="num">{s["s1"]}</td><td class="num">{s["s2"]}</td>'
                f'<td class="num">{s["s3"]}</td><td class="num">{s["s4"]}</td>'
                f'<td class="num">{s["s5"]}</td>'
                f'<td class="num" style="color:{vcolor};font-weight:700">{s["total"]}</td>'
                f'<td style="color:{capc}">{cap}亿</td>'
                f'<td class="num" style="color:{killc}">{s.get("kill",0)}/{s.get("stop",0)}</td>'
                f'<td>{s["verdict"]}</td></tr>')
        rows = "".join(rows)

        # 归因卡
        cause_rows = []
        for c in lc["cause"]:
            if c["drop"] is None:
                continue
            bar = max(0, c["drop"]) / 2 * 100
            cause_rows.append(
                f'<div class="cause-row"><div class="cause-name">{c["name"]}</div>'
                f'<div class="cause-bar"><div class="cause-fill" style="width:{bar:.0f}%"></div></div>'
                f'<div class="cause-val">{c["healthy"]:.1f} → {c["ending"]:.1f} <b>(-{c["drop"]:.1f})</b></div></div>')
        cause_rows = "".join(cause_rows)
        if cause_rows:
            top = lc["cause"][0]
            cause_summary = f'死因首推 <b>{top["name"]}</b>（健康期{top["healthy"]:.1f}→终结期{top["ending"]:.1f}，掉{top["drop"]:.1f}分）'
        else:
            cause_summary = "未形成健康期↔终结期对比（该主线尚未走完或未确认终结）"

        cards.append(f'''
        <section class="card">
          <div class="card-h">
            <div><span class="code">{lc['code']}</span> <span class="title">{lc['name']}</span>
              <span class="top">{('⊆ '+lc['top']) if lc['top'] else ''}</span></div>
            <div class="status" style="color:{status_c};border-color:{status_c}">{status}</div>
          </div>
          <div class="meta">
            <span>确认 <b>{lc['confirmed']}</b></span>
            <span>终结 <b>{lc['ended'] or '—'}</b></span>
            <span>存活 <b>{lc['n_days']}</b> 交易日</span>
            <span>涨停峰值 <b>{lc['peak_zt']}家</b></span>
            <span>健康峰值 <b>{lc['peak_h']}分</b></span>
            <span>涨停池杀跌 <b style="color:#c0392b">{lc['total_kill']}</b>(跌停{lc['total_stop']})</span>
            <span>末2日杀跌 <b style="color:#c0392b">{lc['end_kill']}</b>(跌停{lc['end_stop']})</span>
            <span>复盘日 <b style="color:{status_c}">{lc['cur_total']}分</b></span>
          </div>
          <div class="nodes">{node_html}</div>
          <div class="charts">{total_chart}{item_chart}</div>
          <div class="cause-h">结束归因 <span>{cause_summary}</span></div>
          <div class="cause">{cause_rows or '<div class="muted">—</div>'}</div>
          <div class="cause-h">亏钱效应（涨停池票杀跌） <span>全程 {lc['total_kill']} 次杀跌 / {lc['total_stop']} 次跌停；末2日 {lc['end_kill']} 杀跌 / {lc['end_stop']} 跌停</span></div>
          <div class="detail-h">逐日明细</div>
          <div class="tbl-wrap"><table>
            <thead><tr><th>日期</th><th>涨停</th><th>连板梯队</th><th>①龙头</th><th>②梯队</th>
              <th>③家数</th><th>④抗跌</th><th>⑤资金</th><th>总分</th><th>主力净额(3日)</th>
              <th>涨停池杀跌/跌停</th><th>判定</th></tr></thead>
            <tbody>{rows}</tbody>
          </table></div>
        </section>''')

    html = f'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>主线生命周期报告 {date_s}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#f4f6f9;color:#263;font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1000px;margin:0 auto;padding:28px 20px 60px}}
h1{{font-size:22px;margin:0 0 4px}}
.sub{{color:#788;font-size:13px;margin-bottom:22px}}
.card{{background:#fff;border:1px solid #e3e8ef;border-radius:12px;padding:20px 22px;margin-bottom:24px;box-shadow:0 2px 10px rgba(30,50,80,.05)}}
.card-h{{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #eef1f5;padding-bottom:12px;margin-bottom:12px}}
.code{{color:#98a;font-size:13px;font-family:monospace}} .title{{font-size:19px;font-weight:700}}
.top{{color:#889;font-size:12px;margin-left:8px}}
.status{{font-size:12px;font-weight:600;border:1.5px solid;border-radius:20px;padding:4px 12px}}
.meta{{display:flex;flex-wrap:wrap;gap:8px 20px;font-size:12.5px;color:#667;margin-bottom:14px}}
.meta b{{color:#263;font-size:13.5px}}
.nodes{{display:flex;align-items:stretch;gap:2px;background:#f8fafc;border-radius:8px;padding:12px;margin-bottom:14px;overflow-x:auto}}
.node{{text-align:center;min-width:88px}} .node-k{{font-size:11px;color:#889}}
.node-d{{font-size:13px;font-weight:700;color:#2b6cb0;margin:2px 0}} .node-n{{font-size:10.5px;color:#99a}}
.arrow{{color:#c3cdd8;align-self:center;font-size:15px}}
.charts{{display:flex;flex-direction:column;gap:6px;margin:6px 0 14px}}
.cause-h{{font-size:13.5px;font-weight:700;margin:8px 0}}
.cause-h span{{font-weight:400;color:#667;font-size:12px;margin-left:8px}}
.cause{{background:#fafbfc;border-radius:8px;padding:10px 14px;margin-bottom:14px}}
.cause-row{{display:flex;align-items:center;gap:12px;font-size:12.5px;margin:5px 0}}
.cause-name{{width:92px;color:#445}} .cause-bar{{flex:1;background:#eef1f5;border-radius:4px;height:10px;overflow:hidden}}
.cause-fill{{height:100%;background:linear-gradient(90deg,#f39c12,#c0392b)}}
.cause-val{{width:150px;text-align:right;color:#667;font-family:monospace}} .cause-val b{{color:#c0392b}}
.detail-h{{font-size:13.5px;font-weight:700;margin:12px 0 6px}}
.tbl-wrap{{overflow-x:auto}} table{{width:100%;border-collapse:collapse;font-size:12px}}
th{{background:#f4f6f9;color:#667;font-weight:600;padding:7px 8px;text-align:left;white-space:nowrap;border-bottom:1px solid #e3e8ef}}
td{{padding:6px 8px;border-bottom:1px solid #f0f2f5;white-space:nowrap}} .num{{text-align:center;font-family:monospace}}
.muted{{color:#aab;font-size:12px}} .foot{{color:#99a;font-size:11.5px;margin-top:8px;line-height:1.7}}
</style></head><body><div class="wrap">
<h1>主线生命周期报告 · {date_s}</h1>
<div class="sub">从确认日到终结日的逐日健康度轨迹与结束归因 · 依据 ima《怎么判定主线》/《怎么判断主线结束》5项打分卡 · 连续2日≤3确认终结</div>
{''.join(cards)}
<div class="foot">
口径说明：①龙头状态、②梯队完整度因开盘啦无个股跌停明细，用「最高连板延续/梯队断层」近似；③涨停家数趋势、④分歧日抗跌、⑤资金流向(主力净额 plate_history.List[3]) 用实测数据。
健康度总分 0-10：≥7健康 / 4-6分歧退潮预警 / ≤3终结。归因对比健康期(≥7)与终结期(≤3)各项均分，降幅越大越是死因。
</div>
</div></body></html>'''
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


def run_lineage(cfg, client=None, encoding="utf-8-sig"):
    c = client or KPLClient(load_config(None))
    import loss_effect as LE
    ctx = LE.collect_loss(cfg, c)   # 含涨停池杀跌事件，且复用同一份缓存
    rows = [ML.score_one(code, ctx) for code in (cfg.get("codes") or ctx["selected"])]
    mains = [r for r in rows if r["总分"] >= 6]
    if not mains:
        print("无主线板块（≥6分）。")
        return []
    # 默认只看已终结的主线；--all 出全部
    targets = mains if cfg.get("all") else [r for r in mains if ML.end_point(
        r["题材代码"], ctx, ctx["lb_dates"].index(ML.confirm_date(r["题材代码"], ctx)[0]))[0]]
    if not targets:
        print("当前主线均未确认终结（可加 --all 查看全部主线的生命周期）。")
        return []

    lifecycles = []
    for r in sorted(targets, key=lambda x: -x["总分"]):
        lc = build_lifecycle(r["题材代码"], ctx)
        if lc:
            lifecycles.append(lc)

    print(f"主线生命周期报告 | 复盘日 {cfg['date']} | {len(lifecycles)} 条主线")
    for lc in lifecycles:
        print(f"\n  【{lc['code']} {lc['name']}】确认 {lc['confirmed']} → 终结 {lc['ended'] or '未确认'} "
              f"| 存活 {lc['n_days']}日 | 涨停峰值 {lc['peak_zt']} | 健康峰值 {lc['peak_h']}")
        print("    节点: " + " → ".join(f"{k}({d}{' '+n if n else ''})" for k, d, n in lc["nodes"]))
        print(f"    亏钱效应: 涨停池票杀跌 {lc['total_kill']}次(跌停{lc['total_stop']})，"
              f"其中末2日 {lc['end_kill']}次(跌停{lc['end_stop']})")
        c = lc["cause"][0] if lc["cause"] and lc["cause"][0]["drop"] is not None else None
        if c:
            print(f"    死因: {c['name']} 健康期{c['healthy']}→终结期{c['ending']}(- {c['drop']})")

    if cfg.get("out"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["out"])) or ".", exist_ok=True)
        cols = ["题材代码", "题材名称", "日期", "涨停家数", "连板梯队", "①龙头态", "②梯队", "③家数趋势",
                "④抗跌", "⑤资金", "健康总分", "主力净额3日亿", "涨停池杀跌", "涨停池跌停", "判定"]
        with open(cfg["out"], "w", encoding=encoding, newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for lc in lifecycles:
                for s in lc["snaps"]:
                    w.writerow([lc["code"], lc["name"], s["date"], s["zt"], s["tiers"],
                                s["s1"], s["s2"], s["s3"], s["s4"], s["s5"], s["total"],
                                s["cap3"], s.get("kill", 0), s.get("stop", 0), s["verdict"]])
        print(f"\n[OK] 逐日快照 CSV -> {cfg['out']}")

    if cfg.get("html"):
        os.makedirs(os.path.dirname(os.path.abspath(cfg["html"])) or ".", exist_ok=True)
        render_html(lifecycles, cfg["date"], cfg["html"])
        print(f"[OK] 生命周期 HTML -> {cfg['html']}")
    return lifecycles


def main():
    ap = argparse.ArgumentParser(description="主线生命周期报告（确认→终结全过程+结束归因）")
    ap.add_argument("--date", default="2026-12-04")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--lookback", type=int, default=22)
    ap.add_argument("--strength-min", type=float, default=5000)
    ap.add_argument("--zt-min", type=int, default=5)
    ap.add_argument("--codes", help="只出指定板块(逗号分隔)")
    ap.add_argument("--ended", action="store_true", help="只看已终结的主线（默认）")
    ap.add_argument("--all", action="store_true", help="出全部主线（含未终结）")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--out", default="", help="逐日快照 CSV")
    ap.add_argument("--html", default="", help="可视化 HTML 报告")
    args = ap.parse_args()
    cfg = {"date": args.date, "days": args.days, "lookback": args.lookback,
           "strength_min": args.strength_min, "zt_min": args.zt_min,
           "codes": [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None,
           "refresh": args.refresh, "all": args.all, "out": args.out, "html": args.html}
    run_lineage(cfg)


if __name__ == "__main__":
    main()
