"""framework_style.py — 框架图视觉语言：语义形状库、关系线型、图例、精确文字度量。

设计目标：让框架图具备「图例可视化 / 精密 / 专业」的观感，而不是 Word 方框堆叠。
- 节点按语义类型用不同形状 + 灰度：actor 圆角矩形 / norm 双线框 / decision 菱形 /
  output 旗形 / mechanism 六边形 / external 虚线圆角。
- 关系按类型用不同线型/箭头：授权 实线粗 / 指导 长虚线 / 衔接 点划线 / 监督 实线+空心箭头 /
  报备·备案 点线 / 反馈·回流 回环虚线。
- 图例：自动收集本图实际用到的形状与线型，生成右下角说明。
- 文字度量：用 matplotlib TextPath 以真实字体量宽，尽量单行，放不下才折行。
所有绘制只产出 matplotlib patch/text，不在页面绘图；最终仍由 render_framework_svg 统一渲染导出。
"""
import framework_layout as FL

INK = "#1f1f1f"

# 节点语义类型 -> (中文名, 形状key, 面填充, 边线型)
NODE_TYPES = {
    "actor":     ("权力主体",   "round",  "#ffffff", "solid"),
    "norm":      ("规范/依据",  "double", "#f1f0ec", "solid"),
    "decision":  ("判断/分流",  "diamond", "#ffffff", "solid"),
    "output":    ("结果/产出",  "flag",   "#eef1f4", "solid"),
    "mechanism": ("制度机制",   "hex",    "#f5f4f0", "solid"),
    "external":  ("域外/外部",  "round",  "#fafafa", "dashed"),
    "process":   ("程序/环节",  "rect",   "#ffffff", "solid"),
}
DEFAULT_NODE_TYPE = "process"

# 关系类型 -> (中文名, linestyle, linewidth, arrowstyle)
EDGE_KINDS = {
    "authorize": ("授权",   "solid",  1.5, "-|>"),
    "guide":     ("指导",   (0, (6, 3)), 1.0, "-|>"),
    "link":      ("衔接",   (0, (4, 2, 1, 2)), 1.0, "-|>"),
    "supervise": ("监督",   "solid",  1.0, "o-|"),
    "file":      ("备案",   (0, (1, 1.6)), 1.0, "-|>"),
    "feedback":  ("反馈",   (0, (5, 2)), 1.0, "-|>"),
    "flow":      ("流转",   "solid",  1.1, "-|>"),
}
DEFAULT_EDGE_KIND = "flow"


# ---------- 精确文字度量（真实字体） ----------
_METRIC = {"font": None}


def set_metric_font(font_path):
    _METRIC["font"] = font_path


def text_pt(width_in_fig, dpi):
    return width_in_fig


def measure_lines_pt(lines, font_pt, font_path=None):
    """用字体粗略量每行宽度（pt）。CJK=整宽、半角=0.55。"""
    return [FL.text_w_pt(ln, font_pt) for ln in lines]


def smart_wrap(text, max_w_pt, font_pt=10.5, prefer_punct=True):
    """尽量单行；超过 max_w_pt 才折行，优先在顿号/逗号/连接处断。"""
    w = FL.text_w_pt(text, font_pt)
    if w <= max_w_pt or not text:
        return [text]
    cuts = "、，；，/和与及的" if prefer_punct else "、，；"
    # 按逗号/顿号切段再贪心装箱
    segs, cur = [], ""
    for ch in text:
        cur += ch
        if ch in cuts:
            segs.append(cur); cur = ""
    if cur:
        segs.append(cur)
    lines, line = [], ""
    for seg in segs:
        cand = line + seg
        if FL.text_w_pt(cand, font_pt) <= max_w_pt or not line:
            line = cand
        else:
            lines.append(line); line = seg
    if line:
        lines.append(line)
    # 若单段仍超宽，再按字数硬断
    out = []
    for ln in lines:
        while FL.text_w_pt(ln, font_pt) > max_w_pt and len(ln) > 1:
            # 找半长处断
            half = len(ln) // 2
            out.append(ln[:half]); ln = ln[half:]
        out.append(ln)
    return out or [text]


def node_size(label, items=None, font_pt=10.5, max_w_pt=118.0, pad_x=10.0, pad_y=8.0,
              line_pt=13.0, ntype="process"):
    """返回 (w_in, h_in, lines)。items 为按需展开的子条目；空则仅主标签。
    ntype 影响内边距：菱形/双线/六边形可用面积小，额外留白。"""
    lines = smart_wrap(label, max_w_pt, font_pt)
    if items:
        lines = lines + ["· " + it for it in items]
    extra_x = 30.0 if ntype == "decision" else (10.0 if ntype in ("hex", "double", "flag") else 0.0)
    extra_y = 16.0 if ntype == "decision" else 0.0
    w_pt = max(FL.text_w_pt(ln, font_pt) for ln in lines) * 1.0 + 2 * pad_x + extra_x
    h_pt = len(lines) * line_pt * 1.08 + 2 * pad_y + extra_y
    return (max(w_pt, 52.0) / FL.PT_PER_IN, max(h_pt, 34.0) / FL.PT_PER_IN, lines)


# ---------- 形状绘制（在 matplotlib ax 上，坐标：英寸，y 向下） ----------
def _round(ax, x, y, w, h, fc, ec, ls, lw, z):
    from matplotlib.patches import FancyBboxPatch
    r = min(w, h) * 0.12
    p = FancyBboxPatch((x + r, y + r), w - 2 * r, h - 2 * r,
                       boxstyle=f"round,pad={r},rounding_size={r}",
                       mutation_aspect=1, linewidth=lw, edgecolor=ec, facecolor=fc,
                       linestyle=ls, zorder=z)
    ax.add_patch(p)


def _rect(ax, x, y, w, h, fc, ec, ls, lw, z):
    from matplotlib.patches import Rectangle
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec, linestyle=ls,
                           linewidth=lw, zorder=z))


def _double(ax, x, y, w, h, fc, ec, ls, lw, z):
    from matplotlib.patches import Rectangle
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec, linestyle="solid",
                           linewidth=lw, zorder=z))
    d = 0.04
    ax.add_patch(Rectangle((x + d, y + d), w - 2 * d, h - 2 * d, facecolor="none",
                           edgecolor=ec, linewidth=lw * 0.7, zorder=z + 1))


def _diamond(ax, x, y, w, h, fc, ec, ls, lw, z):
    from matplotlib.patches import Polygon
    cx, cy = x + w / 2, y + h / 2
    pts = [(cx, y), (x + w, cy), (cx, y + h), (x, cy)]
    ax.add_patch(Polygon(pts, closed=True, facecolor=fc, edgecolor=ec, linestyle=ls,
                         linewidth=lw, zorder=z))


def _flag(ax, x, y, w, h, fc, ec, ls, lw, z):
    from matplotlib.patches import Polygon
    c = min(w, h) * 0.22
    pts = [(x, y), (x + w, y), (x + w, y + h - c), (x + w - c, y + h), (x, y + h)]
    ax.add_patch(Polygon(pts, closed=True, facecolor=fc, edgecolor=ec, linestyle=ls,
                         linewidth=lw, zorder=z))


def _hex(ax, x, y, w, h, fc, ec, ls, lw, z):
    from matplotlib.patches import Polygon
    c = min(w, h) * 0.18
    pts = [(x + c, y), (x + w - c, y), (x + w, y + h / 2), (x + w - c, y + h),
           (x + c, y + h), (x, y + h / 2)]
    ax.add_patch(Polygon(pts, closed=True, facecolor=fc, edgecolor=ec, linestyle=ls,
                         linewidth=lw, zorder=z))


SHAPES = {"round": _round, "rect": _rect, "double": _double,
          "diamond": _diamond, "flag": _flag, "hex": _hex}


def draw_node(ax, ntype, x, y, w, h, boundary=False):
    """按语义类型画节点，返回用于边吸附的几何 (cx,cy,w,h)。"""
    cn, shape, fc, base_ls = NODE_TYPES.get(ntype, NODE_TYPES[DEFAULT_NODE_TYPE])
    ls = "dashed" if (boundary or base_ls == "dashed") else base_ls
    ec = INK if ntype != "external" else "#6a6a6a"
    lw = 1.0 if ntype not in ("norm",) else 1.1
    SHAPES[shape](ax, x, y, w, h, fc, ec, ls, lw, 3)
    return (x + w / 2, y + h / 2, w, h)


# ---------- 图例 ----------
def draw_legend(ax, node_types_used, edge_kinds_used, x, y, w=2.15):
    """右下角图例：符号列与文字列固定对齐，行高统一。x,y 为图例框左上角（英寸）。"""
    from matplotlib.patches import Rectangle, FancyArrowPatch
    from matplotlib.path import Path
    n = len(node_types_used) + len(edge_kinds_used)
    if n == 0:
        return
    row, pad_top, pad_bot = 0.22, 0.34, 0.14
    box_h = pad_top + n * row + pad_bot
    ax.add_patch(Rectangle((x, y), w, box_h, facecolor="#fbfbfa", edgecolor="#d8d6cd",
                           linewidth=0.7, zorder=8))
    ax.text(x + 0.12, y + 0.17, "图 例", fontsize=8.8, fontweight="bold", va="center", zorder=9)
    sym_cx, txt_x = x + 0.40, x + 0.74
    yy = y + pad_top + row / 2
    for t in node_types_used:
        cn, shape, fc, base_ls = NODE_TYPES[t]
        sw, sh = 0.40, 0.16
        SHAPES[shape](ax, sym_cx - sw / 2, yy - sh / 2, sw, sh, fc, INK,
                      "dashed" if base_ls == "dashed" else "solid", 0.9, 9)
        ax.text(txt_x, yy, cn, fontsize=8.0, va="center", ha="left", zorder=9)
        yy += row
    for k in edge_kinds_used:
        cn, ls, lw, arrow = EDGE_KINDS[k]
        # 留足两端空间，避免箭头被裁；空心箭(supervise)单独保证圆头可见
        ax.add_patch(FancyArrowPatch(path=Path([(sym_cx - 0.26, yy), (sym_cx + 0.22, yy)],
                                               [Path.MOVETO, Path.LINETO]),
                                     arrowstyle=arrow, mutation_scale=11, color=INK,
                                     linewidth=lw, linestyle=ls, zorder=9,
                                     shrinkA=0, shrinkB=0))
        ax.text(txt_x, yy, cn, fontsize=8.0, va="center", ha="left", zorder=9)
        yy += row
