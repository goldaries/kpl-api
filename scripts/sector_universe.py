#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
板块合集（sector universe）—— 开盘啦板块主数据字典，供每次复盘复用。

定位（2026-12-07 用户指定）：把「板块清单 + 父子层级」整理成一份稳定合集，
归属到 kpl-data-fetch skill。复盘时任何"代码->名称""子板块归属""题材归类"都查这里，
不再逐个临时问天梯/接口。

数据分层（关键设计）：
  - 底座 assets/kpl_list_raw.csv：用户原 E:/WYTrader/data/list/kpl_list.csv，927 板块，稳定但偏旧(2026-10)
  - 补丁 assets/板块合集补丁.csv：由 augment 命令用开盘啦 parent_plate 接口校准生成，
    记录"新增题材"和"父子关系变更"，覆盖底座。清单做底座、接口做增量 => 既稳定又最新。
  - 成品 assets/板块合集.csv：build 合并底座+补丁后的终版（UTF-8 BOM），复盘脚本读它。

已确认数据事实（2026-12-07 实测）：
  - 底座 927 板块，代码唯一（主键）；名称 924 唯一，重名3组(低价股/石墨烯/北京市)——必须用代码做键
  - 两级层级为主：398 一级 + 529 子板块；底座无三级嵌套
  - 接口比清单新：光纤概念/ OCS交换机父级已改为新中间层"光通信"803041；
    PCB 803043、冰雪产业 803038 等新题材清单未收录 -> 靠 augment 补丁补齐
  - 源文件编码 GBK

用法：
  python sector_universe.py build                          # 合并底座+补丁 -> 板块合集.csv
  python sector_universe.py build --verify 30              # 并用 parent_plate 抽验30个父子关系
  python sector_universe.py augment                        # 接口校准：生成补丁(全代码,带缓存)
  python sector_universe.py augment --limit 200            # 只校准前200个(调试)
  python sector_universe.py query --code 801113            # 查某板块的父子链
  python sector_universe.py query --name 量子科技           # 按名称查（重名会列多个）
  python sector_universe.py children --code 801584         # 列子板块
  python sector_universe.py map --codes 801001,801113      # 批量代码->名称（复盘取数用，默认json）
  python sector_universe.py map --file codes.txt --format csv

Python API（供 sector_watch.py 等复盘脚本 import）：
  from sector_universe import load_universe
  U = load_universe()
  U.name('801113')        # -> '量子科技'
  U.parent('801113')      # -> '801584'
  U.top('801113')         # -> '801584'（顶层一级板块）
  U.children('801584')    # -> ['801113', ...]
  U.is_child('801113','801584')
  U.level('801113')       # -> 2
"""
import argparse
import csv
import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(os.path.dirname(HERE), "assets")
RAW_CSV = os.path.join(ASSETS, "kpl_list_raw.csv")
OUT_CSV = os.path.join(ASSETS, "板块合集.csv")
PATCH_CSV = os.path.join(ASSETS, "板块合集补丁.csv")
CACHE_DIR = os.path.join(os.path.dirname(HERE), "_cache", "sector_universe")
PARENT_CACHE = os.path.join(CACHE_DIR, "parent_plate.json")
# 板块关注池快照来源：默认找项目内 data/sector_watch/，可用环境变量指向外部目录（2026-12-21 开源改造）
WATCH_CACHE_GLOB = os.environ.get(
    "KPL_WATCH_CACHE_GLOB",
    os.path.join(os.path.dirname(HERE), "data", "sector_watch", "raw_*.json"),
)

COLS = ["板块代码", "板块名称", "上级代码", "上级名称", "层级", "顶层代码", "顶层名称"]
PATCH_COLS = ["板块代码", "板块名称", "上级代码"]


def _read_csv_any(path):
    for enc in ("utf-8-sig", "gbk", "gb18030"):
        try:
            with open(path, encoding=enc, newline="") as f:
                rows = list(csv.DictReader(f))
            return rows, enc
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"无法解码源文件: {path}")


def _load_patch(patch_csv=PATCH_CSV):
    if not os.path.isfile(patch_csv):
        return {}
    rows, _ = _read_csv_any(patch_csv)
    out = {}
    for r in rows:
        code = (r.get("板块代码") or "").strip()
        if not code:
            continue
        out[code] = {
            "name": (r.get("板块名称") or "").strip(),
            "parent": (r.get("上级代码") or "").strip(),
        }
    return out


def build_rows(raw_csv=RAW_CSV, patch_csv=PATCH_CSV):
    rows, enc = _read_csv_any(raw_csv)
    by_code = {}
    for r in rows:
        code = (r.get("板块") or "").strip()
        name = (r.get("题材") or "").strip()
        parent = (r.get("上级板块") or "").strip()
        if not code:
            continue
        by_code[code] = {"name": name, "parent": parent}

    patched = 0
    added = 0
    for code, p in _load_patch(patch_csv).items():
        if code in by_code:
            by_code[code]["parent"] = p["parent"]          # 父级以接口补丁为准
            if p["name"]:
                by_code[code]["name"] = p["name"]
            patched += 1
        else:
            by_code[code] = {"name": p["name"], "parent": p["parent"]}
            added += 1

    def top_of(code, guard=0):
        seen = set()
        c = code
        while guard < 12:
            guard += 1
            p = by_code.get(c, {}).get("parent", "")
            if not p or p in seen or p == c:
                break
            seen.add(p)
            c = p
        return c

    out = []
    for code, d in by_code.items():
        parent = d["parent"]
        top = top_of(code)
        out.append({
            "板块代码": code,
            "板块名称": d["name"],
            "上级代码": parent,
            "上级名称": by_code.get(parent, {}).get("name", "") if parent else "",
            "层级": 2 if parent else 1,
            "顶层代码": top,
            "顶层名称": by_code.get(top, {}).get("name", ""),
        })
    out.sort(key=lambda r: (r["层级"], -int(r["板块代码"]) if r["板块代码"].isdigit() else 0, r["板块代码"]))
    return out, enc, patched, added


def cmd_build(args):
    rows, enc, patched, added = build_rows(args.src, args.patch)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    lv1 = sum(1 for r in rows if r["层级"] == 1)
    print(f"[OK] 板块合集 -> {args.out}")
    print(f"  底座编码 {enc} | 板块 {len(rows)} | 一级 {lv1} | 子板块 {len(rows) - lv1} "
          f"| 补丁校正 {patched} / 新增 {added}")
    if args.verify:
        _verify(args.verify, rows)
    return rows


def _verify(n, rows):
    sys.path.insert(0, HERE)
    from kpl_client import KPLClient, load_config, KPLApiError
    c = KPLClient(load_config(None))
    child = [r for r in rows if r["层级"] == 2 and r["上级代码"]]
    sample = child[:n] if n <= len(child) else child
    ok = bad = err = 0
    print(f"  抽验 parent_plate {len(sample)} 个父子关系 ...")
    for r in sample:
        try:
            d = c.call("parent_plate", StockID=r["板块代码"])
            p = str(d.get("ParentPlateCode") or "").split(",")[0].strip()
            if p == r["上级代码"]:
                ok += 1
            elif p:
                bad += 1
                print(f"    [不符] {r['板块代码']} {r['板块名称']}: 合集={r['上级代码']} 接口={p}")
            else:
                err += 1
        except KPLApiError:
            err += 1
        time.sleep(0.6)
    print(f"  抽验结果: 一致 {ok} / 不符 {bad} / 无值或报错 {err}")


def _watch_names():
    """从 sector_watch 抓取缓存里收集 代码->名称（拿到清单未收录的新题材名）。"""
    names = {}
    for p in glob.glob(WATCH_CACHE_GLOB):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        for k, v in (d.get("calls") or {}).items():
            if not k.startswith("zt_tianti"):
                continue
            for z in (v.get("ZhuShuList") or []):
                if len(z) > 1 and str(z[0]).strip():
                    names[str(z[0]).strip()] = str(z[1]).strip()
    return names


def cmd_augment(args):
    """用 parent_plate 接口校准父子关系 + 增补新题材，写出补丁 CSV（只记变更项）。"""
    sys.path.insert(0, HERE)
    from kpl_client import KPLClient, load_config, KPLApiError
    c = KPLClient(load_config(None))

    base, _ = _read_csv_any(args.src)
    base_by = {}
    for r in base:
        code = (r.get("板块") or "").strip()
        if code:
            base_by[code] = {"name": (r.get("题材") or "").strip(), "parent": (r.get("上级板块") or "").strip()}
    names = _watch_names()
    codes = sorted(set(base_by) | set(names))
    if args.limit:
        codes = codes[: args.limit]

    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = json.load(open(PARENT_CACHE, encoding="utf-8")) if os.path.isfile(PARENT_CACHE) else {}
    fetched = 0
    for code in codes:
        if code in cache:
            continue
        for attempt in range(3):
            try:
                d = c.call("parent_plate", StockID=code)
                cache[code] = str(d.get("ParentPlateCode") or "").split(",")[0].strip()
                break
            except KPLApiError:
                if attempt == 2:
                    cache[code] = "__ERR__"
                time.sleep(0.6 * (attempt + 1))
        fetched += 1
        if fetched % 50 == 0:
            json.dump(cache, open(PARENT_CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
            print(f"  接口校准 {fetched}/{len(codes)} ...", flush=True)
        time.sleep(0.6)
    json.dump(cache, open(PARENT_CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)

    patch_rows = []
    for code in codes:
        newp = cache.get(code, "")
        if newp == "__ERR__":
            continue
        old = base_by.get(code)
        newname = names.get(code) or (old or {}).get("name", "")
        if old is None:
            if newname:  # 清单没有的新题材
                patch_rows.append({"板块代码": code, "板块名称": newname, "上级代码": newp})
        elif newp != old["parent"]:  # 父子关系变更
            patch_rows.append({"板块代码": code, "板块名称": newname or old["name"], "上级代码": newp})

    os.makedirs(os.path.dirname(args.patch) or ".", exist_ok=True)
    with open(args.patch, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=PATCH_COLS)
        w.writeheader()
        w.writerows(patch_rows)
    print(f"[OK] 接口校准完成：本次新取 {fetched} 个，补丁 {len(patch_rows)} 条 -> {args.patch}")
    for r in patch_rows[:30]:
        old = base_by.get(r["板块代码"], {}).get("parent", "<新增>")
        print(f"  {r['板块代码']} {r['板块名称']}: {old or '一级'} -> {r['上级代码'] or '一级'}")
    print("  现在跑 `python sector_universe.py build` 合并补丁生成终版合集")


class Universe:
    def __init__(self, rows):
        self.rows = rows
        self.by_code = {r["板块代码"]: r for r in rows}
        self.by_name = {}
        for r in rows:
            self.by_name.setdefault(r["板块名称"], []).append(r["板块代码"])

    def get(self, code):
        return self.by_code.get(str(code).strip())

    def name(self, code):
        r = self.get(code)
        return r["板块名称"] if r else ""

    def parent(self, code):
        r = self.get(code)
        return r["上级代码"] if r else ""

    def top(self, code):
        r = self.get(code)
        return r["顶层代码"] if r else ""

    def level(self, code):
        r = self.get(code)
        return r["层级"] if r else None

    def children(self, code):
        c = str(code).strip()
        return [r["板块代码"] for r in self.rows if r["上级代码"] == c]

    def is_child(self, code, parent):
        return self.parent(code) == str(parent).strip()

    def codes_by_name(self, name):
        return list(self.by_name.get(str(name).strip(), []))


def load_universe(path=OUT_CSV):
    if not os.path.isfile(path):
        rows, _, _, _ = build_rows()
    else:
        rows, _ = _read_csv_any(path)
        if rows and "板块代码" not in rows[0]:
            rows, _, _, _ = build_rows()
    return Universe(rows)


def cmd_query(args, U):
    targets = []
    if args.code:
        targets = [args.code]
    elif args.name:
        targets = U.codes_by_name(args.name)
        if not targets:
            raise SystemExit(f"未找到板块名称: {args.name}")
    for code in targets:
        r = U.get(code)
        if not r:
            print(f"[{code}] 不在合集")
            continue
        chain = []
        c = code
        for _ in range(8):
            rr = U.get(c)
            if not rr:
                break
            chain.append(f"{c} {rr['板块名称']}")
            if not rr["上级代码"]:
                break
            c = rr["上级代码"]
        print(f"[{code}] {r['板块名称']} | 层级{r['层级']} | 上级 {r['上级代码'] or '—'} {r['上级名称'] or '—'}")
        print(f"  归属链: {' <- '.join(chain)}")
        print(f"  子板块 {len(U.children(code))} 个: " + ", ".join(f"{x} {U.name(x)}" for x in U.children(code)[:12]))


def cmd_children(args, U):
    kids = U.children(args.code)
    print(f"[{args.code} {U.name(args.code)}] 子板块 {len(kids)} 个")
    for c in kids:
        print(f"  {c}  {U.name(c)}")


def cmd_map(args, U):
    codes = []
    if args.codes:
        codes = [x.strip() for x in args.codes.split(",") if x.strip()]
    elif args.file:
        with open(args.file, encoding="utf-8-sig") as f:
            codes = [ln.strip() for ln in f if ln.strip()]
    result = []
    for c in codes:
        r = U.get(c)
        result.append({"code": c, "name": r["板块名称"] if r else "",
                       "top": r["顶层代码"] if r else "", "level": r["层级"] if r else ""})
    if args.format == "csv":
        w = csv.DictWriter(sys.stdout, fieldnames=["code", "name", "top", "level"])
        w.writeheader()
        w.writerows(result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser(description="板块合集：开盘啦板块主数据字典（复盘复用）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("build", help="合并底座+补丁，生成板块合集")
    p.add_argument("--src", default=RAW_CSV)
    p.add_argument("--patch", default=PATCH_CSV)
    p.add_argument("--out", default=OUT_CSV)
    p.add_argument("--verify", type=int, default=0, help="用 parent_plate 抽验N个父子关系，0=不验")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("augment", help="接口校准父子关系+增补新题材，生成补丁")
    p.add_argument("--src", default=RAW_CSV)
    p.add_argument("--patch", default=PATCH_CSV)
    p.add_argument("--limit", type=int, default=0, help="只校准前N个代码(调试)，0=全部")
    p.set_defaults(func=cmd_augment)

    p = sub.add_parser("query", help="查板块父子链")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--code")
    g.add_argument("--name")
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("children", help="列子板块")
    p.add_argument("--code", required=True)
    p.set_defaults(func=cmd_children)

    p = sub.add_parser("map", help="批量代码->名称")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--codes", help="逗号分隔的代码")
    g.add_argument("--file", help="每行一个代码的文件")
    p.add_argument("--format", choices=["json", "csv"], default="json")
    p.set_defaults(func=cmd_map)

    args = ap.parse_args()
    if args.cmd in ("build", "augment"):
        args.func(args)
    else:
        U = load_universe()
        args.func(args, U)


if __name__ == "__main__":
    main()
