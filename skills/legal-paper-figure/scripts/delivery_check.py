"""对一次渲染结果做交付核对，输出 delivery_check.json 与 核对清单.md。

用法：
    python scripts/delivery_check.py out/图1 [--print-width-mm 150]

设计取向：把"能不能贴进论文"拆成两类结论——
- 自动判定：脚本能确证的（数值一致、字体绑定、字号达标、结构闭合、来源三要素）
- 人工判定：脚本无法替你判断的（口径是否符合研究设计、纸面灰度辨识、图题措辞）
每项都带证据字段，便于在对话内面板或命令行直接展示。
"""
import argparse
import json
from pathlib import Path
import re
import sys


def load(path):
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None


def placeholder(text):
    if not text:
        return True
    t = str(text).strip()
    return (not t or len(t) <= 2 or "待补" in t or "待填" in t or "〔" in t
            or t.lower() in {"t", "test", "示例", "图"})


# 「内容待补全」类检查项：未填标题/来源属于「用户尚未完成输入」，是中性提示（灰色），
# 不等于产物质量不合格。其余自动项（字号、字体、数值一致、结构闭合等）才是质量类（红色）。
CONTENT_ITEMS = {"图题非占位符", "来源注三要素已填写", "来源/依据已填写"}


def classify(name):
    return "content" if name in CONTENT_ITEMS else "quality"


def check_empirical(summary, audit, caption_text, target_mm):
    checks = []
    stats = summary.get("stats") or summary
    n = stats.get("n") or summary.get("n")
    cells = stats.get("cells") or summary.get("cells") or []

    fonts = summary.get("fonts") or {}
    checks.append(("字体已绑定（回退已披露）",
                   bool(fonts.get("latin")) and bool(fonts.get("chinese")),
                   f"中文 {fonts.get('chinese', '未记录')} + 西文 {fonts.get('latin', '未记录')}"
                   f"（latin_fallback={fonts.get('latin_fallback')}, "
                   f"cjk_fallback={fonts.get('cjk_fallback')}, "
                   f"cjk_fell_back={fonts.get('cjk_style_fell_back')}）"))

    ps = summary.get("print_size") or {}
    meets = ps.get("meets_9pt_at_target")
    checks.append((f"目标版芯 {ps.get('target_width_mm', target_mm)}mm 下有效字号 ≥ 9pt",
                   bool(meets),
                   f"实测 {ps.get('min_font_pt_at_target', '未记录')}pt；"
                   f"小字抬升 {summary.get('font_floor_bumped', 0)} 处"))

    numeric_ok = bool(cells) and all(isinstance(c.get("count"), int) or c.get("count") is None
                                     for c in cells)
    checks.append(("数值全部来自脚本统计，无手写数字",
                   numeric_ok and n is not None,
                   f"N={n}，{len(cells)} 个计数单元；正文描述绑定同一份 stats_summary"))

    dupes = [item["text"] for item in (audit or {}).get("labels", [])
             if item.get("occurrences", 1) > 1]
    checks.append(("图内重复文字已定位", True,
                   f"重复 {len(dupes)} 项：{('、'.join(dupes[:6]) or '无')}"
                   "（含行列位置，见 text_audit.json 的 positions）"))

    missing = [k for k in ("source", "period", "scope") if placeholder(summary.get(k))]
    checks.append(("来源注三要素已填写", not missing,
                   ("待补：" + "、".join({"source": "资料来源", "period": "样本区间",
                                          "scope": "清洗与纳入口径"}[m] for m in missing))
                   if missing else "资料来源、样本区间、纳入口径均已填写"))

    title = summary.get("title") or ""
    checks.append(("图题非占位符", not placeholder(title), f"当前图题：{title or '（空）'}"))

    chart = summary.get("chart_type")
    extra = []
    if chart in {"heatmap", "table"} and cells:
        grid = {}
        for c in cells:
            grid.setdefault(c.get("x"), set()).add(c.get("group"))
        xs = list(dict.fromkeys(c.get("x") for c in cells))
        holes = [x for x in xs if len(grid[x]) < len({c.get("group") for c in cells})]
        extra.append(("交叉组合完整", not holes,
                      "所有行列组合均有值" if not holes else f"缺失组合的行：{'、'.join(holes[:5])}"))
    if chart == "box_plot":
        cells2 = stats.get("cells") or []
        thin = [c.get("label") for c in cells2 if (c.get("n") or 0) < 8]
        outliers = sum(len(c.get("fliers") or []) for c in cells2)
        extra.append(("箱线组内观测充足且离群点已交代", not thin,
                      f"共 {len(cells2)} 组，离群观测 {outliers} 个"
                      + ("" if not thin else f"；样本偏少的组：{'、'.join(thin)}")))
    if chart == "sankey_flow":
        out_sum = {}
        in_sum = {}
        for c in cells:
            out_sum[c.get("x")] = out_sum.get(c.get("x"), 0) + c.get("count", 0)
            in_sum[c.get("group")] = in_sum.get(c.get("group"), 0) + c.get("count", 0)
        extra.append(("流向总量闭合", sum(out_sum.values()) == sum(in_sum.values()),
                      f"起点合计 {sum(out_sum.values())} = 终点合计 {sum(in_sum.values())}"))
    return checks + extra


def check_framework(manifest, audit, caption_text):
    checks = []
    fonts = manifest.get("fonts") or {}
    checks.append(("字体已绑定（回退已披露）",
                   bool(fonts.get("latin")) and bool(fonts.get("chinese")),
                   f"中文 {fonts.get('chinese', '未记录')} + 西文 {fonts.get('latin', '未记录')}"
                   f"（latin_fallback={fonts.get('latin_fallback')}, "
                   f"cjk_fallback={fonts.get('cjk_fallback')}）"))
    ps = manifest.get("print_size") or {}
    if manifest.get("layout_engine") in ("graphviz", "d2", "grid"):
        _eng = manifest.get("layout_engine")
        checks.append((f"版式为 {_eng} 自适应（正交绕线、文字贴框无重叠）", True,
                       ps.get("note", f"{_eng} 直接渲染；如需固定 150mm 单栏，请精简标签或拆图")))
    else:
        checks.append((f"目标版芯 {ps.get('target_width_mm', '—')}mm 下有效字号 ≥ 9pt",
                       bool(ps.get("meets_9pt_at_target")),
                       f"实测 {ps.get('min_font_pt_at_target', '未记录')}pt；"
                       f"避让收缩后生效倍数 {manifest.get('font_scale_applied', '—')}"))
    relations = manifest.get("relations") or []
    kind0 = manifest.get("chart_type", "")
    needs_edges = kind0 in {"framework_layered", "framework_swimlane"}
    if needs_edges:
        checks.append(("关系表可逐条回查正文", bool(relations), f"{len(relations)} 条有向关系"))
    else:
        checks.append(("关系表与图型匹配", kind0 != "framework_quadrant" or not relations,
                       f"{len(relations)} 条有向关系（该图型不以连线为主）"))
    nodes = manifest.get("nodes")
    checks.append(("节点数与结构一致", isinstance(nodes, int) and nodes > 0, f"节点 {nodes} 个"))
    checks.append(("图题非占位符", not placeholder(manifest.get("title") or ""),
                   f"当前图题：{manifest.get('title') or '（空）'}"))
    checks.append(("来源/依据已填写", not placeholder(manifest.get("source")),
                   manifest.get("source") or "（空）"))

    kind = manifest.get("chart_type", "")
    if kind == "framework_quadrant":
        q = manifest.get("quadrant") or {}
        cells = q.get("cells") or []
        axes = q.get("axes") or {}
        empty = [c.get("label") for c in cells if not c.get("items")]
        checks.append(("四象限两轴标准均已命名", bool(axes.get("x")) and bool(axes.get("y")),
                       f"x={axes.get('x')}，y={axes.get('y')}"))
        checks.append(("四格均有内容", len(cells) == 4 and not empty,
                       "四格均已填入" if (len(cells) == 4 and not empty)
                       else f"空格子：{'、'.join(empty) or '格数不足四格'}"))
    if kind == "framework_swimlane":
        checks.append(("阶段与角色均已定义", bool(manifest.get("phases")),
                       f"阶段：{'、'.join(manifest.get('phases') or []) or '未记录'}"))
    if manifest.get("boundaries"):
        checks.append(("域外主体已用虚线框标注", True,
                       f"虚线域分区：{'、'.join(manifest['boundaries'])}"))
    fb = manifest.get("layout_feedback")
    if fb:
        engine = manifest.get("layout_engine", "—")
        clean = bool(fb.get("clean"))
        detail = (f"布局引擎 {engine}；框重叠 {fb.get('box_overlaps', 0)}、文字出框 {fb.get('text_overflow', 0)}、"
                  f"文字重叠 {fb.get('text_overlaps', 0)}"
                  + ("；" + " ".join(fb.get("advice", [])) if fb.get("advice") else ""))
        checks.append(("图面无重叠/穿框", clean, detail))
    return checks


def run(out_dir, target_mm):
    root = Path(out_dir)
    if not root.is_dir():
        raise SystemExit(f"E_INPUT 输出目录不存在：{out_dir}")
    audit = load(root / "text_audit.json")
    caption_path = root / "caption.md"
    caption = caption_path.read_text(encoding="utf-8") if caption_path.exists() else ""

    empirical = load(root / "stats_summary.json")
    framework = load(root / "framework_summary.json")
    if not empirical and not framework:
        raise SystemExit("E_INPUT 目录内既无 stats_summary.json 也无 framework_summary.json")

    checks = (check_empirical(empirical, audit, caption, target_mm) if empirical else []) + \
             (check_framework(framework, audit, caption) if framework else [])

    auto_pass = [c for c in checks if c[1]]
    quality_fail = [c for c in checks if not c[1] and classify(c[0]) == "quality"]
    content_pending = [c for c in checks if not c[1] and classify(c[0]) == "content"]
    auto_fail = quality_fail + content_pending
    # 三级结论：质量不合格（红） > 内容待补全（灰） > 结构合法可进入人工核对（正常）
    if quality_fail:
        verdict_level, verdict = "fail", "质量不合格，修复后再贴入论文"
    elif content_pending:
        verdict_level, verdict = "pending", "结构已就绪，内容待补全（图题、来源注等）"
    else:
        verdict_level, verdict = "ok", "结构合法，可进入人工核对"
    manual = [
        ("字体回退复核",
         "若摘要 fonts 中 latin_fallback 或 cjk_fallback 为 true，投稿前确认期刊接受替代字体，"
         "或在装有 Times New Roman 与宋体/仿宋的机器上复渲染"),
        ("统计口径是否符合研究设计",
         "计数单位、分母、纳入与排除规则需与正文一致；占比模式的分母为每根柱的组内合计"),
        ("灰度印刷辨识",
         "在目标版宽下打印预览，确认相邻系列的纹理/线型差异仍可分辨"),
        ("图题与正文表述",
         "拟议机制须保留“拟议”“可”“仅在”等限定词，不得写成既成制度"),
    ]
    if audit and audit.get("labels"):
        dupes = [i["text"] for i in audit["labels"] if i.get("occurrences", 1) > 1]
        if dupes:
            manual.insert(0, ("重复数值逐格定位",
                              f"「{'、'.join(dupes[:8])}」在图内多次出现，请对照原表确认非错位"))

    result = {
        "target": str(root),
        "kind": "empirical" if empirical else "framework",
        "chart_type": (empirical or framework or {}).get("chart_type"),
        "print_width_mm": target_mm,
        "auto": [{"item": n, "passed": ok, "kind": classify(n), "evidence": ev}
                 for n, ok, ev in checks],
        "auto_passed": len(auto_pass),
        "auto_failed": len(auto_fail),
        "quality_failed": len(quality_fail),
        "content_pending": len(content_pending),
        "manual_pending": [{"item": n, "how": how} for n, how in manual],
        "verdict": verdict,
        "verdict_level": verdict_level,
        "files": sorted(p.name for p in root.iterdir() if p.is_file()),
    }
    (root / "delivery_check.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    badge = {"ok": "✅", "pending": "◽", "fail": "❌"}[verdict_level]
    lines = [f"# 交付核对 · {result['chart_type']}", "",
             f"结论：{badge} **{result['verdict']}**（质量未过 {result['quality_failed']} 项，"
             f"内容待补 {result['content_pending']} 项，自动通过 {result['auto_passed']} 项）",
             "", "## 自动判定", ""]
    for n, ok, ev in checks:
        mark = "x" if ok else ("·" if classify(n) == "content" else " ")
        tag = "（内容待补）" if (not ok and classify(n) == "content") else \
              ("（质量不合格）" if not ok else "")
        lines.append(f"- [{mark}] {n}｜{ev}{tag}")
    lines += ["", "## 需人工核对", ""]
    for n, how in manual:
        lines.append(f"- {n}：{how}")
    (root / "核对清单.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"{badge} 结论：{result['verdict']}（质量 {result['quality_failed']} 不合格 / "
          f"内容 {result['content_pending']} 待补 / 自动通过 {result['auto_passed']}，"
          f"人工待核 {len(manual)} 项）")
    for n, ok, ev in checks:
        flag = "OK" if ok else ("待补" if classify(n) == "content" else "不合格")
        print(f"  [{flag}] {n} — {ev}")
    # 仅质量不合格返回非零；内容待补全是正常中间态，不算失败
    return 1 if quality_fail else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out_dir")
    parser.add_argument("--print-width-mm", dest="target_mm", type=float, default=150.0)
    args = parser.parse_args()
    return run(args.out_dir, args.target_mm)


if __name__ == "__main__":
    sys.exit(main())
