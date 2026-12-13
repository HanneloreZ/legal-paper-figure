"""Render an explicitly declared review path or governance framework."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from render_empirical_chart import (CJK_STYLE_PRESETS, INK, apply_font_scale, apply_text_overrides,
                                     enforce_min_font, export, fit_to_print_width, fonts, is_draft, label,
                                     output_directory, plotting, print_size_report, self_check_preview,
                                     tag_text_ids, text_audit)

# 构型预设：从期刊范式与工作台范式中抽象出的可编辑骨架，只生成结构 JSON，
# 渲染仍由本脚本完成，避免前端即兴作图带来的数值与文字失真。
PRESETS = {
    "triad-dual-track": {
        "layout": "governance",
        "title": "三极双轨互构〔示例标题，请替换〕",
        "source": "【待补依据】",
        "groups": [
            {"id": "core", "label": "主体极"},
            {"id": "support", "label": "支撑极"},
            {"id": "context", "label": "环境极", "boundary": True},
        ],
        "nodes": [
            {"id": "n1", "label": "核心机制", "section": "core"},
            {"id": "n2", "label": "运行轨道一", "section": "support"},
            {"id": "n3", "label": "运行轨道二", "section": "support"},
            {"id": "n4", "label": "外部约束", "section": "context"},
        ],
        "edges": [
            {"from": "n1", "to": "n2", "label": "输入"},
            {"from": "n1", "to": "n3", "label": "输出"},
            {"from": "n4", "to": "n1", "label": "约束"},
        ],
    },
    "crown-crescent": {
        "layout": "layered",
        "title": "顶冠双列·外环约束〔示例标题，请替换〕",
        "source": "【待补依据】",
        "layers": [
            {"id": "crown", "label": "顶层主导机制"},
            {"id": "column", "label": "并列双列"},
            {"id": "outer", "label": "外围系统", "boundary": True},
        ],
        "nodes": [
            {"id": "c1", "label": "总则性判断", "section": "crown"},
            {"id": "a1", "label": "左列要件", "section": "column"},
            {"id": "b1", "label": "右列要件", "section": "column"},
            {"id": "o1", "label": "外部衔接", "section": "outer"},
        ],
        "edges": [
            {"from": "c1", "to": "a1", "label": "分流"},
            {"from": "c1", "to": "b1", "label": "分流"},
            {"from": "a1", "to": "o1"},
        ],
    },
}
from validate_and_mask import UserError, local_path, read_data, run_logged


def items(raw, key, limit, fields, required=True, optional_extra=None):
    values = raw.get(key)
    minimum = 1 if required else 0
    if not isinstance(values, list) or not minimum <= len(values) <= limit:
        raise UserError("E_STRUCTURE", f"{key} 须有 {minimum} 至 {limit} 项。")
    optional = ({"label"} if key == "edges" else set()) | set(optional_extra or ())
    for value in values:
        if not isinstance(value, dict) or not fields <= value.keys() or value.keys() - fields - optional:
            raise UserError("E_STRUCTURE", f"{key} 字段须为 " + "、".join(sorted(fields)) + "。")
    return values


def identifier(value):
    token = label(value, 24)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", token):
        raise UserError("E_STRUCTURE", "结构 ID 须以拉丁字母开头，仅用字母、数字、下划线或短横线。")
    return token


def parse(raw):
    if not isinstance(raw, dict) or raw.get("layout") not in ("layered", "governance", "swimlane", "quadrant"):
        raise UserError("E_STRUCTURE", "layout 须指定 layered、governance、swimlane 或 quadrant。")
    if raw["layout"] == "quadrant":
        axes, cells, title = parse_quadrant(raw)
        source = label(raw["source"], 120) if raw.get("source") else "【待补依据】"
        description = label(raw["description"], 160) if "description" in raw else ""
        return "quadrant", {}, {}, [], title, source, description, axes, cells, set()
    mode = raw["layout"]
    key = "layers" if mode == "layered" else "groups"
    extra = {"phases"} if mode == "swimlane" else set()
    if raw.keys() - {"layout", "title", key, "nodes", "edges", "source", "description"} - extra:
        raise UserError("E_STRUCTURE", "结构包含未定义的顶层字段。")
    sections = {}
    boundaries = set()
    for section in items(raw, key, 5, {"id", "label"}, optional_extra={"boundary"}):
        token = identifier(section["id"])
        if token in sections:
            raise UserError("E_STRUCTURE", "分区 ID 须唯一。")
        sections[token] = label(section["label"], 16)
        if section.get("boundary"):
            boundaries.add(token)
    phases, placement = {}, {}
    if mode == "swimlane":
        for phase in items(raw, "phases", 5, {"id", "label"}):
            token = identifier(phase["id"])
            if token in phases:
                raise UserError("E_STRUCTURE", "阶段 ID 须唯一。")
            phases[token] = label(phase["label"], 16)
        if len(phases) < 2:
            raise UserError("E_STRUCTURE", "泳道图至少需要两个阶段。")
    nodes = {}
    slots = set()
    fields = {"id", "label", "section"}
    if phases:
        fields.add("phase")
    for node in items(raw, "nodes", 15, fields):
        token = identifier(node["id"])
        section = identifier(node["section"])
        if token in nodes or section not in sections:
            raise UserError("E_STRUCTURE", "节点 ID 须唯一，且节点须属于已定义分区。")
        if phases:
            phase = identifier(node["phase"])
            if phase not in phases or (section, phase) in slots:
                raise UserError("E_STRUCTURE", "泳道节点须归入已定义阶段，每个主体与阶段的交叉格至多一个节点。")
            slots.add((section, phase))
            placement[token] = phase
        nodes[token] = (section, label(node["label"], 32))
    sizes = Counter(section for section, _ in nodes.values())
    if not phases and any(not 1 <= sizes[key] <= 3 for key in sections):
        raise UserError("E_STRUCTURE", "各分区须有 1 至 3 个节点。")
    edges = []
    seen = set()
    indexes = {section: index for index, section in enumerate(sections)}
    for edge in items(raw, "edges", 16, {"from", "to"}, required=mode in {"layered", "swimlane"}):
        start, end = identifier(edge["from"]), identifier(edge["to"])
        if start not in nodes or end not in nodes or start == end or (start, end) in seen:
            raise UserError("E_STRUCTURE", "连线须连接两个不同的现有节点，且同方向连线须唯一。")
        if mode == "layered" and indexes[nodes[start][0]] > indexes[nodes[end][0]]:
            raise UserError("E_STRUCTURE", "分层图不得逆序，请确认是否应采用治理框架图。")
        edge_label = label(edge["label"], 12) if "label" in edge else ""
        edges.append((start, end, edge_label))
        seen.add((start, end))
    title = label(raw.get("title"), 64)
    source = label(raw["source"], 120) if raw.get("source") else "【待补依据】"
    description = label(raw["description"], 160) if "description" in raw else ""
    return mode, sections, nodes, edges, title, source, description, phases, placement, boundaries


def wrap_node(text):
    chars = max(3, WRAP_CHARS)
    return "\n".join(text[index:index + chars] for index in range(0, len(text), chars))


def U(value):
    """版宽自适应：把设计尺寸按目标印刷版宽等比放大，使节点框与文字的
    物理比例保持不变（否则缩小画布会让文字溢出一个本来合身的框）。"""
    return value * G


G = 1.0
WRAP_CHARS = 11  # 由 main() 按目标版宽与节点框宽重算（见 set_wrap_metrics）


def set_wrap_metrics(mode, phase_count, print_width_mm, font_scale):
    """按最终版宽计算节点每行字数。

    固定 11 字换行是为约 216mm 宽的设计稿定的；缩到 150mm 版芯后
    框的毫米宽度变小，同样的字数会撑破边框，脚本只能把字号压到 5pt 左右。
    这里改为按框宽反推每行字数，让 9pt 以上重新变得可容纳。
    """
    global G, WRAP_CHARS
    G = 1.0
    span = (2.04 + 2.56 * phase_count + 0.33) if mode == "swimlane" else 10.0
    box_mm = (1.70 / span) * print_width_mm  # 与边界校验使用同一内框宽度
    glyph_mm = 9.5 * font_scale * 0.3528  # 中文字宽约等于字号
    WRAP_CHARS = max(3, int(box_mm / glyph_mm))



def parse_quadrant(raw):
    """四象限分类矩阵：两个可复核的维度交叉，把论证对象归入四格。"""
    axes = raw.get("axes")
    cells = raw.get("cells")
    if not isinstance(axes, dict) or set(axes) != {"x", "y"}:
        raise UserError("E_STRUCTURE", "quadrant 需要 axes 含 x 与 y 两项。")
    for axis in axes.values():
        if not {"label", "low", "high"} <= set(axis) or set(axis) - {"label", "low", "high"}:
            raise UserError("E_STRUCTURE", "每个轴须提供 label、low、high。")
    if not isinstance(cells, list) or len(cells) != 4:
        raise UserError("E_STRUCTURE", "quadrant 需要恰好四个 cells。")
    parsed = []
    for cell in cells:
        if not {"id", "label", "items"} <= set(cell) or set(cell) - {"id", "label", "items"}:
            raise UserError("E_STRUCTURE", "每个象限须有 id、label 与 items。")
        items_list = cell["items"]
        if not isinstance(items_list, list) or not 1 <= len(items_list) <= 4:
            raise UserError("E_STRUCTURE", "每个象限的 items 须为 1 至 4 项。")
        parsed.append((identifier(cell["id"]), label(cell["label"], 14),
                       [label(text, 18) for text in items_list]))
    if raw.keys() - {"layout", "title", "axes", "cells", "source", "description"}:
        raise UserError("E_STRUCTURE", "结构包含未定义的顶层字段。")
    return axes, parsed, label(raw.get("title"), 64)


def draw_quadrant(plt, axes, cells, title):
    """绘制 2×2 矩阵：浅灰交替底色、居中坐标轴与端点标签，象限内列出条目。"""
    from matplotlib.patches import Rectangle, FancyArrow

    fig, ax = plt.subplots(figsize=(8.0, 6.2))
    fig.subplots_adjust(left=0.06, right=0.97, top=0.93, bottom=0.06)
    ax.set(xlim=(0, 10), ylim=(0, 10))
    ax.axis("off")
    shades = ("#f4f3ef", "#ffffff", "#ffffff", "#f4f3ef")
    order = {"q1": (0, 5), "q2": (5, 5), "q3": (0, 0), "q4": (5, 0)}
    texts = []
    for index, (cell_id, cell_label, items) in enumerate(cells):
        x0, y0 = order.get(cell_id, (0 if index % 2 == 0 else 5, 5 if index < 2 else 0))
        ax.add_patch(Rectangle((x0, y0), 5, 5, facecolor=shades[index],
                               edgecolor="#d5d3cc", linewidth=0.7))
        texts.append(ax.text(x0 + 2.5, y0 + 4.35, cell_label, ha="center", va="center",
                             fontsize=10.5, color=INK, fontweight="bold"))
        for row, item in enumerate(items):
            texts.append(ax.text(x0 + 0.45, y0 + 3.5 - row * 0.78, "· " + item,
                                 ha="left", va="center", fontsize=9.5, color=INK))
    ax.plot([5, 5], [0.15, 9.85], color=INK, linewidth=1.0, zorder=4)
    ax.plot([0.15, 9.85], [5, 5], color=INK, linewidth=1.0, zorder=4)
    ax.annotate(axes["y"]["high"], xy=(5.2, 9.6), fontsize=9, color="#595959", va="top")
    ax.annotate(axes["y"]["low"], xy=(5.2, 0.5), fontsize=9, color="#595959", va="bottom")
    ax.annotate(axes["x"]["low"], xy=(0.2, 4.75), fontsize=9, color="#595959", ha="left", va="top")
    ax.annotate(axes["x"]["high"], xy=(9.8, 4.75), fontsize=9, color="#595959", ha="right", va="top")
    texts.append(ax.text(5, 9.95, axes["y"]["label"], ha="center", va="bottom", fontsize=9.5, color=INK))
    texts.append(ax.text(5, 0.02, axes["x"]["label"], ha="center", va="top", fontsize=9.5, color=INK))
    edge_texts = []
    return fig, ax, texts, edge_texts


def draw(plt, mode, sections, nodes, edges, boundaries=()):
    from matplotlib.patches import FancyArrowPatch, Rectangle
    from matplotlib.path import Path

    # 每个分区只有一个节点时压缩行高，避免治理图大片留白
    per_section = Counter(sec for sec, _ in nodes.values())
    step = 1.55 if max(per_section.values(), default=1) > 1 else 1.12
    height = U(step) * len(sections) + U(0.18)
    fig, ax = plt.subplots(figsize=(8.5, height))
    fig.subplots_adjust(left=0.012, right=0.99, top=0.985, bottom=0.025)
    if mode == "governance":
        fig.set_size_inches(max(8.5, 2.9 * len(sections)), max(4.1, U(step) * 3))
    ax.set(xlim=(0, 10), ylim=(height, 0))
    ax.axis("off")
    positions = {}
    texts = []
    for row, (section, title) in enumerate(sections.items()):
        top = row * U(step) + U(0.25)
        if section in boundaries:
            # 域外主体／制度边界：虚线框 + 更浅底色，与域内实线框形成双编码
            ax.add_patch(Rectangle((U(0.12), top), U(8.98), U(0.96),
                                   facecolor="#fbfbfa", edgecolor="#8c8c8c",
                                   linewidth=0.85, linestyle=(0, (4, 2.4))))
        else:
            ax.add_patch(Rectangle((U(0.12), top), U(8.98), U(0.96), facecolor="#f4f3ef",
                                   edgecolor="#d5d3cc", linewidth=0.65))
        ax.text(U(0.35), top + U(0.48), wrap_node(title), ha="left", va="center", fontsize=9)
        section_nodes = [token for token, data in nodes.items() if data[0] == section]
        for column, token in enumerate(section_nodes):
            x = U(2.92) + column * U(2.10) + U(3 - len(section_nodes)) * U(1.05)
            y = top + U(0.48)
            positions[token] = (x, y, row)
            ax.add_patch(Rectangle((x - U(0.90), y - U(0.36)), U(1.80), U(0.72), facecolor="white",
                                   edgecolor=INK, linewidth=0.83, zorder=3))
            texts.append(ax.text(x, y, wrap_node(nodes[token][1]), ha="center", va="center",
                                 fontsize=9.5, zorder=4, linespacing=1.06))

    ports = []
    for start, end, _ in edges:
        row_s, row_t = positions[start][2], positions[end][2]
        direction = 1 if row_t > row_s else -1
        ports.append(((start, direction), (end, direction if row_s == row_t else -direction)))
    active = Counter(port for pair in ports for port in pair)
    used = Counter()
    edge_texts = []
    for index, ((start, end, edge_label), (source_port, target_port)) in enumerate(zip(edges, ports)):
        sx, sy, row_s = positions[start]
        tx, ty, row_t = positions[end]
        sx += U(1.25) * ((used[source_port] + 1) / (active[source_port] + 1) - 0.5)
        tx += U(1.25) * ((used[target_port] + 1) / (active[target_port] + 1) - 0.5)
        used[source_port] += 1
        used[target_port] += 1
        offset = U(0.43) + U(0.30) * (index + 1) / (len(edges) + 1)
        direction, end_direction = source_port[1], target_port[1]
        start_point = (sx, sy + direction * U(0.36))
        end_point = (tx, ty + end_direction * U(0.36))
        gap_a = sy + direction * offset
        gap_b = ty + end_direction * offset
        if abs(row_t - row_s) <= 1:
            points = [start_point, (sx, gap_a), (tx, gap_a), end_point]
        else:
            rail = U(9.20) + U(0.64) * (index + 1) / (len(edges) + 1)
            points = [start_point, (sx, gap_a), (rail, gap_a), (rail, gap_b), (tx, gap_b), end_point]
        shape = Path(points, [Path.MOVETO] + [Path.LINETO] * (len(points) - 1))
        ax.add_patch(FancyArrowPatch(path=shape, arrowstyle="-|>", mutation_scale=8,
                                     linewidth=0.82, color=INK, zorder=2))
        if edge_label:
            before, after = (points[1], points[2]) if abs(row_t - row_s) <= 1 else (points[-3], points[-2])
            wide = abs(before[0] - after[0]) > U(0.5)
            x = (before[0] + after[0]) / 2 if wide else before[0] + U(0.12)
            edge_texts.append(ax.text(x, before[1], edge_label, ha="center" if wide else "left",
                                      va="center", fontsize=8, zorder=5,
                                      bbox={"facecolor": "white", "edgecolor": "none", "pad": 1}))
    return fig, ax, texts, edge_texts


def draw_swimlane(plt, sections, nodes, edges, phases, placement):
    from matplotlib.patches import FancyArrowPatch, Rectangle
    from matplotlib.path import Path

    width = U(2.04) + U(2.56) * len(phases) + U(0.33)
    height = U(0.98) + U(1.42) * len(sections) + U(0.21)
    fig, ax = plt.subplots(figsize=(width, height))
    fig.subplots_adjust(left=0.016, right=0.984, top=0.97, bottom=0.03)
    ax.set(xlim=(0, width), ylim=(height, 0))
    ax.axis("off")
    columns = {phase: U(3.32) + U(2.56) * i for i, phase in enumerate(phases)}
    rows = {role: U(1.68) + U(1.42) * i for i, role in enumerate(sections)}
    ax.add_patch(Rectangle((U(0.10), U(0.14)), width - U(0.30), U(0.62),
                           facecolor="#deddd6", edgecolor="none"))
    ax.text(U(0.24), U(0.46), "实施主体", ha="left", va="center", fontsize=9)
    for phase, x in columns.items():
        ax.text(x, U(0.46), wrap_node(phases[phase]), ha="center", va="center", fontsize=9)
        ax.plot((x - U(1.28), x - U(1.28)), (U(0.84), height - U(0.17)),
                linestyle=":", color="#c5c3bc", linewidth=0.65, zorder=1)
    for role, y in rows.items():
        ax.add_patch(Rectangle((U(0.10), y - U(0.59)), width - U(0.30), U(1.18),
                               facecolor="#f5f4f0", edgecolor="none", zorder=0))
        ax.text(U(0.24), y, wrap_node(sections[role]), ha="left", va="center", fontsize=9)
    positions, texts, edge_texts = {}, [], []
    for node, (role, text) in nodes.items():
        x, y = columns[placement[node]], rows[role]
        positions[node] = x, y
        ax.add_patch(Rectangle((x - U(0.90), y - U(0.37)), U(1.80), U(0.74), zorder=3,
                               facecolor="white", edgecolor=INK, linewidth=0.78))
        texts.append(ax.text(x, y, wrap_node(text), ha="center", va="center", fontsize=9.5, zorder=4))
    for index, (start, end, text) in enumerate(edges):
        sx, sy = positions[start]
        tx, ty = positions[end]
        back = tx < sx
        direction = -1 if back else 1
        source = (sx + direction * U(0.90), sy)
        target = (tx - direction * U(0.90), ty)
        lead = (sx + direction * U(1.16), sy)
        approach = (tx - direction * U(1.16), ty)
        if tx == sx:
            target, approach = (tx + U(0.90), ty), (tx + U(1.16), ty)
        if abs(tx - sx) < U(2.60):
            points = [source, lead, (lead[0], ty), target]
            if sy == ty:
                points = [source, target]
        else:
            rail = sy - U(0.58) - U(0.03) * (index % 4)
            points = [source, lead, (lead[0], rail), (approach[0], rail), approach, target]
        shape = Path(points, [Path.MOVETO] + [Path.LINETO] * (len(points) - 1))
        ax.add_patch(FancyArrowPatch(path=shape, arrowstyle="-|>", mutation_scale=8, color=INK,
                                     linewidth=0.86, linestyle="--" if back else "-", zorder=2))
        if text:
            if sy == ty and len(points) == 2:
                x, y = (sx + tx) / 2, sy - U(0.14)
            elif len(points) == 4:
                x, y = lead[0], (sy + ty) / 2
            else:
                x, y = (lead[0] + approach[0]) / 2, points[2][1]
            edge_texts.append(ax.text(x, y, text, ha="center", va="center", fontsize=8, zorder=5,
                                      bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.9}))
    return fig, ax, texts, edge_texts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", help="框架结构 JSON；使用 --emit-preset 时可省略")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--figure-number", type=int)
    parser.add_argument("--svg-only", action="store_true")
    parser.add_argument("--dpi", type=int, default=300, choices=(200, 300, 600),
                        help="位图导出分辨率，默认 300；投稿需高清可选 600")
    parser.add_argument("--self-check-mm", dest="self_check_mm", type=float, default=0,
                        help="额外输出按该版宽实寸排版的 self_check.png，供 Word 1:1 目检")
    parser.add_argument("--min-font-pt", dest="min_font_pt", type=float, default=9.0,
                        help="印刷有效字号下限，低于该值的文字先抬升再检查溢出；填 0 关闭")
    parser.add_argument("--text-overrides", dest="text_overrides", default=None,
                        help="文字替换映射 JSON（键=图内现有文字，值=替换文字）；应用情况记录进摘要")
    parser.add_argument("--emit-preset", choices=tuple(PRESETS), default=None,
                        help="只生成该构型的结构 JSON 供编辑，不渲染")
    parser.add_argument("--allow-latin-fallback", action="store_true")
    parser.add_argument("--cjk-style", choices=tuple(CJK_STYLE_PRESETS), default="auto",
                        help="中文风格：songti/fangsong/kaiti/auto；数字西文固定 Times New Roman")
    parser.add_argument("--font-scale", type=float, default=1.0, help="整幅等比缩放系数（画布与字号同步）")
    parser.add_argument("--print-width-mm", dest="print_width_mm", type=float, default=150.0,
                        help="目标印刷版宽，用于换算有效字号，默认 150mm")
    parser.add_argument("--style-file", help="样式 JSON（cjk_style/font_scale/print_width_mm/svg_text_mode）")
    parser.add_argument("--svg-text-mode", choices=("none", "path"), default="none")
    try:
        args = parser.parse_args()
        if args.style_file:
            style = json.loads(Path(args.style_file).read_text(encoding="utf-8"))
            args.cjk_style = style.get("cjk_style", args.cjk_style)
            args.font_scale = style.get("font_scale", args.font_scale)
            args.print_width_mm = style.get("print_width_mm", args.print_width_mm)
            args.svg_text_mode = style.get("svg_text_mode", args.svg_text_mode)
        if not 0.5 <= args.font_scale <= 3:
            raise UserError("E_OPTION", "font_scale 取 0.5 至 3。")
        if args.print_width_mm <= 0:
            raise UserError("E_OPTION", "print_width_mm 须为正数。")
    except (UserError, OSError, ValueError) as exc:
        print(f"E_OPTION  样式参数无效：{exc}", file=sys.stderr)
        return 2

    if not args.emit_preset and not args.input:
        print("E_OPTION  需要提供结构 JSON，或使用 --emit-preset 生成骨架。", file=sys.stderr)
        return 2
    if args.emit_preset:
        out_dir = local_path(args.out_dir if args.out_dir else ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / ("preset_" + args.emit_preset + ".json")
        path.write_text(json.dumps(PRESETS[args.emit_preset], ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        print("OK", path.relative_to(local_path(".")).as_posix())
        return 0

    def action(checked):
        _, headers, raw = read_data(args.input)
        checked([dict.fromkeys(headers or ()), raw])
        (mode, sections, nodes, edges, title, source, description,
         phases, placement, boundaries) = parse(raw)
        checked([], actual_template="framework_" + mode)
        if args.figure_number is not None and args.figure_number < 1:
            raise UserError("E_OPTION", "图号须为正整数。")
        plt = plotting(args.svg_text_mode)
        set_wrap_metrics(mode, len(phases) if phases else 3, args.print_width_mm, args.font_scale)
        quadrant_payload = None
        if mode == "quadrant":
            # parse() 把 axes 与 cells 放在 phases / placement 位上返回
            axes_spec, quadrant_cells = phases, placement
            fig, ax, texts, edge_texts = draw_quadrant(plt, axes_spec, quadrant_cells, title)
            nodes = {cell_id: ("q", cell_label) for cell_id, cell_label, _ in quadrant_cells}
            edges = []
            sections, phases, placement = {}, {}, {}
            quadrant_payload = {
                "axes": {name: axes_spec[name]["label"] for name in ("x", "y")},
                "cells": [{"id": cell_id, "label": cell_label, "items": cell_items}
                          for cell_id, cell_label, cell_items in quadrant_cells]}
        elif mode == "swimlane":
            fig, ax, texts, edge_texts = draw_swimlane(plt, sections, nodes, edges, phases, placement)
        else:
            fig, ax, texts, edge_texts = draw(plt, mode, sections, nodes, edges, boundaries)
        apply_font_scale(fig, args.font_scale)
        fit_to_print_width(fig, args.print_width_mm)
        font_floor = 0
        try:
            details = fonts(fig, plt, args.allow_latin_fallback, args.cjk_style)
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()

            def overflow():
                if mode == "quadrant":
                    # 四象限没有节点框，只需保证文字仍在画布内且不与标题重叠
                    for item in texts:
                        extent = item.get_window_extent(renderer)
                        if not all(fig.bbox.contains(*point) for point in extent.get_points()):
                            return True
                    return False
                origin = ax.transData.transform((0, 0))
                corner = ax.transData.transform((U(1.70), U(0.65)))
                for item in texts:
                    extent = item.get_window_extent(renderer)
                    if extent.width > corner[0] - origin[0] or extent.height > origin[1] - corner[1]:
                        return True
                placed = [anchor.get_window_extent(renderer) for anchor in texts]
                for item in edge_texts:
                    extent = item.get_window_extent(renderer).expanded(1.08, 1.2)
                    if not all(fig.bbox.contains(*point) for point in extent.get_points()) or any(
                        extent.overlaps(other) for other in placed
                    ):
                        return True
                    placed.append(extent)
                return False

            # 版宽确定后，文字与框的比例即被锁定：逐级收缩直到不溢出，
            # 最终字号即印刷有效字号，如实写入摘要。
            shrink = 1.0
            while overflow() and shrink > 0.62:
                shrink = round(shrink * 0.94, 3)
                apply_font_scale(fig, shrink)
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
            fitted = round(args.font_scale * shrink, 2)
            font_floor = enforce_min_font(fig, args.min_font_pt)
            if font_floor:
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
            if overflow():
                raise UserError("E_LAYOUT",
                                f"在 {args.print_width_mm:g}mm 版宽下仍溢出：请缩短节点或关系标签、"
                                "减少节点数量，或拆分为两图。")
            prefix = f"图{args.figure_number}" if args.figure_number else "图〔待编号〕"
            if mode == "layered":
                description = description or "本图按所列层次展示审查节点及其适用顺序。"
            elif mode == "quadrant":
                description = description or (
                    f"本图以{quadrant_payload['axes']['x']}与{quadrant_payload['axes']['y']}"
                    "两项标准交叉分类，各格条目按正文论证归入。")
            else:
                description = description or "本图分组列出材料确认的要点。"
            with output_directory(args.out_dir, checked) as destination:
                summary_fw = apply_text_overrides(fig, args.text_overrides)
                tag_text_ids(fig)  # 打稳定 id，供工作台"单击只改这一处"精准定位
                export(fig, destination, "framework", png=not args.svg_only, dpi=args.dpi,
                       watermark="草稿 · 未定稿" if is_draft(title, source) else None)
                text_audit(fig, destination, "framework", args.svg_text_mode)
                self_check_info = (self_check_preview(fig, destination, args.self_check_mm,
                                                      max(args.dpi, 300))
                                   if args.self_check_mm else None)
                (destination / "caption.md").write_text(
                    f"{prefix}　{title}\n\n资料来源　{source}\n\n{description}\n", encoding="utf-8")
                size_report = print_size_report(fig, args.print_width_mm)
                if not size_report["meets_9pt_at_target"]:
                    size_report["note"] = (
                        f"当前 {args.print_width_mm:g}mm 版宽下有效字号仅 "
                        f"{size_report['min_font_pt_at_target']}pt，低于 9pt 阅读下限。"
                        "建议缩短节点与关系标签、减少节点数或拆为两图后重渲染。")
                manifest = {
                    "chart_type": "framework_" + mode, "title": title, "source": source,
                    "figure_number": args.figure_number,
                "fonts": details,
                    "cjk_style": args.cjk_style, "font_scale": args.font_scale,
                    "font_scale_applied": fitted, "font_floor_bumped": font_floor,
                "print_size": size_report,
                    "svg_text_mode": args.svg_text_mode,
                    "nodes": len(nodes), "edges": len(edges), "description": description,
                "boundaries": sorted(boundaries),
                    "relations": [{"from": start, "to": end,
                                   **({"label": relation} if relation else {})}
                                  for start, end, relation in edges],
                     "text_status": "待补依据" if source == "【待补依据】" else "待人工复核",
                     "text_overrides_applied": summary_fw}
                if quadrant_payload:
                    manifest["quadrant"] = quadrant_payload
                    manifest["nodes"] = sum(len(cell["items"]) for cell in quadrant_payload["cells"])
                if phases:
                    manifest["phases"] = list(phases.values())
                    manifest["placements"] = {
                        node: {"role": sections[sec], "phase": phases[placement[node]]}
                        for node, (sec, _text) in nodes.items()}
                if self_check_info:
                    manifest["self_check"] = self_check_info
                (destination / "framework_summary.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                files = sorted(item.name for item in destination.iterdir())
        finally:
            plt.close(fig)
        relative = local_path(args.out_dir).relative_to(local_path("."))
        return [(relative / file).as_posix() for file in files]

    return run_logged("framework", "framework_json", action)


if __name__ == "__main__":
    raise SystemExit(main())
