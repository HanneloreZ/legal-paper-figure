"""Render an explicitly declared review path or governance framework."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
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
            {"id": "n1", "label": "核心机制", "section": "core", "type": "mechanism"},
            {"id": "n2", "label": "运行轨道一", "section": "support", "type": "actor"},
            {"id": "n3", "label": "运行轨道二", "section": "support", "type": "actor"},
            {"id": "n4", "label": "外部约束", "section": "context", "type": "external"},
        ],
        "edges": [
            {"from": "n1", "to": "n2", "kind": "flow", "label": "输入"},
            {"from": "n1", "to": "n3", "kind": "flow", "label": "输出"},
            {"from": "n4", "to": "n1", "kind": "supervise", "label": "约束"},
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
    "authorization-chain": {
        "layout": "governance",
        "title": "授权—审查—反馈链〔示例骨架，请替换〕",
        "source": "【待补依据】",
        "groups": [
            {"id": "src", "label": "授权依据"},
            {"id": "rev", "label": "审查环节"},
            {"id": "out", "label": "处理结果"},
            {"id": "ext", "label": "外部监督", "boundary": True},
        ],
        "nodes": [
            {"id": "norm", "label": "上位授权规范", "section": "src", "type": "norm",
             "items": ["权限范围", "适用条件"], "expand": True},
            {"id": "apply", "label": "提交申请", "section": "rev", "type": "process"},
            {"id": "judge", "label": "是否符合条件", "section": "rev", "type": "decision"},
            {"id": "approve", "label": "作出处理决定", "section": "out", "type": "output"},
            {"id": "return", "label": "退回补正", "section": "out", "type": "process"},
            {"id": "sup", "label": "备案与监督", "section": "ext", "type": "external"},
        ],
        "edges": [
            {"from": "norm", "to": "judge", "kind": "authorize", "label": "依据"},
            {"from": "apply", "to": "judge", "kind": "flow"},
            {"from": "judge", "to": "approve", "kind": "flow", "label": "是"},
            {"from": "judge", "to": "return", "kind": "flow", "label": "否"},
            {"from": "approve", "to": "sup", "kind": "file", "label": "备案"},
            {"from": "sup", "to": "apply", "kind": "feedback", "label": "补正重报"},
        ],
    },
}
from validate_and_mask import UserError, local_path, read_data, run_logged
import framework_layout as FL
import framework_style as FS
import shutil
import framework_gv as FRAMEWORK_GV
import framework_d2 as FRAMEWORK_D2
import framework_grid_svg as FRAMEWORK_GRID
from matplotlib import patheffects as _PE


def _gv_font_for(cjk_style):
    """graphviz 用系统字体名；按风格给 CJK 字体候选，取第一个 dot 能识别的常见名。"""
    return {"songti": "Songti SC", "fangsong": "STFangsong", "kaiti": "Kaiti SC"}.get(
        cjk_style, "Noto Sans CJK SC")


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
    if not isinstance(raw, dict) or raw.get("layout") not in ("layered", "governance", "swimlane", "quadrant", "timeline", "matrix"):
        raise UserError("E_STRUCTURE", "layout 须指定 layered、governance、swimlane、quadrant、timeline 或 matrix。")
    if raw["layout"] == "quadrant":
        axes, cells, title = parse_quadrant(raw)
        source = label(raw["source"], 120) if raw.get("source") else "【待补依据】"
        description = label(raw["description"], 160) if "description" in raw else ""
        return "quadrant", {}, {}, [], title, source, description, axes, cells, set()
    if raw["layout"] == "matrix":
        cols = [str(c)[:12] for c in raw.get("columns", ["原告主张", "被告抗辩", "法院认定", "法条依据", "结果"])]
        rows = []
        for r in raw.get("rows", [])[:12]:
            cells = {c: str(r.get("cells", {}).get(c, ""))[:44] for c in cols}
            if r.get("outcome"):
                # 直接覆盖(不能用 setdefault: cols 循环已把"结果"占位为空串)
                last_col = cols[-1] if cols else "结果"
                cells[last_col] = str(r["outcome"])[:12]
            rows.append({"issue": str(r.get("issue", ""))[:20], "cells": cells,
                         "source_span": r.get("source_span", [0, 0])})
        title = label(raw.get("title") or "争议焦点矩阵", 64)
        source = label(raw["source"], 120) if raw.get("source") else "【待补依据】"
        description = label(raw["description"], 160) if "description" in raw else ""
        return "matrix", {"_rows": rows, "_cols": cols}, {}, [], title, source, description, {}, {}, set()
    mode = raw["layout"]
    key = "layers" if mode in ("layered", "timeline") else "groups"
    extra = {"phases"} if mode == "swimlane" else set()
    if raw.keys() - {"layout", "title", key, "nodes", "edges", "source", "description"} - extra:
        raise UserError("E_STRUCTURE", "结构包含未定义的顶层字段。")
    sections = {}
    boundaries = set()
    for section in items(raw, key, 10 if mode == "timeline" else 5, {"id", "label"}, optional_extra={"boundary"}):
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
    valid_types = set(FS.NODE_TYPES)
    for node in items(raw, "nodes", 15, fields, optional_extra={"type", "items", "expand"}):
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
        ntype = node.get("type", "actor" if mode == "governance" else "process")
        if ntype not in valid_types:
            raise UserError("E_STRUCTURE", f"节点 type 无效：{ntype}（可用 {('、'.join(sorted(valid_types)))}）")
        sub = node.get("items") or []
        if not isinstance(sub, list) or len(sub) > 5:
            raise UserError("E_STRUCTURE", "节点 items 须为至多 5 条的列表。")
        items_clean = [label(str(s), 40) for s in sub]
        nodes[token] = (section, label(node["label"], 48), ntype,
                        {"lines": items_clean, "expand": bool(node.get("expand"))})
    sizes = Counter(sec for sec, _l, _t, _x in nodes.values())
    if not phases and any(not 1 <= sizes[k] <= 4 for k in sections):
        raise UserError("E_STRUCTURE", "各分区须有 1 至 4 个节点。")
    edges = []
    seen = set()
    indexes = {section: index for index, section in enumerate(sections)}
    valid_kinds = set(FS.EDGE_KINDS)
    for edge in items(raw, "edges", 20, {"from", "to"}, required=mode in {"layered", "swimlane", "timeline"},
                      optional_extra={"label", "kind"}):
        start, end = identifier(edge["from"]), identifier(edge["to"])
        if start not in nodes or end not in nodes or start == end or (start, end) in seen:
            raise UserError("E_STRUCTURE", "连线须连接两个不同的现有节点，且同方向连线须唯一。")
        if mode == "layered" and indexes[nodes[start][0]] > indexes[nodes[end][0]]:
            kind_check = edge.get("kind", "flow")
            if kind_check not in ("feedback", "link", "file"):
                raise UserError("E_STRUCTURE", "分层图不得逆序（非回流关系），请确认是否应采用治理框架图。")
        edge_label = label(edge["label"], 12) if "label" in edge else ""
        kind = edge.get("kind", "flow")
        if kind not in valid_kinds:
            raise UserError("E_STRUCTURE", f"连线 kind 无效：{kind}")
        edges.append((start, end, edge_label, kind))
        seen.add((start, end))
    # —— Legal Graph Linter（契约 §4）：decision 判断节点须 True/False 双出口完备 ——
    if mode in ("layered", "governance"):
        _out_deg = Counter(e[0] for e in edges)
        for _nid, (_sec, _lab, _typ, _meta) in nodes.items():
            if _typ == "decision" and _out_deg.get(_nid, 0) < 2:
                raise UserError("E_STRUCTURE",
                    f"判断节点「{_lab}」出边不足 2 条：阶梯式审查须同时有「通过→下一阶」与「淘汰→违法/不予通过」两条出路，缺 True/False 双出口会使审查逻辑树残缺。请补全再渲染。")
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
    line_pt, header_pt, pad = 15.5, 18.0, 0.34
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
            yy += len(lines) * line_pt / FL.PT_PER_IN + 0.03
    # 十字坐标轴
    ax.plot([ox, ox], [base_y, base_y + 2 * cell_h + gap], color=INK, linewidth=1.0, zorder=4)
    ax.plot([base_x, base_x + 2 * cell_w + gap], [oy, oy], color=INK, linewidth=1.0, zorder=4)
    # 轴端 high/low 移到矩阵外边距，避免压到条目
    texts.append(ax.text(ox, base_y - 0.04, axes["y"]["label"], ha="center", va="bottom", fontsize=9.5, color=INK))
    texts.append(ax.text(base_x + cell_w + gap / 2, base_y + 2 * cell_h + gap + 0.06, axes["x"]["label"],
                         ha="center", va="top", fontsize=9.5, color=INK))
    edge_texts = []
    return fig, ax, texts, edge_texts


def _place_edge_label(ax, pts, label, boxes, renderer, W, H, font_pt=8.6):
    """把边标签放在线段上、且不与任何节点框/已放标签重叠的候选位。boxes 为数据坐标(x,y,w,h)列表。
    返回 (x, y, ha)。候选：沿线多分位 × 上下左右偏移，取首个不碰撞点；都不行则用中点。"""
    import itertools
    # 折线累计长度取参数 t 的点
    segs = [(pts[i], pts[i+1]) for i in range(len(pts)-1)]
    total = sum(((b[0]-a[0])**2+(b[1]-a[1])**2)**0.5 for a, b in segs) or 1.0
    def point_at(frac):
        target = total*frac; acc = 0.0
        for a, b in segs:
            L=((b[0]-a[0])**2+(b[1]-a[1])**2)**0.5
            if acc+L >= target:
                u=(target-acc)/(L or 1e-9); return (a[0]+(b[0]-a[0])*u, a[1]+(b[1]-a[1])*u)
            acc+=L
        return pts[-1]
    w_pt = max(0.3, (len(label)*font_pt*1.36)/FS.FL.PT_PER_IN)
    h_pt = (font_pt*1.4)/FS.FL.PT_PER_IN
    placed = []
    for frac in (0.5, 0.62, 0.38, 0.72, 0.28):
        bx, by = point_at(frac)
        for dx, dy, ha in ((0,0.17,"center"),(0,-0.17,"center"),(0.16+w_pt/2,0,"left"),
                           (-0.16-w_pt/2,0,"right"),(0,0,"center")):
            x, y = bx+dx, by+dy
            rect = (x-w_pt/2 if ha=="center" else x, y-h_pt/2, w_pt, h_pt)
            def hit(o):
                ox,oy,ow,oh=o; rx,ry,rw,rh=rect
                ix=max(0,min(ox+ow,rx+rw)-max(ox,rx)); iy=max(0,min(oy+oh,ry+rh)-max(oy,ry)); return ix>0.03 and iy>0.03
            if any(hit(b) for b in boxes) or any(hit(p) for p in placed):
                continue
            placed.append(rect)
            return x, y, ha
    return point_at(0.5)[0], point_at(0.5)[1]+0.17, "center"


def draw_graph(plt, mode, sections, nodes, edges, boundaries=()):
    """layered / governance：dot 算几何（缺 dot 回退），自定义渲染语义形状 + 类型化连线 + 图例。

    nodes: {id:(section,label,type,meta)}；edges: [(src,dst,label,kind)]。
    meta: {"lines":[子条目], "expand":bool}，子条目仅 expand=True 时呈现（按需展开）。
    返回 (fig, ax, node_text_artists, edge_text_artists, meta)。
    """
    from matplotlib.patches import FancyArrowPatch, Rectangle
    from matplotlib.path import Path

    # 1) 尺寸：主标签 + 可选子条目（按需展开）
    sized = {}
    for nid, (sec, label, ntype, nmeta) in nodes.items():
        sub = nmeta["lines"] if nmeta.get("expand") else None
        w, h, lines = FS.node_size(label, sub, ntype=ntype)
        sized[nid] = (w, h, lines, label, sub or [])
    node_list = [(nid, "".join(sized[nid][2]), sized[nid][0], sized[nid][1]) for nid in nodes]
    edge_pairs = [(s, d) for s, d, _l, _k in edges]

    # 2) 几何布局：同分区同 rank
    sec_order = {sid: i for i, sid in enumerate(sections)}
    ranks = {nid: sec_order.get(nodes[nid][0], 0) for nid in nodes}
    engine = "dot"
    try:
        lay = FL.dot_layout(node_list, edge_pairs, ranks=ranks, rankdir="TB")
    except Exception:
        lay = FL.fallback_layered(node_list, edge_pairs, ranks=ranks)
        engine = "python"

    # 3) 图例：收集本图实际用到的形状与线型
    types_used = [t for t in FS.NODE_TYPES if any(n[2] == t for n in nodes.values())]
    kinds_used = [k for k in FS.EDGE_KINDS if any(e[3] == k for e in edges)]
    legend_w = 1.62 if (len(types_used) + len(kinds_used) >= 3) else 0.0

    m = 0.42
    has_back = any(sec_order.get(nodes[a][0], 0) > sec_order.get(nodes[b][0], 0) for a, b, _l, _k in edges if a in nodes and b in nodes)
    rail_extra = 0.95 if has_back else 0.0
    W = lay["W"] + 2 * m + (legend_w + 0.3 if legend_w else 0) + rail_extra
    H = max(lay["H"] + 2 * m, 2.4)
    pos = {k: (v[0] + m, v[1] + m, v[2], v[3]) for k, v in lay["pos"].items()}
    routes = {(s, d): [(x + m, y + m) for x, y in pts] for (s, d), pts in lay["edges"].items()}

    fig, ax = plt.subplots(figsize=(W, H))
    fig.subplots_adjust(left=0.012, right=0.988, top=0.988, bottom=0.012)
    ax.set(xlim=(0, W), ylim=(H, 0))
    ax.axis("off")

    # 4) 分区背景带（治理分组 / 分层带），边界域虚线双编码
    if sections:
        for sid, stitle in sections.items():
            members = [pos[nid] for nid, d in nodes.items() if d[0] == sid and nid in pos]
            if not members:
                continue
            x0 = min(p[0] for p in members) - 0.18
            y0 = min(p[1] for p in members) - 0.34
            x1 = max(p[0] + p[2] for p in members) + 0.18
            y1 = max(p[1] + p[3] for p in members) + 0.16
            dashed = sid in boundaries
            ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, zorder=0,
                                   facecolor="#fbfbfa" if dashed else "#f4f3ef",
                                   edgecolor="#8c8c8c" if dashed else "#d8d6cd",
                                   linewidth=0.9 if dashed else 0.6,
                                   linestyle=(0, (4, 2.4)) if dashed else "solid"))
            _st = ax.text(x0 + 0.09, y0 + 0.13, stitle, ha="left", va="top", fontsize=8.4,
                          color="#4a4a4a", fontweight="bold", zorder=7)
            _st.set_path_effects([_PE.withStroke(linewidth=2.6, foreground="#f4f3ef" if not dashed else "#fbfbfa")])

    # 5) 语义形状节点 + 文字（主标签加粗，子条目小字）
    node_texts = []
    box_list = []
    for nid, (sec, label, ntype, nmeta) in nodes.items():
        if nid not in pos:
            continue
        x, y, w, h = pos[nid]
        box_list.append((x, y, w, h))
        FS.draw_node(ax, ntype, x, y, w, h, boundary=(sec in boundaries))
        _w, _h, lines, main, sub = sized[nid]
        # 单一文字 artist，与 box 一一对应（子条目已并入 lines 并折行）
        node_texts.append(ax.text(x + w / 2, y + h / 2, "\n".join(lines), ha="center",
                                  va="center", fontsize=9.4 if ntype == "decision" else 10.2,
                                  zorder=4, linespacing=1.14))

    # 6) 类型化连线：主路径用 graphviz 原生路由（同源天然共点分叉、已最小化交叉）；
    #    无 dot 时回退到自研主干扇出路由。routes 来自 dot 的 pos 折线（英寸，已对齐节点）。
    edge_texts = []
    edges_drawn = 0
    edge_polys = {}
    sec_rank = {nid: sec_order.get(nodes[nid][0], 0) for nid in nodes}
    from collections import defaultdict
    out_by = defaultdict(list)
    for s, d, _l, _k in edges:
        if s in pos and d in pos:
            out_by[s].append(d)
    bus_y = {}
    rank_srcs = defaultdict(list)
    for s in out_by:
        rank_srcs[sec_rank[s]].append(s)
    for _rk, srcs in rank_srcs.items():
        for k, s in enumerate(sorted(srcs, key=lambda n: pos[n][0])):
            bus_y[s] = pos[s][1] + pos[s][3] + 0.16 + k * 0.09

    for s, d, lab, kind in edges:
        if s not in pos or d not in pos:
            continue
        sx, sy, sw, sh = pos[s]
        dx, dy, dw, dh = pos[d]
        rs, rd = sec_rank[s], sec_rank[d]
        cn, ls, lw, arrow = FS.EDGE_KINDS.get(kind, FS.EDGE_KINDS[FS.DEFAULT_EDGE_KIND])
        dot_pts = routes.get((s, d)) or routes.get((d, s))
        if engine == "dot" and dot_pts and len(dot_pts) >= 2:
            # graphviz 原生折线；首末吸附到框沿，方向以 dot 为准（必要时反转）
            pts = list(dot_pts)
            if (pts[0][0] - (sx + sw / 2)) ** 2 + (pts[0][1] - (sy + sh / 2)) ** 2 > \
               (pts[-1][0] - (sx + sw / 2)) ** 2 + (pts[-1][1] - (sy + sh / 2)) ** 2:
                pts = pts[::-1]
            pts[0] = _anchor(pts[0], pts[1], pos[s]) if len(pts) > 1 else pts[0]
            pts[-1] = _anchor(pts[-1], pts[-2], pos[d]) if len(pts) > 1 else pts[-1]
        elif rd > rs:                       # 兜底正向：同源共干，末端分叉
            ex, ey = sx + sw / 2, sy + sh
            txp, typ = dx + dw / 2, dy
            by = max(min(bus_y.get(s, ey + 0.16), typ - 0.06), ey + 0.06)
            pts = [(ex, ey), (ex, by), (txp, by), (txp, typ)]
        elif rd < rs:                       # 兜底回流
            sp = (sx + sw, sy + sh / 2)
            tp = (dx + dw, dy + dh / 2)
            rail = max(sx + sw, dx + dw) + 0.34
            pts = [sp, (rail, sp[1]), (rail, tp[1]), tp]
            arrow = "-|>"
        else:                               # 兜底同层横向带弧
            sp = (sx + sw, sy + sh / 2)
            tp = (dx, dy + dh / 2)
            if tp[0] < sp[0]:
                sp, tp = (sx, sy + sh / 2), (dx + dw, dy + dh / 2)
            my = min(sp[1], tp[1]) - 0.22
            pts = [sp, (sp[0], my), (tp[0], my), tp]
        # 去掉重复点，避免退化短线
        clean = [pts[0]]
        for p in pts[1:]:
            if abs(p[0] - clean[-1][0]) > 1e-4 or abs(p[1] - clean[-1][1]) > 1e-4:
                clean.append(p)
        pts = clean
        # 退化短线过滤：总长过短的边不画（防"非流程箭头"），但计入 edges_drawn 需与边数一致故仍画最简直线
        _plen = sum(((pts[i+1][0]-pts[i][0])**2+(pts[i+1][1]-pts[i][1])**2)**0.5 for i in range(len(pts)-1))
        if _plen < 0.05:
            pts = [(pos[s][0]+pos[s][2]/2, pos[s][1]+pos[s][3]),
                   (pos[d][0]+pos[d][2]/2, pos[d][1])]
        edge_polys[(s, d)] = pts
        shape = Path(pts, [Path.MOVETO] + [Path.LINETO] * (len(pts) - 1))
        ax.add_patch(FancyArrowPatch(path=shape, arrowstyle=arrow, mutation_scale=9,
                                     linewidth=lw, color=INK, linestyle=ls, zorder=5))
        edges_drawn += 1
        if lab:
            lx, ly, ha = _place_edge_label(ax, pts, lab, list(pos.values()), None, W, H)
            lx = max(0.25, min(W - 0.25, lx)); ly = max(0.22, min(H - 0.22, ly))
            _t = ax.text(lx, ly, lab, ha=ha, va="center", fontsize=8.6, zorder=6)
            _t.set_path_effects([_PE.withStroke(linewidth=2.6, foreground="white")])
            edge_texts.append(_t)

    # 7) 图例
    if legend_w:
        FS.draw_legend(ax, types_used, kinds_used, W - legend_w - m + 0.1, m)

    meta = {"engine": engine, "canvas_in": [round(W, 2), round(H, 2)],
            "legend": {"types": types_used, "kinds": kinds_used},
            "boxes": {nid: [round(v[0], 2), round(v[1], 2), round(v[2], 2), round(v[3], 2)]
                      for nid, v in pos.items()},
            "box_list": box_list, "edges_drawn": edges_drawn,
            "edge_crossings": _count_edge_crossings(edge_polys)}
    return fig, ax, node_texts, edge_texts, meta


def _count_edge_crossings(edge_polys):
    """统计不同边折线之间的相交对数（共享端点的相邻边不计），作为"该图是否适合单栏一张"的客观指标。"""
    def ccw(A, B, C): return (C[1]-A[1])*(B[0]-A[0]) - (B[1]-A[1])*(C[0]-A[0])
    def seg_hit(p1, p2, p3, p4):
        return ccw(p1, p3, p4)*ccw(p2, p3, p4) < 0 and ccw(p1, p2, p3)*ccw(p1, p2, p4) < 0
    keys = list(edge_polys.keys())
    crossed = set()
    for a in range(len(keys)):
        for b in range(a+1, len(keys)):
            pa, pb = edge_polys[keys[a]], edge_polys[keys[b]]
            hit = any(seg_hit(pa[i], pa[i+1], pb[j], pb[j+1])
                      for i in range(len(pa)-1) for j in range(len(pb)-1))
            if hit:
                crossed.add((keys[a], keys[b]))
    return len(crossed)


def _fit_framework_to_width(fig, target_mm):
    """把框架图缩放到目标印刷版宽：画布与所有文字按同一比例一起缩，
    从而"文字永远贴合其框"，避免只缩画布导致字比框大的重叠。返回缩放比 ratio。"""
    from matplotlib.text import Text
    import matplotlib.transforms as mtransforms
    w_in = fig.get_size_inches()[0]
    if not target_mm or target_mm <= 0 or w_in <= 0:
        return 1.0
    ratio = (target_mm / 25.4) / w_in
    if abs(ratio - 1.0) < 1e-3:
        return 1.0
    h_in = fig.get_size_inches()[1]
    fig.set_size_inches(w_in * ratio, h_in * ratio, forward=True)
    for t in fig.findobj(Text):
        t.set_fontsize(max(0.5, t.get_fontsize() * ratio))
    return ratio


def _graph_layout_feedback(fig, ax, texts, edge_texts, renderer, boxes=None):
    """渲染后几何自检：节点框重叠、文字出框、文字互叠。形状无关——用 draw_graph 回传的
    节点框（英寸）经 transData 转显示坐标，而非依赖 patch 类型。boxes 为 None 时退化为
    仅文字互叠检测。"""
    def disp_box(x, y, w, h):
        p0 = ax.transData.transform((x, y))
        p1 = ax.transData.transform((x + w, y + h))
        x0, y0 = min(p0[0], p1[0]), min(p0[1], p1[1])
        return type("B", (), {"x0": x0, "x1": max(p0[0], p1[0]),
                              "y0": y0, "y1": max(p0[1], p1[1]),
                              "overlaps": lambda s, o: not (s.x1 < o.x0 or o.x1 < s.x0 or s.y1 < o.y0 or o.y1 < s.y0)})()
    # 全部文字 = 节点文字 + 边标签（边标签压到框/其它文字也是重叠）
    all_texts = list(texts) + list(edge_texts)
    te = [t.get_window_extent(renderer) for t in all_texts]
    box_overlaps = 0
    overflow = 0
    if boxes:
        be = [disp_box(*b) for b in boxes]
        box_overlaps = sum(1 for i in range(len(be)) for j in range(i + 1, len(be)) if be[i].overlaps(be[j]))
        for t in te[:len(texts)]:                # 只有节点文字要求落在自己框内
            cx, cy = (t.x0 + t.x1) / 2, (t.y0 + t.y1) / 2
            host = next((b for b in be if b.x0 <= cx <= b.x1 and b.y0 <= cy <= b.y1), None)
            tol = 8.0  # px 容差（贴边级不算溢出）
            if host is None or not (host.x0 - tol <= t.x0 and t.x1 <= host.x1 + tol
                                    and host.y0 - tol <= t.y0 and t.y1 <= host.y1 + tol):
                overflow += 1
    else:
        overflow = 0
    def _real_ov(a, b):
        ix = max(0, min(a.x1, b.x1) - max(a.x0, b.x0)); iy = max(0, min(a.y1, b.y1) - max(a.y0, b.y0))
        return ix > 5 and iy > 5
    text_overlaps = sum(1 for i in range(len(te)) for j in range(i + 1, len(te)) if _real_ov(te[i], te[j]))
    advice = []
    if box_overlaps:
        advice.append(f"检测到 {box_overlaps} 处节点框重叠：建议缩短标签、减少同区节点或拆分分区。")
    if overflow:
        advice.append(f"{overflow} 个节点文字可能略超出边框：建议精简措辞或换行。")
    if text_overlaps:
        advice.append(f"{text_overlaps} 处文字（含边标签）相互重叠：通常图过密或标签过长，建议拆分/精简。")
    return {"box_overlaps": box_overlaps, "text_overflow": overflow,
            "text_overlaps": text_overlaps, "clean": not (box_overlaps or overflow or text_overlaps),
            "advice": advice}


def _quadrant_feedback(fig, ax, texts, edge_texts, renderer):
    """四象限：检测文字两两重叠（无节点框概念）。"""
    te = [t.get_window_extent(renderer) for t in texts]
    def _real_ov(a, b):
        ix = max(0, min(a.x1, b.x1) - max(a.x0, b.x0)); iy = max(0, min(a.y1, b.y1) - max(a.y0, b.y0))
        return ix > 5 and iy > 5
    text_overlaps = sum(1 for i in range(len(te)) for j in range(i + 1, len(te)) if _real_ov(te[i], te[j]))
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


def draw_swimlane(plt, sections, nodes, edges, phases, placement):
    """角色(行)×阶段(列) 泳道流程：语义形状 + 序号 + 类型化连线(含回流) + 图例。"""
    from matplotlib.patches import FancyArrowPatch, Rectangle
    from matplotlib.path import Path

    # 序号：按阶段→角色行列顺序
    order = [n for ph in phases for n in nodes if placement.get(n) == ph]
    num = {n: (chr(0x2460 + i) if i < 20 else str(i + 1)) for i, n in enumerate(order)}
    sized = {}
    for nid, (role, label, ntype, nmeta) in nodes.items():
        sub = nmeta["lines"] if nmeta.get("expand") else None
        w, h, lines = FS.node_size(f"{num.get(nid,'')} {label}", sub, ntype=ntype)
        sized[nid] = (w, h, lines)
    role_order, phase_order = list(sections), list(phases)
    label_col_w, gutter, vpad, header_h = 1.20, 0.34, 0.26, 0.52
    col_w = {}
    for ph in phase_order:
        mw = [sized[n][0] for n, (r, l, t, x) in nodes.items() if placement.get(n) == ph] or [1.1]
        col_w[ph] = max(max(mw), FS.FL.text_w_pt(phases[ph], 9) / FS.FL.PT_PER_IN + 0.2)
    row_h = {}
    for role in role_order:
        mh = [sized[n][1] for n, (r, l, t, x) in nodes.items() if r == role] or [0.6]
        row_h[role] = max(max(mh), 0.62)

    legend_types = sorted({n[2] for n in nodes.values()}, key=list(FS.NODE_TYPES).index)
    legend_kinds = sorted({e[3] for e in edges}, key=list(FS.EDGE_KINDS).index)
    legend_w = 2.1 if len(legend_types) + len(legend_kinds) >= 3 else 0.0

    grid_x0 = label_col_w + 0.14
    col_x, acc = {}, grid_x0
    for ph in phase_order:
        col_x[ph] = acc + col_w[ph] / 2
        acc += col_w[ph] + gutter
    W = acc + 0.14 + (legend_w + 0.3 if legend_w else 0)
    row_y, accy = {}, header_h + 0.30
    for role in role_order:
        row_y[role] = accy + row_h[role] / 2
        accy += row_h[role] + vpad
    H = max(accy + 0.14, 2.2)

    fig, ax = plt.subplots(figsize=(W, H))
    fig.subplots_adjust(left=0.012, right=0.988, top=0.988, bottom=0.012)
    ax.set(xlim=(0, W), ylim=(H, 0))
    ax.axis("off")
    grid_w = acc - 0.02
    ax.add_patch(Rectangle((0.06, 0.12), grid_w, header_h - 0.06, facecolor="#deddd6", edgecolor="none"))
    ax.text(0.16, 0.12 + (header_h - 0.06) / 2, "角色＼阶段", ha="left", va="center", fontsize=8.2)
    for ph in phase_order:
        ax.text(col_x[ph], 0.12 + (header_h - 0.06) / 2,
                "\n".join(FS.smart_wrap(phases[ph], col_w[ph] * FS.FL.PT_PER_IN - 12, 8.8)),
                ha="center", va="center", fontsize=8.8, fontweight="bold")
    for role in role_order:
        y0 = row_y[role] - row_h[role] / 2 - vpad / 2
        ax.add_patch(Rectangle((0.06, y0), grid_w, row_h[role] + vpad, facecolor="#f5f4f0", edgecolor="none", zorder=0))
        ax.text(0.16, row_y[role], "\n".join(FS.smart_wrap(sections[role], label_col_w * FS.FL.PT_PER_IN - 14, 8.6)),
                ha="left", va="center", fontsize=8.4, color="#4a4a4a", fontweight="bold", zorder=1)
    for ph in phase_order[1:]:
        xline = col_x[ph] - col_w[ph] / 2 - gutter / 2
        ax.plot((xline, xline), (header_h + 0.06, H - 0.12), linestyle=":", color="#c5c3bc", linewidth=0.6, zorder=1)

    positions, texts = {}, []
    for nid, (role, label, ntype, nmeta) in nodes.items():
        cx, cy = col_x[placement[nid]], row_y[role]
        w, h, lines = sized[nid]
        FS.draw_node(ax, ntype, cx - w / 2, cy - h / 2, w, h)
        texts.append(ax.text(cx, cy, "\n".join(lines), ha="center", va="center", fontsize=9.2, zorder=4,
                             linespacing=1.12))
        positions[nid] = (cx, cy, w, h)

    edge_texts = []
    # 沟槽坐标：列间空沟（竖向通道）、行间空沟（横向通道）——保证不穿方框
    ph_idx = {ph: i for i, ph in enumerate(phase_order)}
    def col_gutter_right(ph):      # 该列右侧沟槽 x
        i = ph_idx[ph]
        return col_x[ph] + col_w[ph] / 2 + gutter / 2 if i < len(phase_order) - 1 else col_x[ph] + col_w[ph] / 2 + gutter / 2
    def col_gutter_left(ph):
        i = ph_idx[ph]
        return col_x[ph] - col_w[ph] / 2 - gutter / 2
    def row_gutter(role, side):    # 某行上/下方沟槽 y
        i = role_order.index(role)
        if side == "above":
            return row_y[role] - row_h[role] / 2 - vpad / 2 if i > 0 else header_h + 0.10
        return row_y[role] + row_h[role] / 2 + vpad / 2 if i < len(role_order) - 1 else H - 0.10

    for start, end, lab, kind in edges:
        sx, sy, sw, sh = positions[start]
        tx, ty, tw, th = positions[end]
        s_ph, e_ph = placement[start], placement[end]
        rs, rt = role_order.index(nodes[start][0]), role_order.index(nodes[end][0])
        cn, ls, lw, arrow = FS.EDGE_KINDS.get(kind, FS.EDGE_KINDS[FS.DEFAULT_EDGE_KIND])
        forward = ph_idx[e_ph] >= ph_idx[s_ph]
        if forward:
            gx = col_gutter_right(s_ph)
            gy = row_gutter(nodes[end][0], "above") if rt >= rs else row_gutter(nodes[start][0], "below")
            points = [(sx + sw / 2, sy), (gx, sy), (gx, gy), (tx, gy), (tx, ty - th / 2)]
            lab_x, lab_y = gx + 0.04, (sy + gy) / 2 if sy != gy else gy - 0.10
        else:  # 回流：走下方沟槽
            gx = col_gutter_left(s_ph)
            gy = row_gutter(nodes[start][0], "below")
            points = [(sx - sw / 2, sy), (gx, sy), (gx, gy), (tx, gy), (tx, ty + th / 2)]
            lab_x, lab_y = gx - 0.04, (sy + gy) / 2
            arrow = "-|>"
        # 去掉重复点，避免退化
        pts = [points[0]]
        for p in points[1:]:
            if abs(p[0] - pts[-1][0]) > 1e-6 or abs(p[1] - pts[-1][1]) > 1e-6:
                pts.append(p)
        shape = Path(pts, [Path.MOVETO] + [Path.LINETO] * (len(pts) - 1))
        ax.add_patch(FancyArrowPatch(path=shape, arrowstyle=arrow, mutation_scale=9, color=INK,
                                     linewidth=lw, linestyle=ls, zorder=2))
        if lab:
            _t = ax.text(lab_x, lab_y, lab, ha="left", va="center", fontsize=7.8, zorder=6)
            _t.set_path_effects([_PE.withStroke(linewidth=2.4, foreground="white")])
            edge_texts.append(_t)
    if legend_w:
        FS.draw_legend(ax, legend_types, legend_kinds, W - legend_w - 0.15, 0.2)
    return fig, ax, texts, edge_texts


def lint_structure(mode, parsed):
    """结构体检（不渲染）：为 agent 产出"专业、有密度、串得通"的图给出可执行建议。"""
    mode, sections, nodes, edges, title, source, description, phases, placement, boundaries = parsed
    out = {"mode": mode, "advice": [], "score": 100}
    if mode == "quadrant":
        cells = nodes  # quadrant 路径里 nodes 实为 cells 结构
        return out
    n = len(nodes)
    if not edges:
        out["advice"].append("无任何连线：框架/流程图必须有连接关系，否则只是名词罗列。")
        out["score"] -= 30
    # （已按 HANDOFF Task 1.3 移除"节点类型单一 -10"与"线型单一 -6"——
    #   CSSCI 网格引擎刻意采用统一微圆角矩形 + 纯灰阶线型，不再逼迫花哨图形编码。）
    # 决策节点是否成对分支
    for nid, (_s, _l, t, _m) in nodes.items():
        if t == "decision":
            outs = [e for e in edges if e[0] == nid]
            if len(outs) < 2:
                out["advice"].append(f"判断节点「{_l}」出边不足 2 条：应给出"
                                     "「是/否」或多种分流并各自成边。")
                out["score"] -= 8
    # 平铺（全在一个分区）
    sec_size = Counter(v[0] for v in nodes.values())
    if len(sec_size) == 1 and n >= 5:
        out["advice"].append("全部节点挤在同一分区：建议按主体/程序/结果/监督等分组，提升层次与密度。")
        out["score"] -= 8
    # 标签过长 → 建议展开
    long_labels = [v[1] for v in nodes.values() if len(v[1]) > 18 and not v[3]["lines"]]
    if long_labels:
        out["advice"].append(f"{len(long_labels)} 个节点标签偏长且未展开子条目："
                             "可把要点拆成 items 子条目（默认折叠，需要时 expand），主标签更精炼。")
        out["score"] -= 4
    # 反馈/回流缺失（流程类）
    if mode in ("layered", "swimlane") and not any(e[3] == "feedback" for e in edges) and n >= 5:
        out["advice"].append("流程类图未发现反馈/回流边：若存在退回补正、重新提交等回路，"
                             "用 kind=feedback 显式表达，流程更完整。")
    out["score"] = max(0, out["score"])
    out["grade"] = "优" if out["score"] >= 90 else "良" if out["score"] >= 75 else "待优化"
    return out


def split_parts(parsed, max_nodes=10):
    """把过密的 layered/governance 结构按分组切成多份子结构（dict，可再 parse）。
    每份含其分组内的节点 + 两端都在本份内的连线；跨子图的连线收集为文字说明，避免悬空箭头。"""
    mode, sections, nodes, edges, title, source, description, phases, placement, boundaries = parsed
    if mode == "quadrant" or len(nodes) <= max_nodes:
        return [parsed], []
    sec_list = list(sections)
    groups = []          # 每份的 section 列表
    cur, cur_n = [], 0
    for s in sec_list:
        cnt = sum(1 for v in nodes.values() if v[0] == s)
        if cur and cur_n + cnt > max_nodes:
            groups.append(cur); cur, cur_n = [], 0
        cur.append(s); cur_n += cnt
    if cur:
        groups.append(cur)
    parts, cross_notes = [], []
    for gi, secs in enumerate(groups, 1):
        sset = set(secs)
        nids = {nid for nid, v in nodes.items() if v[0] in sset}
        sub_sections = {s: sections[s] for s in secs}
        sub_nodes = {nid: nodes[nid] for nid in nids}
        inside, external = [], []
        for a, b, lab, k in edges:
            if a in nids and b in nids:
                inside.append((a, b, lab, k))
            elif a in nids or b in nids:
                external.append((a, b, lab, k))
        for a, b, lab, k in external:
            cross_notes.append(
                f"第{gi}部分：「{nodes[a][1]}」—{lab or '关联'}→「{nodes[b][1]}」（跨子图连接）")
        parts.append((mode, sub_sections, sub_nodes, inside, title,
                      source, description, phases, placement, boundaries & set(secs)))
    return parts, cross_notes


def _tuple_to_struct(part, i, total):
    """把拆分出的子结构元组还原成可被 parse 的结构 JSON（layered 用 layers，否则 groups）。"""
    mode, sections, nodes, edges, title, source, description, phases, placement, boundaries = part
    key = "layers" if mode in ("layered", "timeline") else "groups"
    out = {"layout": mode, "title": f"{title}（{i}/{total}）", key: [], "nodes": [], "edges": []}
    if source:
        out["source"] = source
    if description:
        out["description"] = description
    for sid, stitle in sections.items():
        g = {"id": sid, "label": stitle}
        if sid in set(boundaries):
            g["boundary"] = True
        out[key].append(g)
    for nid, (sec, lbl, ntype, nmeta) in nodes.items():
        nd = {"id": nid, "label": lbl, "section": sec, "type": ntype}
        if nmeta.get("lines"):
            nd["items"] = nmeta["lines"]
        if nmeta.get("expand"):
            nd["expand"] = True
        out["nodes"].append(nd)
    for a, b, lab, k in edges:
        e = {"from": a, "to": b, "kind": k}
        if lab:
            e["label"] = lab
        out["edges"].append(e)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", help="框架结构 JSON；使用 --emit-preset 时可省略")
    parser.add_argument("--out-dir", required=False)
    parser.add_argument("--figure-number", type=int)
    parser.add_argument("--svg-only", action="store_true")
    parser.add_argument("--dpi", type=int, default=300, choices=(200, 300, 600),
                        help="位图导出分辨率，默认 300；投稿需高清可选 600")
    parser.add_argument("--splines", default="polyline", choices=("polyline", "ortho", "none"),
                    help="graphviz 连线路由：默认 polyline（稳定 0 重叠）；ortho 为实验性直角，HTML 展开标签下会降级")
    parser.add_argument("--self-check-mm", dest="self_check_mm", type=float, default=0,
                        help="额外输出按该版宽实寸排版的 self_check.png，供 Word 1:1 目检")
    parser.add_argument("--min-font-pt", dest="min_font_pt", type=float, default=9.0,
                        help="印刷有效字号下限，低于该值的文字先抬升再检查溢出；填 0 关闭")
    parser.add_argument("--text-overrides", dest="text_overrides", default=None,
                        help="文字替换映射 JSON（键=图内现有文字，值=替换文字）；应用情况记录进摘要")
    parser.add_argument("--emit-preset", choices=tuple(PRESETS), default=None,
                        help="只生成该构型的结构 JSON 供编辑，不渲染")
    parser.add_argument("--lint", action="store_true",
                        help="只体检结构质量（类型覆盖/决策分支/平铺/标签长度/关系线型多样性），不渲染")
    parser.add_argument("--renderer", choices=("auto", "grid", "d2", "graphviz", "matplotlib"), default="auto",
                        help="框架图渲染后端：auto/graphviz 优先用 dot 直接出图（更专业），matplotlib 走旧自绘兜底")
    parser.add_argument("--auto-split", action="store_true",
                        help="过密的 layered/governance 自动按分组拆成多张子图 + 跨图连接说明")
    parser.add_argument("--max-nodes-per-part", dest="max_nodes_per_part", type=int, default=10,
                        help="自动拆分时每份最多节点数，默认 10")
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

    if not args.emit_preset and not args.lint and not args.input:
        print("E_OPTION  需要提供结构 JSON，或使用 --emit-preset / --lint。", file=sys.stderr)
        return 2
    if args.lint:
        if not args.input:
            print("E_OPTION  --lint 需要结构 JSON。", file=sys.stderr)
            return 2
        try:
            _, _h, raw = read_data(args.input)
            parsed = parse(raw)
            report = lint_structure(parsed[0], parsed)
        except UserError as exc:
            print(exc.code, str(exc), file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    # —— 自动拆分：过密结构切成多张连贯子图，各自渲染 + 跨图连接清单 ——
    if args.auto_split:
        try:
            _, _h, raw = read_data(args.input)
            parsed0 = parse(raw)
        except UserError as exc:
            print(exc.code, str(exc), file=sys.stderr)
            return 2
        parts, cross = split_parts(parsed0, args.max_nodes_per_part)
        if len(parts) <= 1:
            # 不密，走常规单图渲染
            pass
        else:
            base = local_path(args.out_dir)
            base.mkdir(parents=True, exist_ok=True)
            produced = []
            for i, part in enumerate(parts, 1):
                struct = _tuple_to_struct(part, i, len(parts))
                pjson = base / f"子图{i}_结构.json"
                pjson.write_text(json.dumps(struct, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                sub = base / f"子图{i}"
                cmd = [sys.executable, str(Path(__file__).resolve()), str(pjson),
                       "--out-dir", str(sub), "--print-width-mm", str(args.print_width_mm),
                       "--dpi", str(args.dpi), "--renderer", args.renderer,
                       "--figure-number", str(args.figure_number or "") if args.figure_number else "1"]
                cmd = [c for c in cmd if c != ""]
                rr = subprocess.run(cmd, capture_output=True, text=True, cwd=str(local_path(".")))
                if rr.returncode == 0 and (sub / "framework.png").exists():
                    produced.append(f"子图{i}：{ '、'.join(struct.get('groups') and [g['label'] for g in struct['groups']] or []) }")
                else:
                    print(f"E_LAYOUT 子图{i} 渲染失败：{(rr.stderr or rr.stdout)[-160:]}", file=sys.stderr)
                    return 1
            lines = [f"# 拆分清单 · {parsed0[4]}", "",
                     f"原结构 {len(parsed0[2])} 节点超过单栏可清晰承载量，已按分组拆为 {len(parts)} 张子图。", "",
                     "## 子图", ""] + [f"- {p}" for p in produced] + ["", "## 跨子图连接（在各子图边界以文字标注）", ""]
            lines += [f"- {c}" for c in cross] or ["- 无"]
            (base / "拆分清单.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            print("OK", "；".join(str((base / f'子图{i}' / 'framework.png').relative_to(local_path('.'))) for i in range(1, len(parts) + 1)),
                  str((base / "拆分清单.md").relative_to(local_path('.'))))
            return 0
    if args.emit_preset:
        if not args.out_dir:
            print("E_OPTION  --emit-preset 需要 --out-dir。", file=sys.stderr)
            return 2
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

        # —— 矢量路径仅在用户显式 --renderer d2|graphviz 时启用；auto/grid 走确定性网格引擎 ——
        want_vector = (mode in ("layered", "governance", "swimlane")
                       and getattr(args, "renderer", "auto") in ("d2", "graphviz"))
        use_grid = (mode in ("layered", "governance", "swimlane", "quadrant", "timeline", "matrix")
                    and getattr(args, "renderer", "auto") in ("auto", "grid"))
        if want_vector:
            gv_nodes = nodes
            gv_edges = edges
            if args.text_overrides:
                try:
                    ov = json.loads(Path(args.text_overrides).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    ov = {}
                if ov:
                    def _ov(text):
                        return ov.get(text, text)
                    gv_nodes = {nid: (sec, _ov(lbl), t,
                                      {"lines": [_ov(x) for x in m["lines"]], "expand": m["expand"]})
                                for nid, (sec, lbl, t, m) in nodes.items()}
                    gv_edges = [(s_, d_, _ov(lab), k) for s_, d_, lab, k in edges]
            fontname = _gv_font_for(args.cjk_style)
            d2_dir = "right" if mode == "swimlane" else "down"
            d2_src = None
            if (getattr(args, "renderer", "auto") in ("auto", "d2")
                    and FRAMEWORK_D2.has_d2() and mode in ("layered", "governance")):
                d2_src = FRAMEWORK_D2.build_d2(mode, sections, gv_nodes, gv_edges, boundaries, title, "down")
            dot_src = FRAMEWORK_GV.build_dot(mode, sections, gv_nodes, gv_edges, boundaries,
                                             title, fontname, getattr(args, "splines", "polyline"))
            import tempfile
            scratch = Path(tempfile.mkdtemp(prefix="fwvec-"))
            chosen = None
            try:
                # 1) D2（首选：现代、正交、0 重叠才采纳）
                if d2_src:
                    rr = FRAMEWORK_D2.render(d2_src, scratch / "d2", scale=3, timeout=30)
                    if rr.get("ok"):
                        svgd = Path(rr["svg"]).read_text(encoding="utf-8")
                        nov, smp = FRAMEWORK_GV.svg_text_overlaps(svgd)
                        if nov == 0:
                            png = Path(rr["png"]) if rr.get("png") and Path(rr["png"]).exists() else None
                            chosen = ("d2", svgd, png, d2_src)
                        else:
                            args._d2_error = f"D2 文字重叠 {nov} 处（{('、'.join(smp[:3]))}）"
                    else:
                        args._d2_error = rr.get("error", "d2 渲染失败")
                # 2) graphviz（兜底）
                if chosen is None and dot_src and FL.has_dot():
                    res = FRAMEWORK_GV.render(dot_src, scratch / "gv", dpi=args.dpi, timeout=20)
                    if res.get("ok"):
                        svgg = FRAMEWORK_GV.postprocess_svg(Path(res["svg"]).read_text(encoding="utf-8"), fontname)
                        (scratch / "gv" / "framework.svg").write_text(svgg, encoding="utf-8")
                        if not args.svg_only:
                            FRAMEWORK_GV.svg_to_png(scratch / "gv" / "framework.svg",
                                                    scratch / "gv" / "framework.png", dpi=args.dpi)
                        nov2, smp2 = FRAMEWORK_GV.svg_text_overlaps(svgg)
                        if nov2 == 0:
                            png2 = scratch / "gv" / "framework.png"
                            chosen = ("graphviz", svgg, png2 if png2.exists() else None, dot_src)
                        else:
                            args._gv_error = f"graphviz 文字重叠 {nov2} 处（{('、'.join(smp2[:3]))}）"
                    else:
                        args._gv_error = res.get("error", "graphviz 渲染失败")
                # 3) 落定：仅对胜出引擎写唯一 output_directory
                if chosen:
                    engine, svg_text, png_src, src_text = chosen
                    with output_directory(args.out_dir, checked) as destination:
                        (destination / "framework.svg").write_text(svg_text, encoding="utf-8")
                        if png_src:
                            shutil.copy(str(png_src), str(destination / "framework.png"))
                        (destination / ("framework.d2" if engine == "d2" else "framework.gv")).write_text(
                            src_text, encoding="utf-8")
                        texts = FRAMEWORK_GV.svg_texts(svg_text)
                        (destination / "text_audit.json").write_text(json.dumps(
                            {"source": engine + "_svg", "all_text": texts,
                             "note": engine + " 直接渲染，文字为 SVG <text>，可在 Illustrator 编辑"},
                            ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                        prefix = f"图{args.figure_number}" if args.figure_number else "图〔待编号〕"
                        if mode == "layered":
                            description = description or "本图按所列层次展示审查节点及其适用顺序。"
                        else:
                            description = description or "本图按分组展示主体/机制及其关系。"
                        (destination / "caption.md").write_text(
                            f"{prefix}　{title}\n\n资料来源　{source}\n\n{description}\n", encoding="utf-8")
                        n_ov, sample = FRAMEWORK_GV.svg_text_overlaps(svg_text)
                        manifest = {
                            "chart_type": "framework_" + mode, "title": title, "source": source,
                            "figure_number": args.figure_number, "layout_engine": engine,
                            "renderer": engine, "nodes": len(nodes), "edges": len(edges),
                            "fonts": {"chinese": fontname, "latin": "Times New Roman", "via": engine},
                            "description": description, "boundaries": sorted(boundaries),
                            "relations": [{"from": a, "to": b,
                                           **({"label": l} if l else {}), **({"kind": k} if k != "flow" else {})}
                                          for a, b, l, k in edges],
                            "text_status": "待补依据" if source == "【待补依据】" else "待人工复核",
                            "print_size": {"target_width_mm": round(args.print_width_mm, 1),
                                           "note": f"{engine} 版式为内容自适应；如需 150mm 单栏，建议精简标签或拆图"},
                            "layout_feedback": {"text_overlaps": n_ov, "clean": n_ov == 0,
                                                "overlapping_pairs": sample, "advice": []},
                        }
                        (destination / "framework_summary.json").write_text(
                            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                        files = sorted(f.name for f in destination.iterdir())
                        relative = local_path(args.out_dir).relative_to(Path.cwd().resolve())
                        shutil.rmtree(scratch, ignore_errors=True)
                        return [(relative / f).as_posix() for f in files]
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            # 矢量皆失败或有重叠 → 记录原因，落到 matplotlib 兜底
            args._vector_error = getattr(args, "_d2_error", "") or getattr(args, "_gv_error", "") or "矢量引擎无 0 重叠结果"

        plt = plotting(args.svg_text_mode)
        set_wrap_metrics(mode, len(phases) if phases else 3, args.print_width_mm, args.font_scale)
        quadrant_payload = None
        graph_meta = None
        if mode == "quadrant":
            # parse() 把 axes 与 cells 放在 phases / placement 位上返回
            axes_spec, quadrant_cells = phases, placement
            if use_grid:
                fig, ax, texts, edge_texts, graph_meta = FRAMEWORK_GRID.draw_grid_quadrant(
                    plt, axes_spec, quadrant_cells, title,
                    print_width_mm=args.print_width_mm, cjk_style=args.cjk_style)
            else:
                fig, ax, texts, edge_texts = draw_quadrant(plt, axes_spec, quadrant_cells, title)
                graph_meta = None
            nodes = {cell_id: ("q", cell_label) for cell_id, cell_label, _ in quadrant_cells}
            edges = []
            sections, phases, placement = {}, {}, {}
            quadrant_payload = {
                "axes": {name: axes_spec[name]["label"] for name in ("x", "y")},
                "cells": [{"id": cell_id, "label": cell_label, "items": cell_items}
                          for cell_id, cell_label, cell_items in quadrant_cells]}
        elif mode == "matrix":
            fig, ax, texts, edge_texts, graph_meta = FRAMEWORK_GRID.draw_grid_matrix(
                plt, mode, sections, nodes, edges, boundaries,
                print_width_mm=args.print_width_mm, cjk_style=args.cjk_style)
            quadrant_payload = {"columns": sections.get("_cols"), "rows": sections.get("_rows")}
        elif mode == "swimlane":
            if use_grid:
                fig, ax, texts, edge_texts, graph_meta = FRAMEWORK_GRID.draw_grid_swimlane(
                    plt, sections, nodes, edges, phases, placement,
                    print_width_mm=args.print_width_mm, cjk_style=args.cjk_style)
            else:
                fig, ax, texts, edge_texts = draw_swimlane(plt, sections, nodes, edges, phases, placement)
                graph_meta = None
        else:
            if use_grid:
                _arch = FRAMEWORK_GRID._detect_arch(mode, list(sections.keys()), nodes)
                _fn = (FRAMEWORK_GRID.draw_grid_sieve if _arch == "decision-sieve"
                       else FRAMEWORK_GRID.draw_grid_timeline if _arch == "timeline-statemachine"
                       else FRAMEWORK_GRID.draw_grid_framework)
                fig, ax, texts, edge_texts, graph_meta = _fn(
                    plt, mode, sections, nodes, edges, boundaries,
                    print_width_mm=args.print_width_mm, cjk_style=args.cjk_style)
            else:
                fig, ax, texts, edge_texts, graph_meta = draw_graph(plt, mode, sections, nodes, edges, boundaries)
        apply_font_scale(fig, args.font_scale)
        fit_ratio = _fit_framework_to_width(fig, args.print_width_mm)   # 画布与字体同比缩，文字贴合框
        font_floor = 0
        try:
            details = fonts(fig, plt, args.allow_latin_fallback, args.cjk_style)
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()

            # 框架图不在缩放后硬抬字号（那会制造"字比框大"的重叠）；
            # 仅按比例缩放到目标版宽，文字始终贴框，再如实做几何反馈。
            if mode in ("layered", "governance", "swimlane") or (mode == "quadrant" and graph_meta):
                layout_feedback = _graph_layout_feedback(fig, ax, texts, edge_texts, renderer, boxes=(graph_meta or {}).get("box_list"))
            else:
                layout_feedback = _quadrant_feedback(fig, ax, texts, edge_texts, renderer)

            # 若仍有越出整幅画布者，按同比例再整体缩一次（画布+字一起缩，保持贴合）
            def beyond_canvas():
                for t in list(texts) + list(edge_texts):
                    ext = t.get_window_extent(renderer)
                    if not all(fig.bbox.contains(*pt) for pt in ext.get_points()):
                        return True
                return False
            fitted = round(args.font_scale * fit_ratio, 2)
            extra = 1.0
            while beyond_canvas() and extra > 0.8:
                extra = round(extra * 0.96, 3)
                from matplotlib.text import Text
                for t in fig.findobj(Text):
                    t.set_fontsize(max(0.5, t.get_fontsize() * 0.96))
                fw, fh = fig.get_size_inches()
                fig.set_size_inches(fw * 0.96, fh * 0.96, forward=True)  # 画布与字同比缩，避免失配
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
            if extra < 1.0:
                if mode in ("layered", "governance", "swimlane") or (mode == "quadrant" and graph_meta):
                    layout_feedback = _graph_layout_feedback(fig, ax, texts, edge_texts, renderer, boxes=(graph_meta or {}).get("box_list"))
                else:
                    layout_feedback = _quadrant_feedback(fig, ax, texts, edge_texts, renderer)
            if layout_feedback.get("advice"):
                layout_feedback["advice"].append(
                    "如反馈非空：缩短标签、减少同区节点、或拆分分区后复渲染。")
            # 有效字号受"版宽/文本量"物理约束：过低不靠硬抬字号（会造成重叠），而是如实提示
            ps_note = print_size_report(fig, args.print_width_mm)
            eff = ps_note.get("min_font_pt_at_target")
            if (graph_meta or {}).get("edge_crossings") is not None:
                layout_feedback["edge_crossings"] = graph_meta["edge_crossings"]
                if graph_meta["edge_crossings"] >= 3:
                    layout_feedback["clean"] = False
                    layout_feedback["advice"].append(
                        f"连线交叉 {graph_meta['edge_crossings']} 处：该结构过于网状，单栏一张难画清晰；"
                        "建议拆为多张子图、减少跨组连线，或改用对照表。")
            if (graph_meta or {}).get("dash_solid_crossings") is not None:
                layout_feedback["dash_solid_crossings"] = graph_meta["dash_solid_crossings"]
                if graph_meta["dash_solid_crossings"] > 0:
                    layout_feedback["advice"].append(
                        f"虚线×实线交叉 {graph_meta['dash_solid_crossings']} 处（虚线多为指导/备案/回流，"
                        "穿实线较显杂乱）：可将该关系改走外侧轨道、改用同向平行连线，或拆图降密度。")
            if (graph_meta or {}).get("archetype") is not None:
                layout_feedback["archetype"] = graph_meta["archetype"]
                if graph_meta["archetype"] == "decision-sieve":
                    layout_feedback["advice"].append(
                        "拓扑判定为 decision-sieve(阶梯式要件审查/比例原则/犯罪构成/涵摄)：满宽泳道会造成大量死白、"
                        "Data-Ink 偏低，宜改用「中轴等宽卡片垂直递进 + 右侧淘汰汇流总线」的漏斗布局"
                        "(见 references/archetype-contract.md)。")
            if (graph_meta or {}).get("dangling_endpoints"):
                layout_feedback["dangling_endpoints"] = graph_meta["dangling_endpoints"]
                layout_feedback["clean"] = False
                layout_feedback["advice"].append(
                    f"检测到 {graph_meta['dangling_endpoints']} 处悬空箭头(终点未落在任何节点框上)：属渲染硬伤，"
                    "需为终点补目标节点或修正连线，禁止静默产出指向虚空的箭头。")
            if eff is not None and args.min_font_pt > 0 and eff < args.min_font_pt:
                note = (f"{args.print_width_mm:g}mm 版芯下有效字号约 {eff}pt，低于 {args.min_font_pt:g}pt："
                        "框架图文本多时单栏难兼顾清晰度，建议精简标签、用 items/expand 折叠子条目、"
                        "减少节点、拆图，或以 --print-width-mm 170/180 通栏。")
                layout_feedback["font_note"] = note
                layout_feedback["advice"].append(note)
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
                # 视觉门禁·像素回读（防"几何过、像素空"假绿）
                _ink = (graph_meta or {}).get("ink_cells")
                if _ink and (destination / "framework.png").exists():
                    try:
                        import visual_gate as _vg
                        _vgissues = _vg.audit_png(str(destination / "framework.png"), graph_meta,
                                                  dpi=args.dpi, canvas_mm_w=args.print_width_mm or 150.0)
                        if layout_feedback is None:
                            layout_feedback = {"clean": True, "advice": []}
                        layout_feedback["visual_gate"] = _vgissues
                        if any(i.get("severity") == "error" for i in _vgissues):
                            layout_feedback["clean"] = False
                            layout_feedback.setdefault("advice", []).append(
                                _vgissues[0]["message"])
                    except Exception as _e:
                        layout_feedback = layout_feedback or {}
                        layout_feedback["visual_gate"] = [{"rule": "VIS_GATE_ERR", "message": str(_e)[:120]}]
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
                                   **({"label": relation} if relation else {}),
                                   **({"kind": kind} if kind != "flow" else {})}
                                  for start, end, relation, kind in edges],
                      "text_status": "待补依据" if source == "【待补依据】" else "待人工复核",
                      "text_overrides_applied": summary_fw}
                if graph_meta:
                    manifest["layout_engine"] = graph_meta.get("engine")
                    manifest["edges_drawn"] = graph_meta.get("edges_drawn")
                elif mode in ("swimlane", "quadrant"):
                    manifest["layout_engine"] = "measured"
                if layout_feedback is not None:
                    manifest["layout_feedback"] = layout_feedback
                if quadrant_payload:
                    manifest["quadrant"] = quadrant_payload
                    if "cells" in quadrant_payload:
                        manifest["nodes"] = sum(len(cell["items"]) for cell in quadrant_payload["cells"])
                    elif "rows" in quadrant_payload:
                        manifest["nodes"] = len(quadrant_payload["rows"])
                if phases:
                    manifest["phases"] = list(phases.values())
                    manifest["placements"] = {
                        node: {"role": sections[sec], "phase": phases[placement[node]]}
                        for node, (sec, _text, _t, _x) in nodes.items()}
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
