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

def split_paragraphs(text):
    """按空行/标题行/编号行拆段落，返回 [(序号, 首行摘要, 全文)]。"""
    lines = text.split("\n")
    blocks = []
    current, heading = [], ""
    for line in lines:
        stripped = line.strip()
        if re.match(r"^#{1,4}\s", stripped) or not stripped:
            if current:
                blocks.append((heading, "\n".join(current)))
                current, heading = [], ""
            if re.match(r"^#{1,4}\s", stripped):
                heading = re.sub(r"^#+\s*", "", stripped)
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
        chart = CHART_MAP.get(best_type, "framework layered")
        results.append({
            "段落序号": index,
            "标题": heading[:40],
            "场景": best_scene,
            "推荐图式": best_type,
            "推荐图型": chart,
            "信号分": best_score,
            "首行摘要": body[:60].replace("\n", " "),
        })

    results.sort(key=lambda r: -r["信号分"])
    if args.out:
        out = Path(args.out)
        with out.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, ["段落序号", "标题", "场景", "推荐图式",
                                        "推荐图型", "信号分", "首行摘要"])
            writer.writeheader()
            writer.writerows(results)
        print(f"OK {out}（{len(results)} 个段落适合配图）")
    else:
        for r in results:
            print(f"[{r['场景']}] {r['标题'][:30]} → {r['推荐图式']} → {r['推荐图型']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
