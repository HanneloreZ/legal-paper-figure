"""Render verified table data as a publication figure and a statistical summary."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import shutil
from statistics import median
import sys
from tempfile import mkdtemp
import unicodedata
import warnings

sys.dont_write_bytecode = True
from validate_and_mask import UserError, local_path, read_data, run_logged

TEMPLATES = ("trend_line", "stacked_bar", "grouped_bar", "box_plot", "sankey_flow", "heatmap", "pie")
GRAYS = ("#1f1f1f", "#595959", "#8c8c8c", "#bfbfbf", "#e6e6e6")
COLORS = ("#263d47", "#58757b", "#a08a72", "#b4c6c8", "#e6dad0")
HATCHES = ("", "///", "...", "xxx", "\\\\\\")
STYLES = ("-", "--", "-.", ":", (0, (5, 2, 1, 2, 1, 2)))
MARKERS = ("o", "s", "^", "D", "v")
# 中文风格预设（数字与西文始终锁定 Times New Roman 回退链）
CJK_STYLE_PRESETS = {
    "auto": ("FangSong", "STFangsong", "Songti SC", "SimSun", "Noto Serif CJK SC"),
    "songti": ("Songti SC", "SimSun", "NSimSun", "STSong", "Noto Serif CJK SC"),
    "fangsong": ("STFangsong", "FangSong", "FangSong_GB2312", "Noto Serif CJK SC"),
    "kaiti": ("Kaiti SC", "STKaiti", "KaiTi", "楷体", "AR PL UKai CN", "Noto Serif CJK SC"),
}
CJK_FONTS = CJK_STYLE_PRESETS["auto"]
INK = "#1f1f1f"


def number(value, count):
    try:
        text = str(value).strip()
        if len(text) > 30:
            raise InvalidOperation
        result = Decimal(text)
        if not result.is_finite() or result < 0 or result > 10**12:
            raise InvalidOperation
        if result == 0:
            return Decimal(0)
        if len(result.as_tuple().digits) > 16 or result.normalize().as_tuple().exponent < -8:
            raise InvalidOperation
        if count and result != result.to_integral_value():
            raise InvalidOperation
        return result.normalize()
    except (InvalidOperation, ValueError):
        raise UserError("E_NUMBER", "频数须为非负整数，箱线图须为有限非负数，请检查空值、单位和数量级。") from None


def label(value, max_length=30):
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise UserError("E_LABEL", "标签须是经脱敏的短文本或整数。")
    value = str(value).strip()
    if not value or len(value) > max_length or any(
        unicodedata.category(char) in {"Cc", "Cf"} for char in value
    ) or "【已遮盖】" in value:
        raise UserError("E_LABEL", f"标签须非空、单行、至多 {max_length} 字，且不能含遮盖占位。")
    return value


def display(value, digits=2):
    with localcontext() as context:
        context.prec = 40
        rounded = value.quantize(Decimal(10) ** -digits, rounding=ROUND_HALF_UP)
        return format(rounded.normalize(), "f")


def exact(value):
    return format(value.normalize(), "f")


def fonts(fig, plt, fallback, cjk_style="auto"):
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font
    from matplotlib.text import Text

    def find(names):
        for name in names:
            try:
                path = font_manager.findfont(name, fallback_to_default=False)
            except ValueError:
                continue
            return name, FT2Font(path)
        return None, None

    latin_candidates = ("Times New Roman", "Liberation Serif", "DejaVu Serif") if fallback else ("Times New Roman",)
    latin_name, latin = find(latin_candidates)
    style = cjk_style if cjk_style in CJK_STYLE_PRESETS else "auto"
    chinese_name, chinese = find(CJK_STYLE_PRESETS[style])
    style_fell_back = False
    if chinese is None and style != "auto":
        # 指定风格缺失时退回 auto 链并在摘要中记录，而不是硬报错
        chinese_name, chinese = find(CJK_STYLE_PRESETS["auto"])
        style_fell_back = True
    texts = fig.findobj(Text)
    all_chars = {char for item in texts for char in item.get_text() if not char.isspace()}
    if latin is None:
        raise UserError("E_FONT", "未找到 Times New Roman。安装合法可用字体，或明确接受 --allow-latin-fallback。")
    missing = {char for char in all_chars if not latin.get_char_index(ord(char))}
    if missing and (chinese is None or any(not chinese.get_char_index(ord(char)) for char in missing)):
        raise UserError("E_FONT", "字体无法覆盖图中文字。安装仿宋、宋体或 Noto Serif CJK SC 后重试。")
    families = [name for name in (latin_name, chinese_name) if name]
    for item in texts:
        item.set_fontfamily(families)
        item.set_parse_math(False)
        item.set_usetex(False)
    plt.rcParams["font.family"] = families
    return {"latin": latin_name, "chinese": chinese_name, "latin_fallback": latin_name != "Times New Roman",
            "cjk_style_fell_back": style_fell_back}


def plotting(svg_text_mode="none"):
    # svg_text_mode: none=SVG 保留真 <text> 元素（Word/Illustrator 可直接改字，默认）；
    #                path=字形转轮廓（目标机缺字体也不跑位，适合终稿归档）
    os.environ["MPLCONFIGDIR"] = str(local_path(".legal_figure_mpl"))
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        raise UserError("E_DEP", "缺少 Matplotlib。请先在当前环境安装兼容版本。") from None
    matplotlib.rcdefaults()
    plt.rcParams.update({
        "axes.spines.right": False, "axes.spines.top": False,
        "font.size": 10, "text.parse_math": False, "axes.unicode_minus": False,
        "axes.formatter.useoffset": False, "hatch.linewidth": 0.55,
        "axes.edgecolor": INK, "text.color": INK, "xtick.color": INK,
        "ytick.color": INK, "svg.fonttype": svg_text_mode, "svg.hashsalt": "legal-paper-figure",
    })
    return plt


def text_audit(fig, destination):
    """导出图内全部文字清单，供逐条校对防错字。"""
    from matplotlib.text import Text

    collected = []
    for item in fig.findobj(Text):
        raw = item.get_text().strip()
        if raw and raw not in collected:
            collected.append(raw)
    (destination / "text_audit.json").write_text(
        json.dumps({"all_text": collected, "count": len(collected),
                    "note": "请逐条核对图内文字无误后，再确认贴入论文"},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return collected


@contextmanager
def output_directory(raw, checked):
    target = local_path(raw)
    checked([target.relative_to(Path.cwd().resolve()).as_posix()])
    target.mkdir(parents=True, exist_ok=False)
    temporary = None
    try:
        temporary = Path(mkdtemp(prefix=".render-", dir=target))
        yield temporary
        for item in temporary.iterdir():
            item.replace(target / item.name)
    except BaseException:
        shutil.rmtree(target)
        raise
    finally:
        if temporary is not None and temporary.is_dir():
            temporary.rmdir()


def export(fig, destination, stem, png=True):
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("error", message=r"Glyph .* missing from font")
            warnings.filterwarnings("error", message=r"constrained_layout not applied.*")
            fig.canvas.draw()
            fig.savefig(destination / (stem + ".svg"), facecolor="white",
                        metadata={"Date": None, "Creator": "legal-paper-figure"})
            if png:
                fig.savefig(destination / (stem + ".png"), dpi=300, facecolor="white",
                            metadata={"Software": "legal-paper-figure"})
    except UserWarning:
        raise UserError("E_LAYOUT", "图中文字超出字体覆盖或可用版面，请缩短标签或增大版面。") from None


def ordered(list_of_labels, order):
    values = list(dict.fromkeys(list_of_labels))
    if order == "numeric":
        try:
            if any(not re.fullmatch(r"[1-9][0-9]{3}", value) for value in values):
                raise ValueError
            return sorted(values, key=int)
        except ValueError:
            raise UserError("E_ORDER", "趋势图的横轴须为不重复语义的整数年份。") from None
    return values


def summarize(rows, args):
    chart = args.chart_type
    group_col = args.group_col
    required = [args.x_col]
    if args.y_col:
        required.append(args.y_col)
    if chart in {"grouped_bar", "stacked_bar", "sankey_flow", "heatmap"} and not group_col:
        raise UserError("E_FIELDS", "此图需要 --group-col，桑基图的该列为终点类别。")
    if group_col:
        required.append(group_col)
    if chart == "box_plot" and (group_col or args.count_rows):
        raise UserError("E_FIELDS", "箱线图用 --x-col 指定分组，--y-col 指定每行的观测值。")
    if len(set(required)) != len(required):
        raise UserError("E_FIELDS", "横轴、数值和分组须使用不同字段。")
    if not isinstance(rows, list) or not rows:
        raise UserError("E_FORMAT", "统计图输入须为非空表格或 JSON 对象数组。")
    values = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict) or any(key not in row for key in required):
            raise UserError("E_FIELDS", "部分行缺少所选字段，请按口径提供完整数据。")
        key = (label(row[args.x_col], 18), label(row[group_col], 18) if group_col else "样本")
        value = Decimal(1) if args.count_rows else number(row[args.y_col], count=chart != "box_plot")
        values[key].append(value)
    x_labels = ordered((name for name, _ in values), "numeric" if chart == "trend_line" else "input")
    groups = ordered((group for _, group in values), "input")
    if len(x_labels) > (15 if chart == "trend_line" else 8) or len(groups) > 5:
        raise UserError("E_LAYOUT", "标签或系列过多，请拆图或按有依据的口径合并。")
    if args.percent and chart != "stacked_bar":
        raise UserError("E_OPTION", "--percent 仅用于计算每个堆叠柱内部占比。")
    if chart == "trend_line" and len(x_labels) < 2:
        raise UserError("E_SAMPLE", "趋势图至少需要两个时间点。")
    if chart == "pie" and len(x_labels) > 6:
        raise UserError("E_LAYOUT", "饼图类别不宜超过 6 个，请合并为“其他”或改用横向条形图。")
    if chart == "trend_line" and any((name, group) not in values for name in x_labels for group in groups):
        raise UserError("E_SAMPLE", "趋势图须显式提供各系列每个时间点的数值，缺失值请勿用零代替。")
    if chart in {"stacked_bar", "grouped_bar", "heatmap"} and any(
        (name, group) not in values for name in x_labels for group in groups
    ):
        raise UserError("E_SAMPLE", "组合不完整。经确认的零值须显式填 0，未知组合请重新选择比较范围。")
    if chart == "box_plot":
        if any(len(sample) < 5 for sample in values.values()):
            raise UserError("E_SAMPLE", "箱线图每组至少需要 5 条观测，样本不足可改用个体点表。")
        cells = []
        box_data = []
        for name in x_labels:
            sample = sorted(values[(name, "样本")])
            q1, mid, q3 = (quantile(sample, numerator) for numerator in (1, 2, 3))
            reach = (q3 - q1) * Decimal("1.5")
            low = next(value for value in sample if value >= q1 - reach)
            high = next(value for value in reversed(sample) if value <= q3 + reach)
            fliers = [value for value in sample if value < low or value > high]
            stats = {
                "label": name, "n": len(sample), "mean": display(sum(sample) / len(sample)),
                "median": exact(mid), "q1": exact(q1), "q3": exact(q3),
                "min": exact(sample[0]), "max": exact(sample[-1]),
                "whisker_low": exact(low), "whisker_high": exact(high),
                "fliers": [exact(value) for value in fliers],
            }
            cells.append(stats)
            box_data.append({
                "label": name, "med": float(mid), "q1": float(q1), "q3": float(q3),
                "whislo": float(low), "whishi": float(high), "fliers": list(map(float, fliers)),
            })
        return {"n": len(rows), "input_rows": len(rows), "cells": cells}, x_labels, groups, box_data

    totals = {key: sum(sample) for key, sample in values.items()}
    n = sum(totals.values())
    if n == 0:
        raise UserError("E_SAMPLE", "总频数为零，无法生成有效统计图。")
    if chart == "sankey_flow" and sum(count > 0 for count in totals.values()) < 2:
        raise UserError("E_SAMPLE", "桑基图至少需要两条非零流。单条流请直接文字说明。")
    subtotals = {name: sum(totals.get((name, group), 0) for group in groups) for name in x_labels}
    if args.percent and any(total == 0 for total in subtotals.values()):
        raise UserError("E_SAMPLE", "占比图中存在分母为零的类别，请使用频数图。")
    cells = [
        {"x": name, "group": group, "count": int(count),
         "overall_pct": display(count * 100 / n),
         "within_x_pct": display(count * 100 / subtotals[name]) if subtotals[name] else None}
        for (name, group), count in totals.items()
    ]
    plotted = {
        key: float(count * 100 / subtotals[key[0]]) if args.percent else float(count)
        for key, count in totals.items()
    }
    result = {
        "n": int(n), "input_rows": len(rows), "cells": cells,
        "cell_mean": display(n / len(cells)), "cell_median": exact(median(totals.values())),
        "cell_min": int(min(totals.values())), "cell_max": int(max(totals.values())),
        "x_totals": {name: int(value) for name, value in subtotals.items()},
    }
    return result, x_labels, groups, plotted


def quantile(sample, numerator):
    index, remainder = divmod((len(sample) - 1) * numerator, 4)
    if not remainder:
        return sample[index]
    return sample[index] + (sample[index + 1] - sample[index]) * Decimal(remainder) / 4


def draw_flow(ax, starts, ends, data, colors, n, source_label, target_label, unit):
    from matplotlib.path import Path as Shape
    from matplotlib.patches import PathPatch, Rectangle

    def allocate(labels, totals):
        cursor = 0.04
        slots = {}
        for name in labels:
            if not totals[name]:
                continue
            size = totals[name] / n * 0.75
            slots[name] = [cursor, size]
            cursor += size + 0.16 / max(1, len(labels) - 1)
        return slots

    src = allocate(starts, {name: sum(data.get((name, end), 0) for end in ends) for name in starts})
    dst = allocate(ends, {name: sum(data.get((start, name), 0) for start in starts) for name in ends})
    src_cursor = {name: start for name, (start, _) in src.items()}
    dst_cursor = {name: start for name, (start, _) in dst.items()}
    for i, start in enumerate(starts):
        for end in ends:
            count = data.get((start, end), 0)
            if not count:
                continue
            size = count / n * 0.75
            left, right = src_cursor[start], dst_cursor[end]
            coords = [(0.23, left), (0.42, left), (0.58, right), (0.77, right),
                      (0.77, right + size), (0.58, right + size), (0.42, left + size),
                      (0.23, left + size), (0.23, left)]
            codes = [Shape.MOVETO, Shape.CURVE4, Shape.CURVE4, Shape.CURVE4,
                     Shape.LINETO, Shape.CURVE4, Shape.CURVE4, Shape.CURVE4, Shape.CLOSEPOLY]
            ax.add_patch(PathPatch(Shape(coords, codes), facecolor=colors[i % 5], alpha=0.78,
                                   edgecolor=INK, linewidth=0.45, hatch=HATCHES[i % 5]))
            src_cursor[start] += size
            dst_cursor[end] += size

    for slots, node_x, text_x, align in ((src, 0.21, 0.197, "right"), (dst, 0.77, 0.802, "left")):
        previous = 0
        for name, (bottom, size) in slots.items():
            ax.add_patch(Rectangle((node_x, bottom), 0.02, size, facecolor=INK))
            center = max(previous + 0.078, bottom + size / 2)
            tag = "\n".join(name[index:index + 9] for index in range(0, len(name), 9))
            anchor = node_x if align == "right" else node_x + 0.02
            ax.annotate(tag, xy=(anchor, bottom + size / 2), xytext=(text_x, center),
                        ha=align, va="center", fontsize=9,
                        arrowprops={"arrowstyle": "-", "color": "#777777",
                                    "shrinkA": 2, "shrinkB": 1, "linewidth": 0.5})
            previous = center
    ax.text(0.20, 0.995, source_label, fontsize=10, ha="right", va="bottom")
    ax.text(0.80, 0.995, target_label, fontsize=10, ha="left", va="bottom")
    ax.text(0.5, 0.995, f"计量单位　{unit}", fontsize=9, ha="center", va="bottom")
    ax.set(xlim=(0, 1), ylim=(0, 1.08))
    ax.axis("off")


def draw_heatmap(ax, args, summary, x_labels, groups, unit):
    from matplotlib.patches import Rectangle

    values = {(cell["x"], cell["group"]): cell["count"] for cell in summary["cells"]}
    darkest = summary["cell_max"]
    gray_steps = ("#f6f6f6", "#dadada", "#b7b7b7", "#8b8b8b", "#575757", "#242424")
    for row, group in enumerate(groups):
        for column, category in enumerate(x_labels):
            count = values[category, group]
            level = (count * (len(gray_steps) - 1)) // darkest
            ax.add_patch(Rectangle((column - 0.5, row - 0.5), 1, 1,
                                   facecolor=gray_steps[level], edgecolor="white", linewidth=1.25))
            ax.text(column, row, str(count), ha="center", va="center",
                    color="white" if level >= 4 else INK, fontsize=10)
    ax.set(
        xlim=(-0.5, len(x_labels) - 0.5), ylim=(len(groups) - 0.5, -0.5),
        xlabel=label(args.x_col), ylabel=label(args.group_col),
    )
    ax.set_xticks(range(len(x_labels)), x_labels)
    ax.set_yticks(range(len(groups)), groups)
    ax.tick_params(length=0)
    ax.spines[["left", "bottom"]].set_visible(False)
    ax.set_title(f"单位 {unit}　颜色越深表示频数越高", loc="left", fontsize=9, pad=12)


def draw_chart(plt, args, summary, x_labels, groups, data, title, unit):
    chart = args.chart_type
    size = (7.5, 4.5) if args.width == "wide" else (5.4, 3.75)
    if chart == "sankey_flow":
        size = (max(8, size[0]), max(4.5, size[1]))
    fig, ax = plt.subplots(figsize=size, layout="constrained")
    colors = GRAYS if args.theme == "grayscale_print" else COLORS
    if chart == "sankey_flow":
        draw_flow(ax, x_labels, groups, data, colors, summary["n"],
                  label(args.x_col, 18), label(args.group_col, 18), unit)
    elif chart == "heatmap":
        draw_heatmap(ax, args, summary, x_labels, groups, unit)
    elif chart == "pie":
        parts, share = [], []
        cells = {cell["x"]: cell for cell in summary["cells"]}
        for name in x_labels:
            cell = cells.get(name)
            parts.append(float(cell["count"]) if cell else 0.0)
            share.append(f"{name} {cell['overall_pct']}%" if cell else name)
        wedges, _ = ax.pie(parts, startangle=90, counterclock=False,
                           colors=[colors[i % len(colors)] for i in range(len(parts))],
                           wedgeprops={"edgecolor": INK, "linewidth": 0.7})
        for wedge, hatch in zip(wedges, HATCHES):
            wedge.set_hatch(hatch)
        ax.legend(wedges, share, loc="center left", bbox_to_anchor=(1.02, 0.5),
                  frameon=False, fontsize=9)
    else:
        xx = list(map(int, x_labels)) if chart == "trend_line" else list(range(len(x_labels)))
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dedede", linewidth=0.6, linestyle="--")
        ax.set_ylabel("占比（%）" if args.percent else unit)
        if chart == "box_plot":
            artists = ax.bxp(data, positions=xx, patch_artist=True, widths=0.5,
                             medianprops={"color": INK, "linewidth": 1.3},
                             flierprops={"markersize": 3, "markerfacecolor": "white"})
            for box in artists["boxes"]:
                box.set(facecolor="#e6e6e6", edgecolor=INK, hatch="///")
        else:
            floor = [0.0] * len(xx)
            for i, group in enumerate(groups):
                series = [data[(name, group)] for name in x_labels]
                if chart == "trend_line":
                    ax.plot(xx, series, color=colors[min(i, 2)], marker=MARKERS[i],
                            linestyle=STYLES[i], linewidth=1.55, label=group, markersize=4)
                elif chart == "stacked_bar":
                    ax.bar(xx, series, 0.64, bottom=floor, color=colors[i], hatch=HATCHES[i],
                           edgecolor=INK, linewidth=0.55, label=group)
                    floor = [base + value for base, value in zip(floor, series)]
                else:
                    width = 0.8 / len(groups)
                    centers = [index + (i - (len(groups) - 1) / 2) * width for index in xx]
                    ax.bar(centers, series, width, color=colors[i], hatch=HATCHES[i],
                           edgecolor=INK, linewidth=0.55, label=group)
            ax.set_ylim(bottom=0, top=100 if args.percent else None)
            if args.group_col:
                ax.legend(loc="lower left", bbox_to_anchor=(0, 1.015), frameon=False,
                          ncol=min(3, len(groups)), handlelength=2.4, fontsize=9,
                          borderaxespad=0)
        rotate = 30 if max(map(len, x_labels)) > 6 or len(x_labels) > 7 else 0
        ax.set_xticks(xx, x_labels, rotation=rotate, ha="right" if rotate else "center")
        ax.set_xlabel(label(args.x_col))
    if args.in_figure_title:
        fig.suptitle(title, fontsize=12)
    return fig


def caption(args, title, unit, summary):
    source = label(args.source, 120) if args.source else "【待补数据出处】"
    period = label(args.period, 60) if args.period else "【待补样本区间】"
    scope = label(args.scope, 160) if args.scope else "【待补清洗与纳入规则】"
    chart = args.chart_type
    n = summary["n"]
    if chart == "box_plot":
        cells = summary["cells"]
        cell = cells[0]
        body = (
            f"图中纳入{n}条有效观测，按{args.x_col}分别展示样本内分布。"
            f"其中，{cell['label']}组有{cell['n']}条观测，中位数为{cell['median']}，"
            f"第一和第三四分位数分别为{cell['q1']}和{cell['q3']}，计量单位为{unit}。"
            "图中箱体对应中间一半观测的分布区间，箱内横线表示中位数，须外观测单独标出。"
        )
    elif chart == "trend_line":
        pairs = sorted(summary["x_totals"].items(), key=lambda item: int(item[0]))
        first, last = pairs[0], pairs[-1]
        body = (
            f"图中各时间点的合计频数为{n}。按图示分组加总，"
            f"{first[0]}年的频数为{first[1]}，{last[0]}年为{last[1]}。"
            "折线依次连接各观测年份，仅用于描述设定口径下的样本分布。"
            "比较不同年份时应结合资料覆盖区间和纳入规则，尤其应区分完整观察年度与截尾年度。"
        )
    else:
        def compare_value(item):
            if args.percent:
                return Fraction(item["count"], summary["x_totals"][item["x"]])
            return item["count"]

        cell = max(summary["cells"], key=compare_value)
        ties = sum(compare_value(item) == compare_value(cell) for item in summary["cells"])
        if chart == "sankey_flow":
            focus = f"从“{cell['x']}”流向“{cell['group']}”"
        else:
            axis_label = f"{cell['x']}年" if args.x_col in {"年份", "年度"} else f"“{cell['x']}”"
            focus = f"{axis_label}的“{cell['group']}”"
        measurement = "组内占比" if args.percent else "频数"
        leader = measurement + ("并列最高的组合之一为" if ties > 1 else "最高的组合为")
        pct = (f"在横轴所属类别内部占{cell['within_x_pct']}%"
               if args.percent else f"占全图有效频数的{cell['overall_pct']}%")
        body = (
            f"按图注所列纳入规则，图中合计频数为{n}。{leader}{focus}，"
            f"频数为{cell['count']}，{pct}。比较各组合时应沿用同一计数单位和分母口径，"
            "以图示样本构成为解释范围。各组所覆盖的观察条件应结合来源注和样本说明一并核对。"
        )
    prefix = f"图{args.figure_number}" if args.figure_number else "图〔待编号〕"
    ready = bool(args.source and args.period and args.scope)
    summary.update({"source": source, "period": period, "scope": scope,
                    "text_status": "待人工复核" if ready else "待补来源口径",
                    "description": body, "unit": unit, "chart_type": chart,
                    "percent_denominator": "x_total" if args.percent else None,
                    "rounding": "显示值四舍五入至多两位小数"})
    return f"{prefix}　{title.rstrip('。')}\n\n资料来源　{source.rstrip('。')}。样本区间为{period}，有效 N = {n}。{scope.rstrip('。')}。\n\n{body}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("--chart-type", required=True, choices=TEMPLATES)
    parser.add_argument("--title", required=True)
    parser.add_argument("--x-col", required=True)
    measure = parser.add_mutually_exclusive_group(required=True)
    measure.add_argument("--y-col")
    measure.add_argument("--count-rows", action="store_true", help="每行计为一个已去重的观察单位")
    parser.add_argument("--group-col")
    parser.add_argument("--unit", required=True, help="纵轴标签，注明统计单位")
    parser.add_argument("--percent", action="store_true")
    parser.add_argument("--theme", choices=("grayscale_print", "academic_color"), default="grayscale_print")
    parser.add_argument("--grayscale-print", dest="theme", action="store_const", const="grayscale_print")
    parser.add_argument("--width", choices=("wide", "single"), default="wide")
    parser.add_argument("--figure-number", type=int)
    parser.add_argument("--in-figure-title", action="store_true")
    parser.add_argument("--source")
    parser.add_argument("--period")
    parser.add_argument("--scope")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--allow-latin-fallback", action="store_true")
    parser.add_argument("--cjk-style", choices=tuple(CJK_STYLE_PRESETS), default="auto",
                        help="中文风格：songti 宋体 / fangsong 仿宋 / kaiti 楷体 / auto；数字西文固定 Times New Roman")
    parser.add_argument("--palette", help="逗号分隔十六进制色板，覆盖默认灰度/学术配色")
    parser.add_argument("--font-scale", type=float, default=1.0, help="全局字号缩放系数")
    parser.add_argument("--style-file", help="样式 JSON（palette/font_scale/cjk_style/svg_text_mode）")
    parser.add_argument("--svg-text-mode", choices=("none", "path"), default="none",
                        help="none=SVG 文字可编辑（默认）；path=字形转轮廓归档")
    args = parser.parse_args()
    try:
        if args.style_file:
            style = json.loads(Path(args.style_file).read_text(encoding="utf-8"))
            args.palette = style.get("palette", args.palette)
            args.font_scale = style.get("font_scale", args.font_scale)
            args.cjk_style = style.get("cjk_style", args.cjk_style)
            args.svg_text_mode = style.get("svg_text_mode", args.svg_text_mode)
        if args.palette:
            custom = tuple(c.strip() for c in args.palette.split(",") if c.strip())
            if len(custom) < 2:
                raise UserError("E_OPTION", "--palette 至少需要 2 个颜色。")
            global GRAYS
            GRAYS = custom
    except UserError as exc:
        print(f"{exc.code}  {exc}", file=sys.stderr)
        return 2

    def action(checked):
        _, headers, rows = read_data(args.input)
        checked([dict.fromkeys(headers or ()), rows, args.title, args.unit,
                 args.source, args.period, args.scope, args.x_col, args.y_col, args.group_col])
        title, unit = label(args.title, 64), label(args.unit, 30)
        if args.figure_number is not None and args.figure_number < 1:
            raise UserError("E_OPTION", "图号须为正整数。")
        summary, labels, groups, values = summarize(rows, args)
        copy = caption(args, title, unit, summary)
        plt = plotting(args.svg_text_mode)
        if args.font_scale and args.font_scale != 1.0:
            for key in ("font.size", "axes.labelsize", "axes.titlesize",
                        "xtick.labelsize", "ytick.labelsize"):
                base = plt.rcParams[key]
                if isinstance(base, (int, float)):
                    plt.rcParams[key] = round(base * args.font_scale, 1)
            legend_base = plt.rcParams["legend.fontsize"]
            if isinstance(legend_base, (int, float)):
                plt.rcParams["legend.fontsize"] = round(legend_base * args.font_scale, 1)
        fig = draw_chart(plt, args, summary, labels, groups, values, title, unit)
        try:
            summary["fonts"] = fonts(fig, plt, args.allow_latin_fallback, args.cjk_style)
            summary["theme"] = args.theme
            summary["cjk_style"] = args.cjk_style
            summary["palette"] = list(GRAYS)
            summary["font_scale"] = args.font_scale
            summary["svg_text_mode"] = args.svg_text_mode
            summary["input_measure"] = "row_count" if args.count_rows else "value_column"
            with output_directory(args.out_dir, checked) as destination:
                export(fig, destination, "chart")
                text_audit(fig, destination)
                (destination / "caption.md").write_text(copy, encoding="utf-8")
                (destination / "stats_summary.json").write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
                files = sorted(item.name for item in destination.iterdir())
        finally:
            plt.close(fig)
        relative = local_path(args.out_dir).relative_to(Path.cwd().resolve())
        return [(relative / item).as_posix() for item in files]

    return run_logged("empirical", args.chart_type, action)


if __name__ == "__main__":
    raise SystemExit(main())
