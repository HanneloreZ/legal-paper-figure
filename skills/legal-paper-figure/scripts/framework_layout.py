"""framework_layout.py — 框架图几何布局：graphviz/dot 优先，纯 Python 自适应回退。

设计：dot 只负责「算坐标与连线路由」，不渲染文字；节点框尺寸由本模块按 CJK
文字度量显式喂给 dot（dot 默认字体宽度会低估中文），最终仍由 render_framework_svg
用 matplotlib 重绘，保留可编辑 <text>、字体绑定、配色与文字审计。

坐标约定：输出统一为「英寸、左上角原点、y 向下」，与 matplotlib 里 ax.set(ylim=(H,0))
的倒置坐标一致，便于直接落 Rectangle/折线。
"""
import json
import shutil
import subprocess
import unicodedata

PT_PER_IN = 72.0


def has_dot():
    return shutil.which("dot") is not None


# ---------- 文字度量（CJK 全角近似） ----------
def char_w(ch, font_pt=9.5):
    """单字符近似宽度（pt）。CJK 及全角标点按整字宽（实测约 1.24em，留足），其余按半宽。"""
    if unicodedata.east_asian_width(ch) in ("F", "W"):
        return font_pt * 1.36
    return font_pt * 0.6


def text_w_pt(text, font_pt=9.5):
    return sum(char_w(c, font_pt) for c in text)


def wrap_label(text, max_w_pt=68.0, font_pt=9.5):
    """按像素宽度换行（中文逐字可断），返回行列表；无空格语言友好。"""
    if not text:
        return [""]
    lines, cur, cur_w = [], "", 0.0
    for ch in text:
        w = char_w(ch, font_pt)
        if cur_w + w > max_w_pt and cur:
            lines.append(cur)
            cur, cur_w = ch, w
        else:
            cur += ch
            cur_w += w
    if cur:
        lines.append(cur)
    return lines or [text]


def node_size_in(label, font_pt=9.5, max_w_pt=72.0, pad_x=10.0, pad_y=8.0, line_pt=12.0):
    """由标签算出节点框尺寸（英寸）。"""
    lines = wrap_label(label, max_w_pt, font_pt)
    w_pt = max(text_w_pt(ln, font_pt) for ln in lines) + 2 * pad_x
    h_pt = len(lines) * line_pt + 2 * pad_y
    return (max(w_pt, 46.0) / PT_PER_IN, max(h_pt, 30.0) / PT_PER_IN, lines)


# ---------- graphviz/dot 布局 ----------
def _dot_source(nodes, edges, ranks=None, rankdir="TB", sep="0.5", nodesep="0.16", ranksep="0.45"):
    """nodes: [(id,label,w_in,h_in)]; edges: [(src,dst)]; ranks: {id:rank层号} 或 None。"""
    L = ["digraph G {",
         f'  graph[rankdir={rankdir}, splines=polyline, nodesep={nodesep}, ranksep={ranksep}, sep="{sep}"];',
         "  node[shape=box, label=\"\"];"]
    for nid, _lab, w, h in nodes:
        L.append(f'  "{nid}"[width={w:.3f}, height={h:.3f}];')
    for src, dst in edges:
        L.append(f'  "{src}" -> "{dst}";')
    if ranks:
        byrank = {}
        for nid, rk in ranks.items():
            byrank.setdefault(rk, []).append(nid)
        for rk in sorted(byrank):
            L.append("  {rank=same; " + " ".join(f'"{n}"' for n in byrank[rk]) + "}")
    L.append("}")
    return "\n".join(L)


def _flip_y(y_in, bbox_h_in):
    return bbox_h_in - y_in


def dot_layout(nodes, edges, ranks=None, rankdir="TB", timeout=8):
    """返回 dict: nodes{id:(x_in,y_in,w,h)}(左上角), edges{ (s,d): [pts] }, W,H 画布英寸。
    失败或超时抛 RuntimeError，交由调用方回退。"""
    src = _dot_source(nodes, edges, ranks, rankdir)
    try:
        out = subprocess.run(["dot", "-Tjson"], input=src.encode("utf-8"),
                             capture_output=True, timeout=timeout)
    except Exception as exc:
        raise RuntimeError(f"dot 执行失败: {exc}")
    if out.returncode != 0:
        raise RuntimeError(f"dot 返回非零: {out.stderr.decode('utf-8','ignore')[:200]}")
    try:
        data = json.loads(out.stdout.decode("utf-8"))
    except ValueError as exc:
        raise RuntimeError(f"dot JSON 解析失败: {exc}")
    bb = [float(v) for v in data["bb"].split(",")]
    x0, y0, x1, y1 = bb
    canvas_w, canvas_h = (x1 - x0) / PT_PER_IN, (y1 - y0) / PT_PER_IN
    size_map = {nid: (w, h) for nid, _l, w, h in nodes}
    pos = {}
    for obj in data.get("objects", []):
        nm = obj.get("name")
        if not nm or "pos" not in obj:   # 跳过 cluster 子图等无坐标对象
            continue
        cx_pt, cy_pt = (float(v) for v in obj["pos"].split(","))
        w_in, h_in = size_map.get(nm, (obj.get("width", 1), obj.get("height", 0.5)))
        left_pt, bottom_pt = cx_pt - w_in * PT_PER_IN / 2, cy_pt - h_in * PT_PER_IN / 2
        top_in = (y1 - bottom_pt) / PT_PER_IN
        # 统一坐标原点：把 dot 的绝对点坐标平移使 min=0
        left_in = (left_pt - x0) / PT_PER_IN
        top_in = (y1 - (bottom_pt + h_in * PT_PER_IN)) / PT_PER_IN
        pos[nm] = (left_in, max(top_in, 0.0), w_in, h_in)
    # 平移归一（以最小 x/y 为 0）
    if pos:
        minx = min(p[0] for p in pos.values())
        miny = min(p[1] for p in pos.values())
        pos = {k: (v[0] - minx, v[1] - miny, v[2], v[3]) for k, v in pos.items()}
    else:
        minx = miny = 0.0
    edge_routes = {}
    for e in data.get("edges", []):
        tail = data["objects"][e["tail"]]["name"]
        head = data["objects"][e["head"]]["name"]
        raw = e.get("pos") or ""
        # graphviz pos 折线："e,x,y  x1,y1  x2,y2 ..."（首段带 e,/p, 前缀）
        pts = []
        for tk in raw.split():
            if tk[:2] in ("e,", "p,"):
                tk = tk[2:]
            elif tk[:1].isalpha() and "," in tk:
                tk = tk.split(",", 1)[1]
            if "," in tk:
                sp = tk.split(",")
                try:
                    ax_pt, ay_pt = float(sp[0]), float(sp[1])
                except ValueError:
                    continue
                # 与节点同一归一化：绝对英寸 - 原点平移 - minx/miny
                pts.append(((ax_pt - x0) / PT_PER_IN - minx, (y1 - ay_pt) / PT_PER_IN - miny))
        edge_routes[(tail, head)] = pts
    # 画布尺寸含边距
    maxr = max((p[0] + p[2] for p in pos.values()), default=1.0)
    maxb = max((p[1] + p[3] for p in pos.values()), default=1.0)
    for pts in edge_routes.values():
        for px, py in pts:
            maxr, maxb = max(maxr, px), max(maxb, py)
    return {"pos": pos, "edges": edge_routes, "W": maxr, "H": maxb}


# ---------- 纯 Python 自适应回退（dot 不可用时） ----------
def fallback_layered(nodes, edges, ranks=None):
    """按 ranks（或拓扑层）分行；每行按测得宽度水平排布，居中；边按行做正交通道。
    返回与 dot_layout 相同结构。"""
    ids = [n[0] for n in nodes]
    if ranks is None:
        ranks = _topo_ranks(ids, edges)
    # 每行节点按入边中位数排序，减少交叉（barycenter 一次迭代）
    preds = {i: [s for s, d in edges if d == i] for i in ids}
    succs = {i: [d for s, d in edges if s == i] for i in ids}
    byrank = {}
    for nid, rk in ranks.items():
        byrank.setdefault(rk, []).append(nid)
    order_in_rank = {}
    for rk in sorted(byrank):
        def bary(nid):
            xs = [order_in_rank.get(p, 0) for p in preds[nid]] or [0]
            return sum(xs) / len(xs)
        row = sorted(byrank[rk], key=bary)
        for idx, nid in enumerate(row):
            order_in_rank[nid] = idx
    gap = 0.34
    pos, row_bounds = {}, []
    y = 0.0
    for rk in sorted(byrank):
        row = byrank[rk]
        widths = {n: size_map_for(nodes, n)[0] for n in row}
        total = sum(widths.values()) + gap * (len(row) - 1)
        x = -total / 2
        for n in row:
            w, h = widths[n], size_map_for(nodes, n)[1]
            pos[n] = (x, y, w, h)
            x += w + gap
        rh = max(size_map_for(nodes, n)[1] for n in row)
        row_bounds.append((y, y + rh, sorted(pos[n][0] for n in row)))
        y += rh + 0.95
    # 归一 x 使最小为 0
    minx = min(p[0] for p in pos.values()) if pos else 0
    pos = {k: (v[0] - minx, v[1], v[2], v[3]) for k, v in pos.items()}
    edge_routes = {}
    for (s, d) in edges:
        sx, sy, sw, sh = pos[s]
        dx, dy, dw, dh = pos[d]
        p0 = (sx + sw / 2, sy + sh)
        p1 = (dx + dw / 2, dy)
        my = (sy + sh + dy) / 2
        edge_routes[(s, d)] = [p0, (sx + sw / 2, my), (dx + dw / 2, my), p1]
    W = max((p[0] + p[2] for p in pos.values()), default=1.0)
    H = max((p[1] + p[3] for p in pos.values()), default=1.0)
    return {"pos": pos, "edges": edge_routes, "W": W, "H": H}


def size_map_for(nodes, nid):
    for n in nodes:
        if n[0] == nid:
            return (n[2], n[3])
    return (1.0, 0.5)


def _topo_ranks(ids, edges):
    indeg = {i: 0 for i in ids}
    succ = {i: [] for i in ids}
    for s, d in edges:
        indeg[d] = indeg.get(d, 0) + 1
        succ[s].append(d)
    rank = {i: 0 for i in ids}
    stack = [i for i in ids if indeg[i] == 0] or ids[:1]
    seen = set()
    order = []
    # 最长路分层
    def dfs(u):
        order.append(u)
        for v in succ.get(u, []):
            rank[v] = max(rank[v], rank[u] + 1)
            if v not in seen:
                seen.add(v)
                dfs(v)
    for s in stack:
        dfs(s)
    # 未触达节点追加到最大层
    mx = max(rank.values()) if rank else 0
    for i in ids:
        if i not in order:
            rank[i] = mx
    return rank
