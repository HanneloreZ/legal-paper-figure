"""扫描论文/草稿文档，识别适合配图的段落并推荐图型。

用法：
    python scripts/scan_document.py 论文草稿.md [--out 推荐清单.csv]
    python scripts/scan_document.py 论文草稿.md --out 推荐清单.csv

原理：按段落拆分，对每段做关键词打分（数据信号 / 流程信号 / 框架信号 /
比较信号 / 因果信号），输出结构化推荐清单 CSV，供 render_batch.py 消费。
纯规则匹配，零网络、零模型调用——模型端可在此清单基础上做精细推荐。
"""
import argparse
import csv
import re
import sys
from pathlib import Path

SIGNALS = {
    "数据实证": [
        (r"占比|比例|百分比|%", "构成与占比"),
        (r"逐年|历年|年度|趋势|增长|下降|上升|变化", "趋势折线"),
        (r"均值|中位数|均值差|标准差|离散|分布|分位数", "箱线/分布"),
        (r"对比|差异|显著|高于|低于|高于对照组", "分组柱/比较"),
        (r"交叉|交互|联合分布", "热力/交叉"),
        (r"流转|流向|移送|转入|转出|阶段", "桑基/流转"),
        (r"件|宗|起|例|篇|条", "计数类"),
    ],
    "路径与原则解释": [
        (r"审查|判断|要件|条件|分支|递进|层次", "分层路径"),
        (r"第一步|第二步|首先|其次|再次|最后|随后", "流程步骤"),
        (r"原则|权衡|比例|衡量|例外|但书", "原则层级"),
        (r"现行|拟议|重构|改革|方案", "现行对照"),
    ],
    "方案与制度机制": [
        (r"主体|角色|各方|多方|协同|共治|合作", "多主体关系"),
        (r"权责|职责|分工|职能", "权责分配"),
        (r"机制|架构|体系|框架|模式", "制度架构"),
        (r"监管|平台|企业|行业协会|用户", "治理网络"),
    ],
}

CHART_MAP = {
    "构成与占比": "pie 或 stacked_bar",
    "趋势折线": "trend_line",
    "箱线/分布": "box_plot",
    "分组柱/比较": "grouped_bar",
    "热力/交叉": "heatmap",
    "桑基/流转": "sankey_flow",
    "计数类": "grouped_bar",
    "分层路径": "framework layered",
    "流程步骤": "framework swimlane 或 layered",
    "原则层级": "framework layered",
    "现行对照": "framework layered（同构双图）",
    "多主体关系": "framework governance",
    "权责分配": "framework governance",
    "制度架构": "framework layered",
    "治理网络": "framework governance",
}

# 规范主图型：单个合法 --chart-type token，使扫描清单可直接喂 render_batch。
# 框架图（layered/governance/swimlane/quadrant）需用户补「结构文件」列，实证图补「数据文件/x列/y列」。
CHART_PRIMARY = {
    "构成与占比": "stacked_bar",
    "趋势折线": "trend_line",
    "箱线/分布": "box_plot",
    "分组柱/比较": "grouped_bar",
    "热力/交叉": "heatmap",
    "桑基/流转": "sankey_flow",
    "计数类": "grouped_bar",
    "分层路径": "layered",
    "流程步骤": "swimlane",
    "原则层级": "layered",
    "现行对照": "layered",
    "多主体关系": "governance",
    "权责分配": "governance",
    "制度架构": "layered",
    "治理网络": "governance",
}
FRAMEWORK_PRIMARY = {"layered", "governance", "swimlane", "quadrant"}

# 与 render_batch 清单列名对齐：扫描先填能推断的列，数据/结构绑定列留空待用户补。
MANIFEST_HEADER = ["图号", "图型", "标题", "输出名", "回答什么问题", "章节锚点",
                   "数据文件", "x列", "y列", "分组列", "结构文件", "单位",
                   "来源", "区间", "口径", "色阶", "排序", "占比",
                   "场景", "图式族", "备选图型", "信号分"]

HEADING_RE = re.compile(
    r"^(#{1,4}\s"
    r"|[一二三四五六七八九十]+、"
    r"|（[一二三四五六七八九十\d]+）"
    r"|第[一二三四五六七八九十百\d]+[章节節部篇]"
    r"|\d+[\.、]\s*\S)")


def split_paragraphs(text):
    """按空行 / markdown 标题 / 中文编号小标题拆段落，返回 [(标题, 正文)]。"""
    lines = text.split("\n")
    blocks = []
    current, heading = [], ""
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if current:
                blocks.append((heading, "\n".join(current)))
                current, heading = [], ""
            continue
        is_md = re.match(r"^#{1,4}\s", stripped)
        is_num = bool(HEADING_RE.match(stripped)) and len(stripped) <= 30
        if is_md or is_num:
            if current:
                blocks.append((heading, "\n".join(current)))
                current = []
            heading = re.sub(r"^#+\s*", "", stripped) if is_md else stripped
        else:
            current.append(stripped)
    if current:
        blocks.append((heading, "\n".join(current)))
    return blocks


def score_block(text):
    scores = {}
    for scene, patterns in SIGNALS.items():
        best_score, best_type = 0, ""
        for pattern, fig_type in patterns:
            hits = len(re.findall(pattern, text))
            if hits > best_score:
                best_score, best_type = hits, fig_type
        if best_score:
            scores[scene] = (best_score, best_type)
    return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="论文草稿 Markdown / TXT")
    parser.add_argument("--out", default=None, help="推荐清单 CSV 输出路径")
    parser.add_argument("--min-score", type=int, default=2, help="最低命中分，默认 2")
    args = parser.parse_args()

    src = Path(args.input)
    if not src.exists():
        print(f"E_INPUT 文件不存在：{src}", file=sys.stderr)
        sys.exit(2)
    text = src.read_text(encoding="utf-8")
    blocks = split_paragraphs(text)
    if not blocks:
        print("E_INPUT 文档为空或无法拆分段落", file=sys.stderr)
        sys.exit(2)

    results = []
    for index, (heading, body) in enumerate(blocks, 1):
        scores = score_block(body)
        if not scores:
            continue
        best_scene = max(scores, key=lambda s: scores[s][0])
        best_score, best_type = scores[best_scene]
        if best_score < args.min_score:
            continue
        primary = CHART_PRIMARY.get(best_type, "grouped_bar")
        results.append({
            "图型": primary,
            "标题": (heading.strip() or body.split("\n", 1)[0].strip())[:40],
            "回答什么问题": body[:60].replace("\n", " "),
            "章节锚点": f"段落{index}",
            "单位": "件",
            "来源": "【待补资料来源】",
            # 框架图补结构文件，实证图补数据文件/列名——扫描无法推断，留空待用户填
            "数据文件": "" if primary in FRAMEWORK_PRIMARY else "【待补：脱敏CSV路径】",
            "结构文件": "【待补：结构JSON路径】" if primary in FRAMEWORK_PRIMARY else "",
            "场景": best_scene,
            "图式族": best_type,
            "备选图型": CHART_MAP.get(best_type, primary),
            "信号分": best_score,
        })

    results.sort(key=lambda r: -r["信号分"])
    for seq, r in enumerate(results, 1):  # 补图号/输出名，使清单即开即用
        r["图号"] = f"图{seq}"
        r["输出名"] = f"fig{seq:02d}"
    if args.out:
        out = Path(args.out)
        with out.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, MANIFEST_HEADER, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)
        print(f"OK {out}（{len(results)} 个段落适合配图，可直接作为 render_batch 清单使用；"
              "补齐「数据文件/结构文件」等空列后运行：python scripts/render_batch.py " + str(out) + "）")
    else:
        for r in results:
            print(f"[{r['场景']}] {r['图号']} 「{r['标题'][:30]}」 → 图型：{r['图型']}"
                  f"（备选 {r['备选图型']}，图式族 {r['图式族']}，信号分 {r['信号分']}）")
        if results:
            print("\n提示：加 --out 清单.csv 可直接生成 render_batch 可用的图清单。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
