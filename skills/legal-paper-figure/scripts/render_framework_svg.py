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
import framework_layout as FL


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
    """2×2 矩阵：单元尺寸按条目文字度量自适应，避免长条目越界或互相重叠。"""
    from matplotlib.patches import Rectangle

    max_items = max((len(items) for _, _, items in cells), default=2)
    # 单条目最长宽（折行前先量最宽的一条）
    def item_w(txt):
        return FL.text_w_pt("· " + txt, 9.5) / FL.PT_PER_IN
    widest = max([item_w(it) for _, _, its in cells for it in its] + [FL.text_w_pt(title or "x", 10.5) / FL.PT_PER_IN])
    cell_w = min(max(widest + 0.30, 2.2), 4.2)          # 单元宽，封顶后靠折行消化
    line_pt, header_pt, pad = 12.6, 16.0, 0.30
    wrap_pt = (cell_w - 0.34) * FL.PT_PER_IN
    # 每格真实折行总行数（长条目会折多行），据此撑高，避免压到相邻格/轴标签
    def cell_lines(items):
        return sum(max(1, len(FL.wrap_label("· " + it, wrap_pt, 9.5))) for it in items)
    max_lines = max((cell_lines(its) for _, _, its in cells), default=2)
    cell_h = (header_pt + max_lines * line_pt) / FL.PT_PER_IN + pad
    gap = 0.34
    W = 2 * cell_w + gap + 0.9
    H = 2 * cell_h + gap + 0.7
    ox = 0.72 + cell_w + gap / 2                        # 中线 x
    oy = 0.40 + cell_h + gap / 2                        # 中线 y（自上而下）
    fig, ax = plt.subplots(figsize=(W, H))
    fig.subplots_adjust(left=0.02, right=0.98, top=0.98, bottom=0.02)
    ax.set(xlim=(0, W), ylim=(H, 0))
    ax.axis("off")
    shades = ("#f4f3ef", "#ffffff", "#ffffff", "#f4f3ef")
    pos = {"q1": (0, 0), "q2": (1, 0), "q3": (0, 1), "q4": (1, 1)}
    texts = []
    base_x, base_y = 0.45, 0.30
    for index, (cell_id, cell_label, items) in enumerate(cells):
        cx, cy = pos.get(cell_id, (index % 2, index // 2))
        x0 = base_x + cx * (cell_w + gap)
        y0 = base_y + cy * (cell_h + gap)
        ax.add_patch(Rectangle((x0, y0), cell_w, cell_h, facecolor=shades[index % 4],
                               edgecolor="#d5d3cc", linewidth=0.7))
        texts.append(ax.text(x0 + cell_w / 2, y0 + 0.20,
                             "\n".join(FL.wrap_label(cell_label, cell_w * FL.PT_PER_IN - 16, 10.5)),
                             ha="center", va="top", fontsize=10.5, color=INK, fontweight="bold"))
        yy = y0 + header_pt / FL.PT_PER_IN + 0.20
        for item in items:
            lines = FL.wrap_label("· " + item, wrap_pt, 9.5)
            texts.append(ax.text(x0 + 0.14, yy, "\n".join(lines), ha="left", va="top",
                                 fontsize=9.5, color=INK, linespacing=1.12))
            yy += len(lines) * line_pt / FL.PT_PER_IN
    # 十字坐标轴
    ax.plot([ox, ox], [base_y, base_y + 2 * cell_h + gap], color=INK, linewidth=1.0, zorder=4)
    ax.plot([base_x, base_x + 2 * cell_w + gap], [oy, oy], color=INK, linewidth=1.0, zorder=4)
    # 轴端 high/low 移到矩阵外边距，避免压到条目
    ax.annotate(axes["y"]["high"], xy=(ox + 0.05, base_y - 0.02), fontsize=9, color="#595959", va="bottom")
    ax.annotate(axes["y"]["low"], xy=(ox + 0.05, base_y + 2 * cell_h + gap + 0.02), fontsize=9, color="#595959", va="top")
    ax.annotate(axes["x"]["low"], xy=(base_x - 0.02, oy - 0.05), fontsize=9, color="#595959", ha="left", va="bottom")
    ax.annotate(axes["x"]["high"], xy=(base_x + 2 * cell_w + gap + 0.02, oy - 0.05), fontsize=9, color="#595959", ha="right", va="bottom")
    texts.append(ax.text(ox, base_y - 0.04, axes["y"]["label"], ha="center", va="bottom", fontsize=9.5, color=INK))
    texts.append(ax.text(base_x + cell_w + gap / 2, base_y + 2 * cell_h + gap + 0.06, axes["x"]["label"],
                         ha="center", va="top", fontsize=9.5, color=INK))
    edge_texts = []
    return fig, ax, texts, edge_texts


def draw_graph(plt, mode, sections, nodes, edges, boundaries=()):
    """layered / governance 统一走 dot（缺 dot 时纯 Python 回退）的几何布局重绘。

    nodes: {id:(section,label)}；edges: [(src,dst,label)]；sections: 有序 {id:标题}。
    返回 (fig, ax, texts, edge_texts, meta)。
    """
    from matplotlib.patches import FancyArrowPatch, Rectangle
    from matplotlib.path import Path

    # 1) 尺寸（CJK 度量）
    sized = {}
    for nid, (sec, label) in nodes.items():
        w, h, lines = FL.node_size_in(label)
        sized[nid] = (w, h, lines)
    node_list = [(nid, sized[nid][2] and "".join(sized[nid][2]) or nodes[nid][1],
                  sized[nid][0], sized[nid][1]) for nid in nodes]
    edge_pairs = [(s, d) for s, d, _ in edges]
    # 2) 分层：同分区同一 rank；layered 按分区序，governance 也给分区序做带状对齐
    sec_order = {sid: i for i, sid in enumerate(sections)}
    ranks = {nid: sec_order.get(nodes[nid][0], 0) for nid in nodes}
    rankdir = "TB"
    engine = "dot"
    try:
        lay = FL.dot_layout(node_list, edge_pairs, ranks=ranks, rankdir=rankdir)
    except Exception:
        lay = FL.fallback_layered(node_list, edge_pairs, ranks=ranks)
        engine = "python"

    # 3) 画布与坐标（英寸，y 向下）
    m = 0.55  # 边距，给分区标签与外框留白
    W, H = lay["W"] + 2 * m, lay["H"] + 2 * m
    pos = {k: (v[0] + m, v[1] + m, v[2], v[3]) for k, v in lay["pos"].items()}
    routes = {(s, d): [(x + m, y + m) for x, y in pts] for (s, d), pts in lay["edges"].items()}

    fig, ax = plt.subplots(figsize=(W, H))
    fig.subplots_adjust(left=0.012, right=0.988, top=0.988, bottom=0.012)
    ax.set(xlim=(0, W), ylim=(H, 0))
    ax.axis("off")

    # 4) 分区背景带（治理图分组 / 分层带），含边界虚线域双编码
    if sections:
        for sid, stitle in sections.items():
            members = [pos[nid] for nid, (sec, _l) in nodes.items() if sec == sid and nid in pos]
            if not members:
                continue
            x0 = min(p[0] for p in members) - 0.16
            y0 = min(p[1] for p in members) - 0.30
            x1 = max(p[0] + p[2] for p in members) + 0.16
            y1 = max(p[1] + p[3] for p in members) + 0.14
            dashed = sid in boundaries
            ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, zorder=0,
                                   facecolor="#fbfbfa" if dashed else "#f4f3ef",
                                   edgecolor="#8c8c8c" if dashed else "#d8d6cd",
                                   linewidth=0.85 if dashed else 0.6,
                                   linestyle=(0, (4, 2.4)) if dashed else "solid"))
            ax.text(x0 + 0.08, y0 + 0.12, stitle, ha="left", va="top", fontsize=8.4,
                    color="#4a4a4a", zorder=1)

    # 5) 节点框 + 居中多行文字
    node_texts = []
    for nid, (sec, label) in nodes.items():
        if nid not in pos:
            continue
        x, y, w, h = pos[nid]
        ax.add_patch(Rectangle((x, y), w, h, facecolor="white", edgecolor=INK,
                               linewidth=0.9, zorder=3))
        node_texts.append(ax.text(x + w / 2, y + h / 2, "\n".join(sized[nid][2]), ha="center",
                                  va="center", fontsize=9.5, zorder=4, linespacing=1.12))

    # 收集节点文字 artist 供字号抬升与重叠反馈使用（分区标题不计入）
    texts = list(node_texts)

    # 6) 边：用 dot 折线路由，端口吸附到框边中点
    edge_texts = []
    for s, d, lab in edges:
        pts = routes.get((s, d))
        if not pts or s not in pos or d not in pos:
            continue
        pts = list(pts)
        pts[0] = _anchor(pts[0], pts[1], pos[s])
        pts[-1] = _anchor(pts[-1], pts[-2], pos[d])
        shape = Path(pts, [Path.MOVETO] + [Path.LINETO] * (len(pts) - 1))
        ax.add_patch(FancyArrowPatch(path=shape, arrowstyle="-|>", mutation_scale=8,
                                     linewidth=0.82, color=INK, zorder=2))
        if lab:
            if len(pts) >= 3:
                lx, ly = (pts[1][0] + pts[2][0]) / 2, (pts[1][1] + pts[2][1]) / 2
            else:
                lx, ly = (pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2
            edge_texts.append(ax.text(lx, ly, lab, ha="center", va="center", fontsize=8, zorder=5,
                                      bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.0}))
    meta = {"engine": engine, "canvas_in": [round(W, 2), round(H, 2)],
            "boxes": {nid: [round(v[0], 2), round(v[1], 2), round(v[2], 2), round(v[3], 2)]
                      for nid, v in pos.items()}}
    return fig, ax, texts, edge_texts, meta


def _graph_layout_feedback(fig, ax, texts, edge_texts, renderer):
    """渲染后几何自检：节点框重叠、文字出框、文字互叠。dot 布局通常全 0；
    非 0 则如实反馈，供交付核对提示，而非静默出乱图。"""
    from matplotlib.patches import Rectangle
    white = lambda c: tuple(round(v, 3) for v in c[:3]) == (1.0, 1.0, 1.0)
    boxes = [p.get_window_extent(renderer) for p in ax.patches
             if isinstance(p, Rectangle) and white(p.get_facecolor())]
    b2 = [p for p in ax.patches if isinstance(p, Rectangle) and white(p.get_facecolor())]
    be = [p.get_window_extent(renderer) for p in b2]
    box_overlaps = sum(1 for i in range(len(be)) for j in range(i + 1, len(be)) if be[i].overlaps(be[j]))
    te = [t.get_window_extent(renderer) for t in texts]
    overflow = 0
    for t in te:
        cx, cy = (t.x0 + t.x1) / 2, (t.y0 + t.y1) / 2
        host = next((b for b in be if b.x0 <= cx <= b.x1 and b.y0 <= cy <= b.y1), None)
        if host is None or not (host.x0 <= t.x0 and t.x1 <= host.x1 and host.y0 <= t.y0 and t.y1 <= host.y1):
            overflow += 1
    text_overlaps = sum(1 for i in range(len(te)) for j in range(i + 1, len(te)) if te[i].overlaps(te[j]))
    advice = []
    if box_overlaps:
        advice.append(f"检测到 {box_overlaps} 处节点框重叠：建议缩短标签、减少同区节点或拆分分区。")
    if overflow:
        advice.append(f"{overflow} 个节点文字可能略超出边框：建议精简措辞或换行。")
    if text_overlaps:
        advice.append(f"{text_overlaps} 处文字相互重叠：通常是标签过长，建议拆分或精简。")
    return {"box_overlaps": box_overlaps, "text_overflow": overflow,
            "text_overlaps": text_overlaps, "clean": not (box_overlaps or overflow or text_overlaps),
            "advice": advice}


def _quadrant_feedback(fig, ax, texts, edge_texts, renderer):
    """四象限：检测文字两两重叠（无节点框概念）。"""
    te = [t.get_window_extent(renderer) for t in texts]
    text_overlaps = sum(1 for i in range(len(te)) for j in range(i + 1, len(te)) if te[i].overlaps(te[j]))
    advice = []
    if text_overlaps:
        advice.append(f"{text_overlaps} 处文字重叠：建议精简条目或拆分象限。")
    return {"box_overlaps": 0, "text_overflow": 0, "text_overlaps": text_overlaps,
            "clean": not text_overlaps, "advice": advice}


def _anchor(pt, toward, box):
    """把边的端点从 dot 中心坐标吸附到节点框沿（朝 toward 方向的边）。"""
    x, y, w, h = box
    cx, cy = x + w / 2, y + h / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return (cx, y + h)
    if abs(dx) / (w / 2 + 1e-9) >= abs(dy) / (h / 2 + 1e-9):  # 左右边
        sx = (w / 2) * (1 if dx > 0 else -1)
        return (cx + sx, cy + dy * (abs(sx) / (abs(dx) + 1e-9)))
    sy = (h / 2) * (1 if dy > 0 else -1)
    return (cx + dx * (abs(sy) / (abs(dy) + 1e-9)), cy + sy)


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
    """角色(行) × 阶段(列) 泳道，按文字度量自适应列宽/行高，避免标签溢出与画布溢出。"""
    from matplotlib.patches import FancyArrowPatch, Rectangle
    from matplotlib.path import Path

    sized = {nid: FL.node_size_in(label) for nid, (role, label) in nodes.items()}
    role_order = list(sections)
    phase_order = list(phases)
    label_col_w = 1.30                     # 角色标签列
    gutter, vpad = 0.28, 0.22
    # 列宽 = max(该列节点宽, 阶段标题宽)
    col_w = {}
    for ph in phase_order:
        member_w = [sized[n][0] for n, (r, l) in nodes.items() if placement.get(n) == ph] or [0.9]
        col_w[ph] = max(max(member_w), FL.text_w_pt(phases[ph], 9) / FL.PT_PER_IN + 0.2)
    # 行高 = max(该行节点高, 0.6)
    row_h = {}
    for role in role_order:
        member_h = [sized[n][1] for n, (r, l) in nodes.items() if r == role] or [0.5]
        row_h[role] = max(max(member_h), 0.56)
    header_h = 0.5
    grid_x0 = label_col_w + 0.12
    col_x, acc = {}, grid_x0
    for ph in phase_order:
        col_x[ph] = acc + col_w[ph] / 2
        acc += col_w[ph] + gutter
    W = acc + 0.12
    row_y, accy = {}, header_h + 0.28
    for role in role_order:
        row_y[role] = accy + row_h[role] / 2
        accy += row_h[role] + vpad
    H = accy + 0.12

    fig, ax = plt.subplots(figsize=(W, H))
    fig.subplots_adjust(left=0.012, right=0.988, top=0.988, bottom=0.012)
    ax.set(xlim=(0, W), ylim=(H, 0))
    ax.axis("off")
    # 表头带
    ax.add_patch(Rectangle((0.06, 0.12), W - 0.18, header_h - 0.06, facecolor="#deddd6", edgecolor="none"))
    ax.text(0.16, 0.12 + (header_h - 0.06) / 2, "实施主体", ha="left", va="center", fontsize=8.6)
    for ph in phase_order:
        ax.text(col_x[ph], 0.12 + (header_h - 0.06) / 2, "\n".join(FL.wrap_label(phases[ph], col_w[ph] * FL.PT_PER_IN - 12, 9)),
                ha="center", va="center", fontsize=8.6)
    # 行带 + 分隔
    for role in role_order:
        y0 = row_y[role] - row_h[role] / 2 - vpad / 2
        ax.add_patch(Rectangle((0.06, y0), W - 0.18, row_h[role] + vpad, facecolor="#f5f4f0", edgecolor="none", zorder=0))
        ax.text(0.16, row_y[role], "\n".join(FL.wrap_label(sections[role], label_col_w * FL.PT_PER_IN - 12, 9)),
                ha="left", va="center", fontsize=8.4, color="#4a4a4a", zorder=1)
    for ph in phase_order[1:]:
        xline = col_x[ph] - col_w[ph] / 2 - gutter / 2
        ax.plot((xline, xline), (header_h + 0.06, H - 0.12), linestyle=":", color="#c5c3bc", linewidth=0.6, zorder=1)

    positions, texts, edge_texts = {}, [], []
    for nid, (role, label) in nodes.items():
        cx, cy = col_x[placement[nid]], row_y[role]
        w, h, lines = sized[nid]
        ax.add_patch(Rectangle((cx - w / 2, cy - h / 2), w, h, facecolor="white", edgecolor=INK,
                               linewidth=0.85, zorder=3))
        texts.append(ax.text(cx, cy, "\n".join(lines), ha="center", va="center", fontsize=9.5, zorder=4,
                             linespacing=1.12))
        positions[nid] = (cx, cy, w, h)

    for start, end, lab in edges:
        sx, sy, sw, sh = positions[start]
        tx, ty, tw, th = positions[end]
        back = tx < sx
        sp = (sx + (sw / 2 if not back else -sw / 2), sy)
        tp = (tx + (-tw / 2 if not back else tw / 2), ty)
        if abs(sy - ty) < 1e-6:
            points = [sp, tp]
        else:
            midx = (sp[0] + tp[0]) / 2
            points = [sp, (midx, sy), (midx, ty), tp]
        shape = Path(points, [Path.MOVETO] + [Path.LINETO] * (len(points) - 1))
        ax.add_patch(FancyArrowPatch(path=shape, arrowstyle="-|>", mutation_scale=8, color=INK,
                                     linewidth=0.85, linestyle="--" if back else "-", zorder=2))
        if lab:
            lx, ly = (points[0][0] + points[-1][0]) / 2, (sy + ty) / 2 if len(points) == 2 else points[1][1]
            edge_texts.append(ax.text(lx, ly, lab, ha="center", va="center", fontsize=8, zorder=5,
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
        graph_meta = None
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
            graph_meta = None
        else:
            fig, ax, texts, edge_texts, graph_meta = draw_graph(plt, mode, sections, nodes, edges, boundaries)
        apply_font_scale(fig, args.font_scale)
        fit_to_print_width(fig, args.print_width_mm)
        font_floor = 0
        try:
            details = fonts(fig, plt, args.allow_latin_fallback, args.cjk_style)
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()

            # 自适应：四种布局均已按文字度量撑框，fit 到版宽是等比缩放。
            # 不再因"框内不够"直接拒绝出图；仅当文字越出整幅画布时温和回收字号。
            font_floor = enforce_min_font(fig, args.min_font_pt)
            if font_floor:
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()

            if mode in ("layered", "governance", "swimlane"):
                layout_feedback = _graph_layout_feedback(fig, ax, texts, edge_texts, renderer)
            else:
                layout_feedback = _quadrant_feedback(fig, ax, texts, edge_texts, renderer)

            def beyond_canvas():
                for t in list(texts) + list(edge_texts):
                    ext = t.get_window_extent(renderer)
                    if not all(fig.bbox.contains(*pt) for pt in ext.get_points()):
                        return True
                return False

            shrink, fitted = 1.0, args.font_scale
            while beyond_canvas() and shrink > 0.74:
                shrink = round(shrink * 0.95, 3)
                apply_font_scale(fig, shrink)
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
            fitted = round(args.font_scale * shrink, 2)
            if shrink < 1.0:
                # 回收后重算反馈，确保如实
                if mode in ("layered", "governance", "swimlane"):
                    layout_feedback = _graph_layout_feedback(fig, ax, texts, edge_texts, renderer)
                else:
                    layout_feedback = _quadrant_feedback(fig, ax, texts, edge_texts, renderer)
            if layout_feedback.get("advice"):
                layout_feedback["advice"].append(
                    "如反馈非空，可缩短标签、减少同区节点或拆分分区后复渲染。")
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
                if graph_meta:
                    manifest["layout_engine"] = graph_meta.get("engine")
                elif mode in ("swimlane", "quadrant"):
                    manifest["layout_engine"] = "measured"
                if layout_feedback is not None:
                    manifest["layout_feedback"] = layout_feedback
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
