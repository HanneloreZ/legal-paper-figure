"""按配图清单一次渲染整篇论文的图件，并汇总全篇核对表。

用法：
    python scripts/render_batch.py 配图清单.csv --style style.json --out-dir out/全篇
    python scripts/render_batch.py 配图清单.json --out-dir out/全篇

清单每行（或每个对象）描述一张图：
    必填：图号、图型、标题、输出名
    数据图：数据文件、x列、y列、单位；可选 分组列、占比、横向、排序
    框架图：结构文件（JSON 路径）
    通用可选：来源、区间、口径、关注类别、关注取值、备注（该图回答什么问题）

输出：
    out/全图/<图名>/...            每张图的完整产物（含 delivery_check.json）
    out/全篇核对表.md              全篇汇总：逐图结论、待人工核对项、插入位置
    out/batch_summary.json         机器可读汇总
"""
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent

DATA_KEYS = ("x列", "y列", "单位", "分组列", "占比", "横向", "排序", "关注类别", "关注取值",
             "小多图", "读数", "色阶")
FRAMEWORK_TYPES = {"layered", "governance", "swimlane", "quadrant"}
ALIASES = {"图号": "图号", "图型": "图型", "标题": "标题", "输出名": "输出名",
           "数据文件": "数据文件", "结构文件": "结构文件", "x列": "x列", "y列": "y列",
           "单位": "单位", "分组列": "分组列", "来源": "来源", "区间": "区间",
           "口径": "口径", "章节锚点": "章节锚点", "回答什么问题": "回答什么问题",
           "关注类别": "关注类别", "关注取值": "关注取值", "占比": "占比", "横向": "横向",
           "排序": "排序", "小多图": "小多图", "读数": "读数", "色阶": "色阶"}


def truthy(value):
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on", "是", "开"}


def read_manifest(path):
    p = Path(path)
    if p.suffix.lower() == ".json":
        rows = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(rows, dict):
            rows = rows.get("figures") or rows.get("清单") or []
    else:
        with p.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            expected = len(reader.fieldnames or [])
        with p.open(encoding="utf-8-sig", newline="") as f:
            for number, raw in enumerate(csv.reader(f), 1):
                if number > 1 and raw and len(raw) != expected:
                    raise SystemExit(
                        f"E_FIELDS 清单第 {number} 行有 {len(raw)} 列，表头为 {expected} 列；"
                        "请补齐空字段，否则末尾内容会错位。")
    if not rows:
        raise SystemExit("E_INPUT 配图清单为空")
    out = []
    for index, row in enumerate(rows, 1):
        item = {ALIASES.get(k.strip(), k.strip()): (v or "").strip()
                for k, v in row.items() if k}
        for key in ("图型", "标题"):
            if not item.get(key):
                raise SystemExit(f"E_FIELDS 清单第 {index} 行缺少「{key}」")
        item.setdefault("输出名", f"fig{index:02d}")
        out.append(item)
    return out


def run(cmd):
    proc = subprocess.run([sys.executable] + cmd, capture_output=True, text=True)
    detail = (proc.stderr or proc.stdout).strip().splitlines()
    return proc.returncode, (detail[-1] if detail else "")


def materialize_structure(row, out_dir):
    """框架图的标题与依据写在结构 JSON 里：清单若给出不同取值，生成注入后的副本。"""
    src = Path(row["结构文件"])
    doc = json.loads(src.read_text(encoding="utf-8"))
    changed = False
    if row.get("标题") and doc.get("title") != row["标题"]:
        doc["title"] = row["标题"]
        changed = True
    if row.get("来源"):
        source = row["来源"]
        if row.get("区间"):
            source += f"。样本区间为{row['区间']}"
        if row.get("口径"):
            source += f"。{row['口径']}"
        if doc.get("source") != source:
            doc["source"] = source
            changed = True
    if not changed:
        return str(src)
    target = Path(out_dir).parent / (Path(out_dir).name + ".input.json")
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return str(target)


def build_command(row, out_dir, style, print_mm, dpi):
    kind = row["图型"]
    base = ["--out-dir", str(out_dir)]
    common = ["--print-width-mm", str(print_mm), "--dpi", str(dpi)]
    if style:
        common += ["--style-file", str(style)]
    if row.get("色阶"):
        common += ["--palette-preset", row["色阶"]]
    if row.get("图号"):
        common += ["--figure-number", row["图号"]]
    if row.get("结构文件"):
        return ["render_framework_svg.py", materialize_structure(row, out_dir)] + base + common
    if kind in FRAMEWORK_TYPES:
        raise SystemExit(f"E_FIELDS 图型「{kind}」需要提供结构文件列")
    script = ["render_empirical_chart.py", row["数据文件"], "--chart-type", kind,
              "--title", row["标题"]]
    if row.get("x列"):
        script += ["--x-col", row["x列"]]
    if row.get("y列"):
        script += ["--y-col", row["y列"]]
    if row.get("单位"):
        script += ["--unit", row["单位"]]
    if row.get("分组列"):
        script += ["--group-col", row["分组列"]]
    if truthy(row.get("占比")):
        script.append("--percent")
    if truthy(row.get("横向")):
        script += ["--horizontal"]
        if row.get("排序"):
            script += ["--sort", row["排序"]]
    if truthy(row.get("小多图")):
        script.append("--small-multiples")
    if truthy(row.get("读数")):
        script.append("--show-values")
    if row.get("关注类别"):
        script += ["--focus", row["关注类别"]]
    if row.get("关注取值"):
        script += ["--focus-x", row["关注取值"]]
    if row.get("来源"):
        script += ["--source", row["来源"]]
    if row.get("区间"):
        script += ["--period", row["区间"]]
    if row.get("口径"):
        script += ["--scope", row["口径"]]
    return script + base + common


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", help="配图清单 CSV/TSV/JSON")
    parser.add_argument("--style", default=None, help="统一 style.json（全篇同风格）")
    parser.add_argument("--out-dir", default="out/全篇")
    parser.add_argument("--print-width-mm", dest="print_mm", type=float, default=150.0)
    parser.add_argument("--dpi", type=int, default=300)
    args = parser.parse_args()

    rows = read_manifest(args.manifest)
    root = Path(args.out_dir)
    root.mkdir(parents=True, exist_ok=True)
    results = []
    for row in rows:
        target = root / row["输出名"]
        cmd = build_command(row, target, args.style, args.print_mm, args.dpi)
        code, note = run([str(SCRIPTS / cmd[0])] + cmd[1:])
        entry = {"图号": row.get("图号", ""), "图型": row["图型"], "标题": row["标题"],
                 "输出名": row["输出名"], "章节锚点": row.get("章节锚点", ""),
                 "回答什么问题": row.get("回答什么问题", ""), "render_exit": code,
                 "render_note": note if code else ""}
        if code == 0:
            check_code, check_note = run([str(SCRIPTS / "delivery_check.py"), str(target),
                                          "--print-width-mm", str(args.print_mm)])
            summary = target / "delivery_check.json"
            if summary.exists():
                data = json.loads(summary.read_text(encoding="utf-8"))
                entry.update({"auto_passed": data["auto_passed"], "auto_failed": data["auto_failed"],
                              "manual_pending": len(data["manual_pending"]),
                              "failed_items": [a["item"] for a in data["auto"] if not a["passed"]],
                              "verdict": data["verdict"]})
            else:
                entry.update({"auto_passed": 0, "auto_failed": 0, "verdict": "未生成核对结果"})
        else:
            entry["verdict"] = "渲染失败"
        results.append(entry)
        flag = "OK " if entry["verdict"].startswith("可进入") else "!! "
        print(f"{flag}{row.get('图号', '—')} {row['图型']} {row['标题'][:22]} — {entry['verdict']}"
              + (f"（{entry.get('render_note', '')[:70]}）" if entry["render_exit"] else ""))

    failed = [r for r in results if not r["verdict"].startswith("可进入")]
    lines = ["# 全篇配图核对表", "",
             f"共 {len(results)} 张，{len(results) - len(failed)} 张通过自动核对，"
             f"{len(failed)} 张存在问题。", ""]
    if failed:
        lines += ["## 需处理", "", "| 图号 | 图型 | 标题 | 结论 | 未通过项 / 原因 |", "| --- | --- | --- | --- | --- |"]
        for r in failed:
            detail = "、".join(r.get("failed_items") or []) or r.get("render_note", "")
            lines.append(f"| {r['图号']} | {r['图型']} | {r['标题']} | {r['verdict']} | {detail} |")
        lines.append("")
    lines += ["## 全部图件", "", "| 图号 | 图型 | 标题 | 自动通过 | 人工待核 | 建议插入位置 | 该图回答的问题 |",
              "| --- | --- | --- | ---: | ---: | --- | --- |"]
    for r in results:
        lines.append(f"| {r['图号']} | {r['图型']} | {r['标题']} | {r.get('auto_passed', 0)} | "
                     f"{r.get('manual_pending', 0)} | {r['章节锚点'] or '待标注'} | "
                     f"{r['回答什么问题'] or '—'} |")
    lines += ["", "## 交付前仍需人工确认", "",
              "- 每张图的统计口径与正文表述是否一致（逐图见 `<输出名>/核对清单.md`）",
              "- 在目标版芯下打印预览，确认灰度纹理与线型仍可分辨",
              "- 图题编号与论文正文交叉引用是否对应",
              "- 拟议机制是否保留「拟议」「可」「仅在」等限定词"]
    (root / "全篇核对表.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "batch_summary.json").write_text(
        json.dumps({"total": len(results), "problem": len(failed), "figures": results},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n汇总：{root / '全篇核对表.md'}（{len(results)} 张，{len(failed)} 张需处理）")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
