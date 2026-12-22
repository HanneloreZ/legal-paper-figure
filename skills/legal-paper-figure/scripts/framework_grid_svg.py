# -*- coding: utf-8 -*-
"""framework_grid_svg.py — 确定性 CSSCI 等宽网格框架引擎（纯 Matplotlib，毫米坐标系）。

设计目标（对齐 HANDOFF.md Task 1）：
- 直接锁死印刷版宽（默认 150mm）+ 毫米坐标网格，杜绝"先画大图再缩放"，实现
  CSSCI 期刊的左右拉通对齐、纯灰阶、零穿字，且零新增外部依赖。
- 返回与 draw_graph 完全兼容的 5 元组 (fig, ax, node_texts, edge_texts, meta)，
  使工作台 t0/t1 单击改字、text_audit、真字体校验、self_check、草稿水印零改动复用。

本模块只做纯计算与绘制，不做任何审美自由发挥：所有色值/字号/间距/线宽/布局公式
均来自指令书，锁定不变。
"""
import os
import re
from collections import defaultdict

from render_empirical_chart import CJK_STYLE_PRESETS, INK, _ensure_regular_songti_ttf

MM_PER_IN = 25.4

# —— A. 版芯硬规约（mm）——
MARGIN_X = 3.0
MARGIN_Y = 3.0
TITLE_COL_W = 22.0
BAND_GAP = 8.5
PAD_X = 4.0
NODE_GAP_X = 4.5
SUB_ROW_GAP = 8.5       # 微调2：7.0→8.5，给标签骑线让出竖直空间
BAND_PAD_Y = 4.0
RAIL_W_ON = 11.0

# —— 字号（pt）——
MAIN_PT = 9.0
SUB_PT = 8.0
TITLE_PT = 8.5
EDGE_PT = 7.8
LINE_FACTOR = 1.35          # 行高系数（略大于规范 1.32，为 matplotlib 实际行距留安全余量）
TEXT_PAD_X = 3.0            # 节点内左右安全垫，防出框


def _is_full(ch):
    o = ord(ch)
    return (0x2e80 <= o <= 0x9fff or 0xf900 <= o <= 0xfaff or 0xff00 <= o <= 0xffef
            or 0x3000 <= o <= 0x303f or 0x2018 <= o <= 0x201d or o in (0x2014, 0x2026))


class _Measurer:
    """真实字体宽度测量（FT2Font 优先），不可用则降级估算。禁止 1.36 系数。"""

    def __init__(self, cjk_style):
        self.ft = None
        self.cache = {}
        # v9 规格1：先解包 macOS Songti.ttc 的 Regular/Bold 子字体并重注册，
        # 使后续 findfont 命中真常规体而非 .ttc index0 的 Black 面。
        try:
            _ensure_regular_songti_ttf()
        except Exception:
            pass
        try:
            from matplotlib import font_manager as fm
            from matplotlib.ft2font import FT2Font
            _probe = "全"  # 用一个必含的 CJK 字形判定候选字体是否覆盖中文
            _heavy = ("black", "heavy", "extrabold", "bold")

            def _cjk_ft(n):
                try:
                    path = fm.findfont(fm.FontProperties(family=n), fallback_to_default=False)
                except Exception:
                    return None
                if not (path and os.path.exists(path)):
                    return None
                try:
                    ft = FT2Font(path)
                except Exception:
                    return None
                # 仅接受真正含 CJK 字形的字体，避免 generic serif→DejaVu 无中文。
                return ft if ft.get_char_index(ord(_probe)) else None

            cjk = []
            for n in (CJK_STYLE_PRESETS.get(cjk_style) or CJK_STYLE_PRESETS["auto"]):
                ft = _cjk_ft(n)
                if ft is not None:
                    cjk.append(ft)
            # 字重阶梯：CJK 候选里优先常规体面（跳过 Songti.ttc 的 Black 默认面），
            # 与 render_empirical_chart.fonts() 同口径；但当本机唯一 CJK 字体即
            # Black（如仅有 Songti.ttc）时，仍取该字体以与渲染器实际用字一致，
            # 保证测宽口径匹配、且不产生缺字形警告。
            self.ft = next(
                (ft for ft in cjk
                 if not any(tag in (getattr(ft, "style_name", "") or "").lower() for tag in _heavy)),
                cjk[0] if cjk else None)
            if self.ft is None:  # 无任何 CJK 字体时才退回 generic 拉丁兜底估算
                for n in ("serif", "sans-serif"):
                    try:
                        path = fm.findfont(fm.FontProperties(family=n), fallback_to_default=False)
                    except Exception:
                        path = None
                    if path and os.path.exists(path):
                        try:
                            self.ft = FT2Font(path)
                            break
                        except Exception:
                            continue
        except Exception:
            self.ft = None

    def width_mm(self, text, pt):
        key = (text, round(pt, 2))
        if key in self.cache:
            return self.cache[key]
        if self.ft is not None:
            try:
                self.ft.set_size(pt, 72)
                self.ft.set_text(text, 0)
                px = self.ft.get_width_height()[0] / 64.0
                w = px * 25.4 / 72.0
            except Exception:
                w = self._est(text, pt)
        else:
            w = self._est(text, pt)
        self.cache[key] = w
        return w

    @staticmethod
    def _est(text, pt):
        w = 0.0
        for ch in text:
            w += pt * (1.02 if _is_full(ch) else 0.56)
        return w * 25.4 / 72.0


_BREAKERS = "、，；/与及（）()：: "


def wrap_text_mm(text, max_w_mm, pt, meas):
    """折行且绝不丢字符：分隔符（含"与/和/及"）留在前一段末尾，附字符硬断 + 守恒断言。
    修复终审 Bug1：旧实现用 rstrip/lstrip 把"与"等分隔符吞掉（中央与市级授权→中央/市级授权）。"""
    if not text:
        return [""]
    if meas.width_mm(text, pt) <= max_w_mm:
        return [text]
    # 语义原子切分：标点附于上一段末尾，连词（与/和/及/或/并/而/之）作为下一段开头
    # → “核对事实与程序”断成“核对事实 / 与程序”，符合真人朗读分句，不出现“与”孤字或劈断词。
    TRAIL = "、，；：。，,/（()）()·-"
    LEAD = "与和及或并而之"
    segs, cur = [], ""
    i = 0
    while i < len(text):
        ch = text[i]
        cur += ch
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if ch in TRAIL:
            segs.append(cur); cur = ""
        elif nxt in LEAD:          # 下一个字是连词 → 在此断开，连词归入下一段
            segs.append(cur); cur = ""
        i += 1
    if cur:
        segs.append(cur)
    # 按宽度贪心拼行（整段不拆，保持语义单元完整）
    lines, line = [], ""
    for seg in segs:
        if meas.width_mm(line + seg, pt) <= max_w_mm or not line:
            line += seg
        else:
            lines.append(line)
            line = seg
    if line:
        lines.append(line)
    # 仍超宽的行按“语义友好”硬断：不劈断法律复合词，优先在行政区/机构后缀后断行，再取最宽不溢出
    COMPOUNDS = ("人大常委会", "人民代表大会", "常务委员会", "常委会", "全国人大", "浦东新区",
                 "人民政府", "市政府", "省政府", "法院", "检察院", "公安局", "代表", "过半数", "专门委员会")
    SUFFIX = "区省市场部会院局厅州县"

    def _bad_cut(seg, c):
        # 落在复合词内部视为坏切点
        for w in COMPOUNDS:
            p = seg.find(w)
            if p >= 0 and p < c < p + len(w):
                return True
        return False

    final = []
    for ln in lines:
        while meas.width_mm(ln, pt) > max_w_mm and len(ln) > 1:
            maxfit = len(ln) - 1
            while maxfit > 1 and meas.width_mm(ln[:maxfit], pt) > max_w_mm:
                maxfit -= 1
            # 候选：≤maxfit 中不劈断复合词、且尽量靠近半宽/后缀边界
            lo = max(1, len(ln) // 2 - 3)
            cands = [c for c in range(lo, maxfit + 1) if not _bad_cut(ln, c)]
            if not cands:
                cands = [c for c in range(1, maxfit + 1) if not _bad_cut(ln, c)]
            if not cands:
                cands = [maxfit]
            half = len(ln) / 2.0
            cut = min(cands, key=lambda c: (0 if ln[c - 1] in SUFFIX else 1, abs(c - half)))
            final.append(ln[:cut]); ln = ln[cut:]
        final.append(ln)
    if len(final) >= 2 and len(final[-1]) == 1 and len(final[-2]) >= 3:
        moved = final[-2][-1] + final[-1]
        if meas.width_mm(final[-2][:-1], pt) <= max_w_mm and meas.width_mm(moved, pt) <= max_w_mm:
            final = final[:-2] + [final[-2][:-1], moved]
    # 消除“单字独占行”（如 核对事实/与/程序）：把该行单字与相邻行合并，优先从上一行借 1 字
    for i in range(1, len(final)):
        if len(final[i]) == 1 and len(final[i - 1]) >= 2:
            cand = final[i - 1][-1] + final[i]
            if meas.width_mm(cand, pt) <= max_w_mm and meas.width_mm(final[i - 1][:-1], pt) <= max_w_mm:
                final[i - 1] = final[i - 1][:-1]
                final[i] = cand
    final = [ln for ln in final if ln != ""]
    assert "".join(final) == text, f"折行丢失字符: {text!r} -> {final!r}"
    return final


# —— D. 节点/边视觉常量 ——
NODE_STYLE = {
    "actor":     dict(fc="#FFFFFF", ec="#262626", lw=0.8, ls="solid"),
    "process":   dict(fc="#FFFFFF", ec="#262626", lw=0.8, ls="solid"),
    "norm":      dict(fc="#F1F0EB", ec="#262626", lw=0.85, ls="solid", double=True),
    "decision":  dict(fc="#EFECE6", ec="#1F1F1F", lw=1.0, ls="solid"),
    "output":    dict(fc="#ECEFF2", ec="#262626", lw=0.8, ls="solid"),
    "mechanism": dict(fc="#F4F3EE", ec="#262626", lw=0.8, ls="solid"),
    "external":  dict(fc="#FFFFFF", ec="#666666", lw=0.8, ls=(0, (3.5, 2.0))),
}
EDGE_STYLE = {
    "authorize": dict(color="#1F1F1F", lw=1.9, ls="solid", arrow="-|>"),
    "flow":      dict(color="#262626", lw=0.9, ls="solid", arrow="-|>"),
    "guide":     dict(color="#2E2E2E", lw=0.85, ls=(0, (4, 2)), arrow="-|>"),
    "feedback":  dict(color="#2E2E2E", lw=0.8, ls=(0, (4, 2.2)), arrow="-|>"),
    "link":      dict(color="#2E2E2E", lw=0.8, ls=(0, (5, 3)), arrow="-|>"),
    "file":      dict(color="#2E2E2E", lw=0.8, ls=(0, (1.4, 1.6)), arrow="-|>"),
    "supervise": dict(color="#2E2E2E", lw=0.8, ls="solid", arrow="-|>"),
}
DEFAULT_KIND = "flow"
KIND_CN = {"authorize": "立法授权", "flow": "制定", "guide": "备案·先行先试", "feedback": "退回补正",
           "link": "衔接", "file": "报备/备案", "supervise": "监督"}


def _overpass_bridges(ax, edge_polys, edge_kinds, z=3.05, margin=1.7, half=1.05):
    """局部过桥(Cartography overpass)：只在'实线×虚线'的真十字交点画白底方块,
    z 介于虚芯(2.5)与实芯(3.5)之间→实线连续、虚线被干净断开, 取代已废除的全局 Halo.
    T字/L 共端点交点由 margin 排除(交点须同时落在两段的内部)→ 不再咬断汇流。
    只对 cross>0 的网状治理图生效; sieve/clean/layered 等 cross=0 图零新增元素。"""
    from matplotlib.patches import Rectangle as _Rect
    polys = list(edge_polys.values()) if isinstance(edge_polys, dict) else list(edge_polys)
    kinds = list(edge_kinds.values()) if isinstance(edge_kinds, dict) else list(edge_kinds)
    hsegs, vsegs = [], []
    for pts, kind in zip(polys, kinds):
        solid = EDGE_STYLE.get(kind, EDGE_STYLE[DEFAULT_KIND]).get("ls") == "solid"
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            if abs(y1 - y2) < 0.3:
                hsegs.append((min(x1, x2), max(x1, x2), (y1 + y2) / 2, solid))
            elif abs(x1 - x2) < 0.3:
                vsegs.append((min(y1, y2), max(y1, y2), (x1 + x2) / 2, solid))
    for hx0, hx1, hy, hs in hsegs:
        for vy0, vy1, vx, vs in vsegs:
            if hs == vs:            # 同线型交叉无需桥; 一实一虚才做"实压虚"
                continue
            if hx0 + margin < vx < hx1 - margin and vy0 + margin < hy < vy1 - margin:
                ax.add_patch(_Rect((vx - half, hy - half), 2 * half, 2 * half,
                                   facecolor="white", edgecolor="none", zorder=z))


def draw_grid_framework(plt, mode, sections, nodes, edges, boundaries=(),
                        print_width_mm=150.0, cjk_style="auto"):
    """确定性网格框架图。返回 (fig, ax, node_texts, edge_texts, meta)，兼容 draw_graph。"""
    from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch, Polygon as MPPolygon
    from matplotlib.path import Path
    from matplotlib import patheffects as PE

    boundaries = set(boundaries or ())
    W_mm = float(print_width_mm) if print_width_mm and print_width_mm > 0 else 150.0
    meas = _Measurer(cjk_style)

    sec_ids = list(sections.keys()) if sections else []
    sec_order = {sid: i for i, sid in enumerate(sec_ids)}
    if not sec_ids and nodes:
        # 无分区：单一带
        sec_ids = ["_main"]
        sections = {"_main": ""}
        sec_order = {"_main": 0}
        nodes = {nid: (sec if sec else "_main", *rest) for nid, (sec, *rest) in
                 [(k, v) for k, v in nodes.items()]}

    # 回流轨道
    def _sec_of(nid):
        return sec_order.get(nodes[nid][0], 0) if nid in nodes else 0
    has_back = any(kind == "feedback" or _sec_of(s) > _sec_of(d)
                   for s, d, _l, kind in edges if s in nodes and d in nodes)
    RAIL_W = RAIL_W_ON if has_back else 0.0

    BAND_X0 = MARGIN_X
    BAND_X1 = W_mm - MARGIN_X - RAIL_W
    BAND_W = BAND_X1 - BAND_X0
    CONTENT_X0 = BAND_X0 + TITLE_COL_W
    CONTENT_W = BAND_W - TITLE_COL_W

    # —— 分区内 sub_rank 松弛 + 行分组 ——
    sec_members = {sid: [nid for nid, nd in nodes.items() if nd[0] == sid] for sid in sec_ids}
    sub_rank = {}
    rows_of = {}          # sid -> list[list[nid]]
    for sid, members in sec_members.items():
        sr = {nid: 0 for nid in members}
        for _ in range(len(members)):
            changed = False
            for s, d, _l, k in edges:
                if k == "feedback" or s not in sr or d not in sr or s == d:
                    continue
                # 同级 actor↔actor 不推子行（人大↔常委会、政府↔人大 等）：
                #   保持单行三列，用同层横向短箭连接 提请/衔接，避免把 人民代表大会 位阶降级 + 触发右侧外轨道出画布
                if nodes[s][2] == "actor" and nodes[d][2] == "actor":
                    continue
                if sr[d] < sr[s] + 1:
                    sr[d] = sr[s] + 1
                    changed = True
            if not changed:
                break
        cap = max(len(members) - 1, 0)
        for nid in sr:
            sr[nid] = min(sr[nid], cap)
        sub_rank.update(sr)

    # 根治"跳区入线穿框"：仅当被跨过≥2个分区的前向边指向某节点、且该节点不在第0子行时，才下沉到第0子行。
    # 相邻分区（sd==ss+1）的下行入线由路由(中缝/轨道)绕开即可，不再粗暴打乱本区子行结构（保留决策→是/否的对称分层）。
    node_sec0 = {nid: sec_order.get(nodes[nid][0], 0) for nid in nodes}
    for (s, d, _l, k) in edges:
        if k == "feedback" or s not in nodes or d not in nodes:
            continue
        if node_sec0.get(d, 0) >= node_sec0.get(s, 0) + 2 and sub_rank.get(d, 0) > 0:
            sub_rank[d] = 0
    # 归一后重新分组
    for sid, members in sec_members.items():
        present = [nid for nid in members if nid in sub_rank]
        maxr = max((sub_rank[nid] for nid in present), default=0)
        rows = [[nid for nid in members if sub_rank.get(nid) == r] for r in range(maxr + 1)]
        rows_of[sid] = [r for r in rows if r]

    # —— 节点文字与尺寸（两遍：先算每行 k 与 slot_w，再定 node_w/h）——
    def node_text_lines(nid, tw):
        _sec, label, ntype, nmeta = nodes[nid]
        lines = wrap_text_mm(label, tw, MAIN_PT, meas)
        if isinstance(nmeta, dict) and nmeta.get("expand") and nmeta.get("lines"):
            for item in nmeta["lines"]:
                lines += wrap_text_mm("· " + str(item), tw, MAIN_PT, meas)
        return lines

    # 第一遍：计算各分区各行几何
    band_layout = {}      # sid -> dict(rows=[ (row_h, [ (nid,x,w) ...]) ], band_h)
    pos = {}              # nid -> (x, y, w, h)
    node_sec = {nid: sec_order.get(nodes[nid][0], 0) for nid in nodes}

    # —— 预计算：哪些子行含"带文字标签的左右紧邻同行边"→该行横向间距放宽到 ROW_GAP_WIDE，
    #    让水平箭头与 '提请' 等标签从容居中、不碰边框（Gemini 精确规格 2.3.3）。——
    ROW_GAP_WIDE = 12.0
    _nid_cell = {}
    for sid in sec_ids:
        for ri, row in enumerate(rows_of[sid]):
            for ci, nid in enumerate(row):
                _nid_cell[nid] = (sid, ri, ci)
    _wide_rows = set()
    for (s, d, lab, kind) in edges:
        if not lab or kind == "feedback":
            continue
        cs_, ds_ = _nid_cell.get(s), _nid_cell.get(d)
        if cs_ and ds_ and cs_[0] == ds_[0] and cs_[1] == ds_[1] and abs(cs_[2] - ds_[2]) == 1:
            _wide_rows.add((cs_[0], cs_[1]))

    # 先按内容算每带高度
    for sid in sec_ids:
        rows = rows_of[sid]
        row_spec = []
        band_content_h = 0.0
        for ri, row in enumerate(rows):
            k = len(row)
            inner = CONTENT_W - 2 * PAD_X
            gap_r = ROW_GAP_WIDE if (sid, ri) in _wide_rows else NODE_GAP_X
            slot_w = (inner - gap_r * (k - 1)) / k if k else inner
            cells = []
            row_max_h = 0.0
            for nid in row:
                _sec, label, ntype, nmeta = nodes[nid]
                avail = max(10.0, slot_w - 2 * TEXT_PAD_X)
                if k == 1:
                    nat = meas.width_mm(label, MAIN_PT)
                    node_w = min(slot_w, max(nat + 10.0, 36.0))
                    avail = max(10.0, node_w - 2 * TEXT_PAD_X)
                else:
                    node_w = slot_w
                lines = node_text_lines(nid, avail)
                th = len(lines) * MAIN_PT * LINE_FACTOR * 25.4 / 72.0
                node_h = max(9.0, th + 4.8)
                row_max_h = max(row_max_h, node_h)
                cells.append((nid, node_w, lines, avail))
            row_spec.append((row_max_h, cells, slot_w, gap_r))
            band_content_h += row_max_h
        band_content_h += SUB_ROW_GAP * max(len(rows) - 1, 0)
        # 标题栏高度下限
        title_lines = wrap_text_mm(sections[sid] or "", TITLE_COL_W - 4.0, TITLE_PT, meas) \
            if sections.get(sid) else [""]
        title_h = len(title_lines) * TITLE_PT * LINE_FACTOR * 25.4 / 72.0 + 6.0
        band_h = max(band_content_h + 2 * BAND_PAD_Y, title_h, 22.0)
        band_layout[sid] = (band_h, band_content_h, row_spec, title_lines)

    # 分区数 = sec_ids 顺序
    nsec = len(sec_ids)

    # —— 先算每个节点在带内的"局部坐标"（x 与 y_local 与间隙无关，可先定）——
    def _assign_x():
        _loc = {}
        for _sid in sec_ids:
            _bh, _bch, _rspec, _tl = band_layout[_sid]
            _off = (_bh - _bch) / 2.0
            _ry = _off
            for _ri, (_row_h, _cells, _slot_w, _gap_r) in enumerate(_rspec):
                _cm = {c[0]: c for c in _cells}
                _order = [_n for _n in rows_of[_sid][_ri] if _n in _cm]
                _row_total = _slot_w * len(_order) + _gap_r * (len(_order) - 1)
                _xs = CONTENT_X0 + PAD_X + max(0.0, (CONTENT_W - 2 * PAD_X - _row_total) / 2.0)
                _cxp = _xs
                for _nid in _order:
                    _cw = _cm[_nid][1]
                    _nx = _cxp + (_slot_w - _cw) / 2.0
                    _loc[_nid] = (_nx, _ry, _cw, _row_h)
                    _cxp += _slot_w + _gap_r
                _ry += _row_h + SUB_ROW_GAP
        return _loc

    loc = _assign_x()
    cx_of = {nid: loc[nid][0] + loc[nid][2] / 2.0 for nid in loc}

    # —— 交叉消解（Sugiyama 重心法）：按邻居 x 重心重排行内节点，多轮迭代收敛 ——
    #    仅重排宽度一致的多节点行（node_w=slot_w），单节点行天然不动。
    from collections import defaultdict
    _adj = defaultdict(set)          # nid -> set((neighbor, weight))  weight: 下游子节点=2、上游父=1
    _edge_kind_by = {}               # (s,d) -> kind
    for (_s, _d, _l, _k) in edges:
        if _k == "feedback" or _s not in loc or _d not in loc or _s == _d:
            continue
        _adj[_s].add((_d, 2.0)); _adj[_d].add((_s, 1.0))
        _edge_kind_by[(_s, _d)] = _k

    def _gap_crossings():
        # 只统计同分区间隙内两两前向边的交叉，用于择优保留
        segs = []
        for (_s, _d, _l, _k) in edges:
            if _k == "feedback" or _s not in cx_of or _d not in cx_of:
                continue
            if node_sec.get(_s, 0) != node_sec.get(_d, 0) - 1:
                continue
            segs.append((cx_of[_s], cx_of[_d]))
        c = 0
        for i in range(len(segs)):
            for j in range(i + 1, len(segs)):
                (a1, b1), (a2, b2) = segs[i], segs[j]
                if (a1 - a2) * (b1 - b2) < 0:
                    c += 1
        return c

    for _it in range(4):
        _pre = _gap_crossings()
        _snapshot = {sid: [list(r) for r in rows_of[sid]] for sid in sec_ids}
        _snap_loc, _snap_cx = dict(loc), dict(cx_of)
        for _sid in sec_ids:
            for _ri, _row in enumerate(rows_of[_sid]):
                if len(_row) < 2:
                    continue
                _bary = {}
                for _nid in _row:
                    _wn = [(cx_of[_m], _w) for (_m, _w) in _adj[_nid] if _m in cx_of]
                    if _wn:
                        _num = sum(x * w for x, w in _wn)
                        _den = sum(w for _, w in _wn)
                        _bary[_nid] = _num / _den if _den else cx_of[_nid]
                    else:
                        _bary[_nid] = cx_of[_nid]
                rows_of[_sid][_ri] = sorted(_row, key=lambda n: (_bary[n], _row.index(n)))
        loc = _assign_x()
        cx_of = {nid: loc[nid][0] + loc[nid][2] / 2.0 for nid in loc}
        if _gap_crossings() >= _pre:
            for sid in sec_ids:
                rows_of[sid] = _snapshot[sid]
            loc, cx_of = _snap_loc, _snap_cx
            break

    node_sec = {nid: sec_order.get(nodes[nid][0], 0) for nid in nodes}
    cx_of = {nid: loc[nid][0] + loc[nid][2] / 2.0 for nid in loc}
    col_idx = {}   # nid -> (sid, row_idx, col_idx)，供“同行紧邻直线”判定
    for sid, rows in rows_of.items():
        for ri, row in enumerate(rows):
            for ci, nid in enumerate(row):
                col_idx[nid] = (sid, ri, ci)

    # —— 修复 4：统计每个分区间隙内的"横向总线"数，动态拉高该间隙 ——
    from collections import defaultdict
    gap_buses = defaultdict(list)      # 间隙 g（sec g 与 g+1 之间）→ 需在此拐弯的跨区前向边
    for (s, d, lab, kind) in edges:
        if s not in loc or d not in loc or kind == "feedback":
            continue
        ss, sd = node_sec[s], node_sec[d]
        if sd > ss and abs(cx_of[s] - cx_of[d]) > 2.0:
            gap_buses[ss].append((s, d, lab, kind))
    gap_h = {}
    for g in range(max(nsec - 1, 0)):
        n = len(gap_buses[g])
        # 家族契约: 该层间若无跨层横向总线(双轨纯垂直对齐)→近无缝紧贴(像 sieve_v4);
        # 有总线→保留所需竖直空间, 不回退 semantic/clean 等需折线避让的样例
        gap_h[g] = 1.6 if n == 0 else max(9.5, 5.0 + 4.8 * n)

    # —— 第二遍：按动态间隙纵向堆叠，落全局坐标，记录各带上下沿 ——
    cursor_y = MARGIN_Y
    band_top, band_bottom = [], []
    band_boxes = []
    pos = {}
    for i, sid in enumerate(sec_ids):
        band_h = band_layout[sid][0]
        band_top.append(cursor_y)
        band_bottom.append(cursor_y + band_h)
        band_boxes.append((sid, BAND_X0, cursor_y, BAND_W, band_h))
        for nid in nodes:
            if node_sec[nid] == i:
                lx, ly, lw, lh = loc[nid]
                pos[nid] = (lx, cursor_y + ly, lw, lh)
        if i < nsec - 1:
            cursor_y += band_h + gap_h[i]
        else:
            cursor_y += band_h

    kinds_used = [k for k in EDGE_STYLE if any(e[3] == k for e in edges)]
    legend_h = 6.5 if len(kinds_used) >= 2 else 0.0
    H_mm = cursor_y + MARGIN_Y + legend_h

    fig, ax = plt.subplots(figsize=(W_mm / MM_PER_IN, H_mm / MM_PER_IN))
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    ax.set(xlim=(0, W_mm), ylim=(H_mm, 0))
    ax.axis("off")

    # 画分区带（zorder=0）
    for sid, x0, y0, bw, bh in band_boxes:
        dashed = sid in boundaries
        content_fc = "#FCFCFB" if dashed else "#F8F7F4"
        title_fc = "#F3F2EE" if dashed else "#EFEEE9"
        ec = "#8C8C8C" if dashed else "#D4D2CA"
        ls = (0, (4, 2.2)) if dashed else "solid"
        lw = 0.8 if dashed else 0.6
        # 内容区
        ax.add_patch(Rectangle((CONTENT_X0, y0), BAND_X1 - CONTENT_X0, bh,
                               facecolor=content_fc, edgecolor="none", zorder=0))
        # 标题栏
        ax.add_patch(Rectangle((x0, y0), TITLE_COL_W, bh,
                               facecolor=title_fc, edgecolor="none", zorder=0))
        # 外框（边框在下、连线在上：前景流向线压住背景容器边线，符合印刷层级直觉）
        ax.add_patch(Rectangle((x0, y0), bw, bh, facecolor="none", edgecolor=ec,
                               linewidth=lw, linestyle=ls, zorder=1))
        # 标题栏右分隔线
        ax.plot([CONTENT_X0, CONTENT_X0], [y0, y0 + bh], color="#D4D2CA",
                linewidth=0.5, zorder=1)
        title_lines = wrap_text_mm(sections[sid] or "", TITLE_COL_W - 4.0, TITLE_PT, meas) \
            if sections.get(sid) else [""]
        if title_lines and title_lines != [""]:
            ax.text(x0 + TITLE_COL_W / 2, y0 + bh / 2, "\n".join(title_lines),
                    ha="center", va="center", fontsize=TITLE_PT, color="#222222",
                    fontweight="bold", zorder=7, linespacing=1.2)

    # 画节点（zorder=3.9, 压在边线之上）+ 文字（zorder=5）
    node_texts = []
    box_list = []
    for nid, (x, y, w, h) in pos.items():
        box_list.append((x, y, w, h))
        _sec, label, ntype, nmeta = nodes[nid]
        st = dict(NODE_STYLE.get(ntype, NODE_STYLE["process"]))
        if ntype == "external" or _sec in boundaries:
            st = dict(NODE_STYLE["external"])
        ax.add_patch(FancyBboxPatch((x, y), w, h,
                                    boxstyle="round,pad=0,rounding_size=1.2",
                                    facecolor=st["fc"], edgecolor=st["ec"],
                                    linewidth=st["lw"], linestyle=st["ls"], zorder=3.9))
        if st.get("double"):
            inset = 0.8
            ax.add_patch(FancyBboxPatch((x + inset, y + inset), w - 2 * inset, h - 2 * inset,
                                        boxstyle="round,pad=0,rounding_size=1.0",
                                        facecolor="none", edgecolor="#4A4A4A",
                                        linewidth=0.45, linestyle="solid", zorder=3.9))
        lines = node_text_lines(nid, max(10.0, w - 2 * TEXT_PAD_X))
        t = ax.text(x + w / 2, y + h / 2, "\n".join(lines), ha="center", va="center",
                    fontsize=MAIN_PT, color="#1F1F1F", zorder=5, linespacing=1.18)
        node_texts.append(t)

    # —— E. 连线路由（修复 3+4：总线严格落间隙、垂直穿越走无碰撞中缝、标签分位错位 + 碰撞避让）——
    edge_texts = []
    edge_polys = {}
    edge_kinds = {}   # pts_key -> kind，用于"虚线×实线交叉"专项指标
    edges_drawn = 0
    rail_idx = 0
    placed_labels = []
    pending_labels = []         # 两遍式：先画边、再统一放标签
    drawn_verticals = []        # 已画竖段 (x,y0,y1)，供去冲突
    all_verticals = []          # [(x, ymin, ymax, edge_id)] 全图竖直段（标签避让）
    gap_verticals = defaultdict(list)   # gap -> [(source_id, x)]
    node_boxes_mm = [pos[n] for n in pos]

    def _box_hit(box, boxes, pad=1.2):
        x, y, w, h = box
        for (bx, by, bw, bh) in boxes:
            if not (x + w + pad < bx or bx + bw + pad < x or
                    y + h + pad < by or by + bh + pad < y):
                return True
        return False

    def _clear_descend(x, y_from, y_to, target_nid):
        lo, hi = min(y_from, y_to), max(y_from, y_to)
        for nid, (bx, by, bw, bh) in pos.items():
            if nid == target_nid:
                continue
            if bx - 2.5 <= x <= bx + bw + 2.5 and by < hi and (by + bh) > lo:
                return False
        return True

    def _gutter_x(cx_d, y_from, y_to, target_nid):
        if _clear_descend(cx_d, y_from, y_to, target_nid):
            return cx_d
        cands = [cx_d, cx_d - 6, cx_d + 6, cx_d - 12, cx_d + 12, cx_d - 18, cx_d + 18]
        for nid, (bx, by, bw, bh) in pos.items():
            if nid == target_nid:
                continue
            cands += [bx - 3.5, bx + bw + 3.5, bx - 6.0, bx + bw + 6.0]
        cands += [CONTENT_X0 + 2.0, BAND_X1 - 2.0]
        cands = [c for c in cands if CONTENT_X0 + 1.0 <= c <= BAND_X1 - 1.0]
        for c in sorted(set(cands), key=lambda c: abs(c - cx_d)):
            if _clear_descend(c, y_from, y_to, target_nid):
                return c
        return cx_d

    def _bus_in_gap(g, k, n):
        lo = band_bottom[g] + 3.5
        hi = band_top[g + 1] - 3.5
        if hi <= lo + 0.1:
            return (band_bottom[g] + band_top[g + 1]) / 2.0
        step = min(4.5, (hi - lo) / max(n, 1))
        start = (lo + hi) / 2.0 - (n - 1) * step / 2.0
        return max(min(start + k * step, hi), lo)

    def _label_box(lab, x, y, ha):
        lw = meas.width_mm(lab, EDGE_PT) + 1.5
        lh = EDGE_PT * 1.6 * 25.4 / 72.0
        lx = x - lw / 2 if ha == "center" else (x if ha == "left" else x - lw)
        return (lx, y - lh / 2, lw, lh)

    def _vseg_hit_box(box, eid):
        lx, ly, lw, lh = box
        for (x, y0, y1, e) in all_verticals:
            if e == eid:
                continue
            if (lx - 2.2) <= x <= (lx + lw + 2.2) and y0 <= (ly + lh / 2) <= y1:
                return True
        return False

    def _place_label(lab, points, eid):
        """微调2：水平段标签垂直居中骑线(va=center,y=line)，并避开节点框/已放标签/其它边竖段。"""
        best = None
        for i in range(len(points) - 1):
            (x1, y1), (x2, y2) = points[i], points[i + 1]
            if abs(y1 - y2) < 0.6:
                L = abs(x2 - x1)
                if best is None or L > best[0]:
                    best = (L, min(x1, x2), max(x1, x2), y1)
        if best and best[0] >= 6.0:
            _L, x0, x1, y = best
            is_short = best[0] <= 16.0  # v11 规格2：短箭杆保护，修「提请」贴脸
            dx_dir = points[-1][0] - points[0][0]
            shift = ((1.4 if dx_dir < 0 else -1.4) if dx_dir != 0 else 0.0) if is_short else 0.0
            lw = meas.width_mm(lab, EDGE_PT) + 2.0
            for dy_off in (0.0, -2.8, 2.8, -1.5, 1.5):
                for q in (0.5, 0.26, 0.74, 0.18, 0.82, 0.38, 0.62):
                    lx = x0 + (x1 - x0) * q + shift
                    ly = y + dy_off
                    box = (lx - lw / 2, ly - 1.8, lw, 3.6)
                    if (not _box_hit(box, node_boxes_mm, pad=2.6)
                            and not _box_hit(box, placed_labels, pad=1.0)
                            and not _vseg_hit_box(box, eid)):
                        placed_labels.append(box)
                        return (lx, ly, "center", is_short)
            lx = x0 + (x1 - x0) * 0.5 + shift
            placed_labels.append((lx - lw / 2, y - 1.8, lw, 3.6))
            return (lx, y, "center", is_short)
        # 纯垂直线：标签放竖直段中点，右偏 2.5mm(ha=left)，不骑竖线
        seg = points[len(points) // 2]
        _h = len(points) // 2
        nxt = points[_h + 1] if _h + 1 < len(points) else points[-1]
        vx = seg[0]
        my = (seg[1] + nxt[1]) / 2 if nxt[1] != seg[1] else (points[0][1] + points[-1][1]) / 2
        for off, ha in ((2.5, "left"), (3.5, "left"), (-2.5, "right"), (-3.5, "right")):
            lx = vx + off
            box = _label_box(lab, lx, my, ha)
            if not _box_hit(box, node_boxes_mm) and not _box_hit(box, placed_labels):
                placed_labels.append(box)
                return (lx, my, ha)
        box = _label_box(lab, vx + 2.5, my, "left")
        placed_labels.append(box)
        return (vx + 2.5, my, "left")

    def add_edge(pts, kind, lab, eid="", rail_vx=None, label_pts=None):
        nonlocal edges_drawn
        clean = [pts[0]]
        for p in pts[1:]:
            if abs(p[0] - clean[-1][0]) > 1e-4 or abs(p[1] - clean[-1][1]) > 1e-4:
                clean.append(p)
        pts = clean
        est = EDGE_STYLE.get(kind, EDGE_STYLE[DEFAULT_KIND])
        shape = Path(pts, [Path.MOVETO] + [Path.LINETO] * (len(pts) - 1))
        arr = FancyArrowPatch(path=shape, arrowstyle=est["arrow"], mutation_scale=8,
                              linewidth=est["lw"], color=est["color"],
                              linestyle=est["ls"],
                              zorder=2.5 + edges_drawn * 0.001 + (1.0 if est["ls"] == "solid" else 0.0),
                              shrinkA=0, shrinkB=-0.5)
        arr.set_path_effects([PE.Normal()])
        ax.add_patch(arr)
        edges_drawn += 1
        edge_polys[tuple(tuple(p) for p in pts)] = pts
        edge_kinds[tuple(tuple(p) for p in pts)] = kind
        # 收集竖直段（|x1-x2|<0.6 且 |y2-y1|>1.0），供两遍式标签避让
        for i in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[i], pts[i + 1]
            if abs(x1 - x2) < 0.6 and abs(y2 - y1) > 1.0:
                all_verticals.append((x1, min(y1, y2), max(y1, y2), eid))
        if lab:
            if rail_vx is not None:
                # Gemini R3-A：回流轨道标签改“单列竖排”，水平中心严格对齐轨道竖线，
                # 只用白描边打断回流虚线本身，绝不骑压泳道右竖边框（旧横排 4 字的白垫
                # 会咬断“立法形式”泳道右边框），且竖排宽度≈单字宽，天然不会越出右画布触发
                # render 端 beyond_canvas 回缩。竖直块中心取回流段中点，越界则夹回画布。
                my = (pts[0][1] + pts[-1][1]) / 2.0
                ch_w = max(meas.width_mm(c, EDGE_PT) for c in lab) + 1.6
                line_h = EDGE_PT * LINE_FACTOR * 25.4 / 72.0
                blk_h = len(lab) * line_h + 1.8   # P2: 竖排白垫上下各 +0.9mm 呼吸感
                cyy = max(MARGIN_Y + blk_h / 2.0 + 0.6,
                          min(my, H_mm - MARGIN_Y - blk_h / 2.0 - 0.6))
                box = (rail_vx - ch_w / 2.0, cyy - blk_h / 2.0, ch_w, blk_h)
                placed_labels.append(box)
                lt = ax.text(rail_vx, cyy, "\n".join(lab), ha="center", va="center",
                             fontsize=EDGE_PT, color="#333333", zorder=6, linespacing=1.0)
                lt.set_path_effects([PE.withStroke(linewidth=4.4, foreground="white")])
                edge_texts.append(lt)
            else:
                pending_labels.append((lab, label_pts if label_pts else pts, eid))

    def _emit_rail_label(lab, lx, ly, ha):
        lt = ax.text(lx, ly, lab, ha=ha, va="center", fontsize=EDGE_PT,
                     color="#333333", zorder=6)
        lt.set_path_effects([PE.withStroke(linewidth=3.4, foreground="white")])
        edge_texts.append(lt)

    # —— 分区前向边按"纯垂直 / 带折弯"两趟布线（微调1），同目标共线（微调3）——
    # —— 分类：回流 / 同层横向 / 正向（跨区 或 同区跨子行）——
    back_edges, same_edges, fwd_edges = [], [], []
    for (s, d, lab, kind) in edges:
        if s not in pos or d not in pos:
            continue
        ss, sd = node_sec[s], node_sec[d]
        sub_s, sub_d = sub_rank.get(s, 0), sub_rank.get(d, 0)
        if kind == "feedback" or sd < ss or (sd == ss and sub_d < sub_s):
            back_edges.append((s, d, lab, kind))
        elif sd == ss and sub_d == sub_s:
            same_edges.append((s, d, lab, kind))
        else:
            fwd_edges.append((s, d, lab, kind))

    # —— 微调1：同节点多边端口对称分离（根治“视觉焊死/假箭头/梯子”）——
    out_fwd, in_fwd = defaultdict(list), defaultdict(list)
    _out_kind = {}
    for (s, d, lab, kind) in fwd_edges:
        out_fwd[s].append(d); in_fwd[d].append(s)
        _out_kind.setdefault(s, []).append((d, kind))   # 区分同源不同关系，避免不同 kind 共用主干致"半途变线型"
    # 可归并判定：仅当某目标的全部前向入边来自同一(分区,子行)的并列兄弟(如 备案/报备、人大+常委会→决策)
    # 才把入点collapse到顶边中心形成托举汇流；否则保持端口分离（避免非同组边共用箭头/重影）。
    _collapsible = {}
    for d, ss_ in in_fwd.items():
        _ss = list(dict.fromkeys(ss_))
        _grps = set((node_sec.get(s, 0), sub_rank.get(s, 0)) for s in _ss)
        _kd = set(k for (s, dd, _l, k) in fwd_edges if dd == d)
        _collapsible[d] = (len(_ss) > 1 and len(_grps) == 1 and len(_kd) == 1)
    # 可归并汇流且各入边标签完全相同（如 人大+常委会→经济特区法规 都是“制定”）→ 标签只在一条主干上标一次，去重
    _merge_dups = set()
    for _d, _ss in in_fwd.items():
        if _collapsible.get(_d):
            _labs = [l for (s, dd, l, k) in fwd_edges if dd == _d and l]
            if len(_labs) > 1 and len(set(_labs)) == 1:
                _merge_dups.add((_d, _labs[0]))
    _merge_emitted = set()
    exit_x, enter_x = {}, {}
    for s, ds in out_fwd.items():
        dsu = sorted(set(ds), key=lambda dd: cx_of[dd]); sw = pos[s][2]; cs = cx_of[s]; m = len(dsu)
        step = min(10.0, (sw - 14.0) / (m - 1)) if m > 1 else 0.0
        for i, dd in enumerate(dsu):
            ox = (cs + (i - (m - 1) / 2.0) * step) if m > 1 else cs
            exit_x[(s, dd)] = min(max(ox, pos[s][0] + 5.0), pos[s][0] + sw - 5.0)
    for dd, ss_ in in_fwd.items():
        ssu = sorted(set(ss_), key=lambda s: cx_of[s]); dw = pos[dd][2]; cd = cx_of[dd]; m = len(ssu)
        step = min(10.0, (dw - 14.0) / (m - 1)) if m > 1 else 0.0
        for i, s in enumerate(ssu):
            ix = (cd + (i - (m - 1) / 2.0) * step) if m > 1 else cd
            enter_x[(s, dd)] = min(max(ix, pos[dd][0] + 5.0), pos[dd][0] + dw - 5.0)
    # 全局端口防焊：每个间隙内所有跨列边的入点，与其它边的出点/入点至少错开 6mm
    gap_exits = defaultdict(list)
    for (s, d, lab, kind) in fwd_edges:
        if node_sec[d] > node_sec[s]:
            gap_exits[node_sec[s]].append((s, d))
    for g, pairs in gap_exits.items():
        exit_map = {(a, b): exit_x[(a, b)] for (a, b) in pairs}
        for (s, d) in pairs:
            if abs(cx_of[s] - cx_of[d]) < 2.0:
                continue
            dx, dy, dw, dh = pos[d]
            forbidden = [x for (a, b), x in exit_map.items() if (a, b) != (s, d)]
            forbidden += [enter_x[(a, b)] for (a, b) in pairs if (a, b) != (s, d) and b == d]
            cur = enter_x[(s, d)]
            if any(abs(cur - fx) < 6.0 for fx in forbidden):
                direction = 1.0 if cx_of[s] > cx_of[d] else -1.0
                # 多入边目标：充分散布；单入边目标：仅小幅偏移，尽量贴近框顶中心（修箭头偏左）
                offs = (9.0, 12.0, 15.0) if len(in_fwd[d]) > 1 else (4.0, 6.0)
                cands = [cur + direction * off for off in offs]
                cands += [cur - direction * offs[0]]
                cands = [min(max(c, dx + 5.0), dx + dw - 5.0) for c in cands]
                best = next((c for c in cands if all(abs(c - fx) >= 6.0 for fx in forbidden)),
                            max(cands, key=lambda c: min((abs(c - fx) for fx in forbidden), default=99.0)))
                enter_x[(s, d)] = best

    # —— v9 规格2.1：近垂直跨区边强制拉直（根治 授权/制定 的微 Z 短折弯）——
    # 端口分离与全局防冲突之后、画边之前：若源框与目标框存在安全水平重叠区，
    # 且其原出/入端口本就接近（≤14mm），则在重叠区内按 1mm 步长挑一个与其它
    # 端口≥6mm、且从源框底垂直下探到目标框顶全程无碰撞的通道 x，令出=入=x →
    # 画边循环走 2 点纯垂直直线，标签自动落到竖线中点右侧，不再挤在短折弯里。
    for (s, d, lab, kind) in fwd_edges:
        if s not in pos or d not in pos or node_sec[d] <= node_sec[s]:
            continue
        if (s, d) not in exit_x or (s, d) not in enter_x:
            continue
        sx, sy, sw, sh = pos[s]
        dx, dy, dw, dh = pos[d]
        ov_l = max(sx + 6.0, dx + 6.0)
        ov_r = min(sx + sw - 6.0, dx + dw - 6.0)
        ex0, tx0 = exit_x[(s, d)], enter_x[(s, d)]
        if (ov_r - ov_l) < 4.0 or abs(ex0 - tx0) > 14.0:
            continue
        others = [v for (a, b), v in exit_x.items() if (a, b) != (s, d)]
        others += [v for (a, b), v in enter_x.items() if (a, b) != (s, d)]
        mid = (ex0 + tx0) / 2.0
        best_x = None
        best_d = None
        x = int(ov_l)
        if float(x) < ov_l:
            x += 1
        while float(x) <= ov_r:
            xf = float(x)
            if all(abs(xf - ox) >= 6.0 for ox in others) and _clear_descend(xf, sy + sh, dy, d):
                ddx = abs(xf - mid)
                if best_d is None or ddx < best_d:
                    best_x, best_d = xf, ddx
            x += 1
        if best_x is not None:
            exit_x[(s, d)] = best_x
            enter_x[(s, d)] = best_x

    # —— 微调3：间隙总线排序（右→左在上、左→右在下）+ 同目标共享中线 ——
    cross = [e for e in fwd_edges if node_sec[e[1]] > node_sec[e[0]]]
    bus_y_of = {}
    gap_groups = defaultdict(list)
    for e in cross:
        gap_groups[node_sec[e[0]]].append(e)
    from collections import Counter
    for g, lst in gap_groups.items():
        # 分组：可归并(同组同kind，如备案/报备、人大+常委会→决策)按目标归组→等高托举汇流；
        #      非同组的同目标多入边(不同kind)按 (源→目标) 各自成组→bus 上下错层，杜绝横梁共线焊死。
        tg_in = Counter(e[1] for e in lst)
        src_out = Counter(e[0] for e in lst)   # 本间隙内每个源的跨区出边数（分叉度）
        groups = defaultdict(list)
        for e in lst:
            _s, _d = e[0], e[1]
            if tg_in[_d] > 1 and _collapsible.get(_d):
                key = ("join", _d, sub_rank.get(_d, 0))
            elif src_out[_s] > 1:
                # 同源、同 kind、目标同分区同子行 → 共享一条等高总线，从源中心单主干下探再对称
                # 左右分叉。加入 kind 维度：不同关系(如指导vs衔接)绝不共用主干，杜绝"一根母线半途变线型"。
                key = ("fork", _s, node_sec[_d], sub_rank.get(_d, 0), e[3])
            else:
                key = ("solo", _s, _d)
            groups[key].append(e)
        glist = list(groups.items())
        glist.sort(key=lambda kv: 0 if cx_of[kv[1][0][0]] > cx_of[kv[1][0][1]] else 1)
        for gi, (_key, es) in enumerate(glist):
            bus = _bus_in_gap(g, gi, max(len(glist), 1))
            for e in es:
                bus_y_of[(e[0], e[1])] = bus

    def _draw_forward(s, d, lab, kind):
        nonlocal rail_idx
        ss, sd = node_sec[s], node_sec[d]
        sx, sy, sw, sh = pos[s]; dx, dy, dw, dh = pos[d]
        ex, tx = exit_x[(s, d)], enter_x[(s, d)]
        eid = "%s>%s" % (s, d)
        if lab and (d, lab) in _merge_dups:
            if (d, lab) in _merge_emitted:
                lab = None
                _trunk_lp = None
            else:
                _merge_emitted.add((d, lab))
                _bus = bus_y_of.get((s, d))
                if _bus is None:
                    _bus = (sy + sh + dy) / 2.0
                # 标签嵌在汇流横梁右侧半段正中（trunk→最右源 的水平横梁），白垫打断横线，与 创设/备案 同款，
                # 既不骑拐角、不压泳道顶边框、也不遮中心竖干。
                _rs = max([cx_of[s2] for s2 in in_fwd.get(d, []) if s2 in cx_of] + [cx_of[d]])
                _ax0, _ax1 = (cx_of[d], _rs) if _rs > cx_of[d] + 6 else (cx_of[d] - 6, cx_of[d])
                _trunk_lp = [(_ax0, _bus), (_ax1, _bus)]
        else:
            _trunk_lp = None
        # 分叉：同源多条正向出边 → 单条主干从源中心下探再左右分（决策“一条线再分开左右两边”）
        if len([x for x in _out_kind.get(s, []) if x[1] == kind]) > 1:
            ex = cx_of[s]
        # 汇流：同目标多入边且属并列兄弟(同组) → 并列等高、并到目标顶中心（备案/报备 托举）；
        #      非同组多入边 → 保持端口分离（enter_x 已散布，不强制中心，避免共用箭头/重影）
        if len(in_fwd.get(d, [])) > 1 and _collapsible.get(d):
            tx = cx_of[d]
        # A2：源框水平覆盖目标中心、单入边、垂直通路清 → 按 target.center_x 纯垂直正中入箭（修 指导 偏心）
        if (len(in_fwd.get(d, [])) <= 1 and sx + 3.0 <= cx_of[d] <= sx + sw - 3.0
                and _clear_descend(cx_of[d], sy + sh, dy, d)):
            add_edge([(cx_of[d], sy + sh), (cx_of[d], dy)], kind, lab, eid=eid)
            return
        # A2b：非同组多入边目标，源中心落在目标顶边跨度内且垂直通路清 → 按源中心纯垂直直落
        #       （政府底边正中出线直落管理措施，端口天然与“否”拉开，避免共用箭头/偏心出线）
        if (len(in_fwd.get(d, [])) > 1 and not _collapsible.get(d)
                and dx + 3.0 <= cx_of[s] <= dx + dw - 3.0
                and _clear_descend(cx_of[s], sy + sh, dy, d)):
            add_edge([(cx_of[s], sy + sh), (cx_of[s], dy)], kind, lab, eid=eid)
            return
        # 同列近似居中且通路清：强制中轴垂直直连（修 layered 竖箭偏左 + pdpcc→dec 3mm 微Z弯）
        if (abs(cx_of[s] - cx_of[d]) < 2.5
                and _clear_descend(cx_of[d], sy + sh, dy, d)):
            add_edge([(cx_of[s], sy + sh), (cx_of[d], dy)], kind, lab, eid=eid)
            return
        by = bus_y_of.get((s, d))
        if by is None:
            lo, hi = sy + sh + 2.0, dy - 2.0
            by = (lo + hi) / 2 if hi > lo else (sy + sh + dy) / 2
        _rail = None
        if not _clear_descend(tx, by, dy, d):
            tx = _gutter_x(tx, by, dy, d)
        top_clear = _clear_descend(tx, by, dy, d)
        if top_clear:
            if abs(ex - tx) < 0.6 and _clear_descend(ex, sy + sh, dy, d):
                pts = [(ex, sy + sh), (tx, dy)]
            else:
                pts = [(ex, sy + sh), (ex, by), (tx, by), (tx, dy)]
        else:
            # 顶边被同列叠节点挡住：走无碰撞中缝列下探，再贴目标顶水平折入
            gx = _gutter_x(cx_of[d], by, dy, d)
            if _clear_descend(gx, by, dy, d):
                jog = max(dy - 1.6, by + 2.0)
                pts = [(ex, sy + sh), (ex, by), (gx, by), (gx, jog), (cx_of[d], jog), (cx_of[d], dy)]
            else:
                # 仍无解：右侧回流轨道兜底（绝不穿框）
                rx = min(BAND_X1 + 3.5 + rail_idx * 2.2, W_mm - 2.2)
                rail_idx += 1
                sp = (sx + sw, sy + sh / 2); tp = (dx + dw, dy + dh / 2)
                pts = [sp, (rx, sp[1]), (rx, tp[1]), tp]
                _rail = rx
        add_edge(pts, kind, lab, eid=eid, rail_vx=_rail, label_pts=_trunk_lp)
        for i in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[i], pts[i + 1]
            if abs(x1 - x2) < 0.6 and abs(y2 - y1) > 1.0:
                drawn_verticals.append((x1, min(y1, y2), max(y1, y2)))

    # （正向边绘制移到回流/同层边之后，使主流程实线压在最上层、回流虚线在交点处自然断口避让）

    # 回流 / 同层横向
    for (s, d, lab, kind) in back_edges:
        sx, sy, sw, sh = pos[s]; dx, dy, dw, dh = pos[d]
        sd = node_sec[d]
        # 是否该行最右节点：存在右侧遮挡框则必须走间隙槽从底边入，绝不沿行中线横穿
        right_blocker = any(pos[n][0] > dx + dw and node_sec[n] == sd
                            for n in pos if n != d)
        if sd + 1 < nsec:
            lane_y = band_bottom[sd] + 0.35 * (band_top[sd + 1] - band_bottom[sd])
        elif sd - 1 >= 0:
            lane_y = band_top[sd] - 0.35 * (band_top[sd] - band_bottom[sd - 1])
        else:
            lane_y = band_top[sd] - 2.0
        outs = [exit_x[(d, o)] for o in out_fwd.get(d, []) if (d, o) in exit_x]
        right_anchor = (max(outs) + 6.0) if outs else (dx + dw * 0.72)
        _fb_enter = min(max(right_anchor, dx + dw - 7.0), dx + dw - 4.5)
        _fb_enter = min(max(_fb_enter, dx + 5.0), dx + dw - 4.0)
        rx = min(BAND_X1 + 3.5 + rail_idx * 2.2, W_mm - 2.2)
        rail_idx += 1
        sp = (sx + sw, sy + sh / 2)
        if right_blocker:
            pts = [sp, (rx, sy + sh / 2), (rx, lane_y), (_fb_enter, lane_y), (_fb_enter, dy + dh)]
        else:
            pts = [sp, (rx, sy + sh / 2), (rx, dy + dh / 2), (dx + dw, dy + dh / 2)]
        add_edge(pts, kind, lab, eid="%s>%s" % (s, d), rail_vx=rx)
    for (s, d, lab, kind) in same_edges:
        sx, sy, sw, sh = pos[s]; dx, dy, dw, dh = pos[d]
        cs_, ds_ = col_idx.get(s), col_idx.get(d)
        adjacent = bool(cs_ and ds_ and cs_[0] == ds_[0] and cs_[1] == ds_[1]
                        and abs(cs_[2] - ds_[2]) == 1)
        sp = (sx + sw, sy + sh / 2); tp = (dx, dy + dh / 2)
        if dx < sx:
            sp, tp = (sx, sy + sh / 2), (dx + dw, dy + dh / 2)
        if adjacent or abs(sp[0] - tp[0]) < 0.8:
            # 同行紧邻：干净水平直箭头（侧边中点→侧边中点），不再画顶部小钩
            add_edge([sp, tp], kind, lab, eid="%s>%s" % (s, d))
        else:
            my = sy - 2.5
            add_edge([sp, (sp[0], my), (tp[0], my), tp], kind, lab, eid="%s>%s" % (s, d))

    # —— 正向边最后绘制：主流程实线压在回流虚线之上，二者正交交叉处由实线白晕断虚线（过桥一致性）——
    for (s, d, lab, kind) in sorted(fwd_edges, key=lambda e: 0 if abs(cx_of[e[0]] - cx_of[e[1]]) < 2.0 else 1):
        _draw_forward(s, d, lab, kind)

    # —— 微调2：第二遍统一放标签（此时 all_verticals 完整，可避让所有竖段）——
    def _bg_color_at(y):
        # 边标签描边色 = 所在分区带底色，消除跨带纯白光晕
        for sid, _x0, y0, _bw, bh in band_boxes:
            if y0 <= y <= y0 + bh:
                return "#FCFCFB" if sid in boundaries else "#F8F7F4"
        return "white"

    for (lab, pts, eid) in pending_labels:
        r = _place_label(lab, pts, eid)
        lx, ly, ha = r[0], r[1], r[2]
        is_short = r[3] if len(r) >= 4 else False  # v11 规格2：短段描边收窄 2.0
        lt = ax.text(lx, ly, lab, ha=ha, va="center", fontsize=EDGE_PT, color="#333333", zorder=6)
        if ha == "center":   # 仅骑线标签需白描边断开自身线段; 竖线旁 off-line 标签不加(避免米色底白补丁)
            lt.set_path_effects([PE.withStroke(linewidth=2.0 if is_short else 3.4,
                                              foreground=_bg_color_at(ly))])
        edge_texts.append(lt)

    # 底部极简图例
    if legend_h:
        ly = H_mm - legend_h / 2
        import collections
        items = [k for k in ("authorize", "flow", "guide", "feedback", "link", "file", "supervise")
                 if k in kinds_used]
        # v0.9.5 图例紧凑居中：按真实毫米字宽排布（旧估算 len*MAIN_PT 把"磅"当
        # "毫米每字"，高估≈2.8× → 末项"报备/备案"被顶出右边界裁没，且越界文字
        # 触发 render 端 beyond_canvas 把整图回缩到 ~117mm/6.11pt）。
        _marker = 11.0      # 线段(0→9) + 箭头(→11) 占用宽
        _text_gap = 2.0     # 箭头尾到文字起点的间隙
        tw = {k: meas.width_mm(KIND_CN.get(k, k), EDGE_PT) for k in items}
        n_it = len(items)
        block_w = sum(_marker + _text_gap + tw[k] for k in items)
        avail = W_mm - 2 * MARGIN_X
        gap = (avail - block_w) / max(n_it - 1, 1)
        gap = max(2.5, min(gap, 9.0))
        total_w = block_w + gap * max(n_it - 1, 0)
        x = max(MARGIN_X, (W_mm - total_w) / 2)
        for k in items:
            est = EDGE_STYLE[k]
            _tip = x + _marker
            _hl, _hw = 2.4, 1.0  # 箭头长/半宽(mm)
            _ln = ax.plot([x, _tip - _hl * 0.85], [ly, ly], color=est["color"], linewidth=est["lw"],
                          linestyle=est["ls"], zorder=6)[0]
            _ln.set_solid_capstyle("butt")
            if hasattr(_ln, "set_dash_capstyle"):
                _ln.set_dash_capstyle("butt")
            _tri = MPPolygon([(_tip, ly), (_tip - _hl, ly + _hw), (_tip - _hl, ly - _hw)],
                             closed=True, facecolor=est["color"], edgecolor="none",
                             linewidth=0, zorder=6)
            ax.add_patch(_tri)
            t = ax.text(x + _marker + _text_gap, ly, KIND_CN.get(k, k), ha="left", va="center",
                        fontsize=EDGE_PT, color="#333333", zorder=6)
            x += _marker + _text_gap + tw[k] + gap
        # 图例文字不纳入 node_texts/edge_texts 的重叠检测主集，但已绘制

    meta = {
        "engine": "grid",
        "canvas_in": [round(W_mm / MM_PER_IN, 2), round(H_mm / MM_PER_IN, 2)],
        "canvas_mm": [round(W_mm, 1), round(H_mm, 1)],
        "aspect_ratio": round(W_mm / max(H_mm, 1e-6), 2),
        "boxes": {nid: [round(v[0], 2), round(v[1], 2), round(v[2], 2), round(v[3], 2)]
                  for nid, v in pos.items()},
        "box_list": box_list,
        "edges_drawn": edges_drawn,
        "edge_crossings": _count_crossings(edge_polys.values()),
        "dash_solid_crossings": _count_dash_solid(edge_polys, edge_kinds),
        "archetype": _detect_arch(mode, sec_ids, nodes),
        "dangling_endpoints": _count_dangling(pos, edge_polys),
    }
    if os.environ.get("GRID_DEBUG"):
        import sys as _s
        _s.stderr.write("== rows_of ==\n")
        for _sid in sec_ids:
            _s.stderr.write("  %s: %s\n" % (_sid, rows_of[_sid]))
        _s.stderr.write("== pos (x,y,w,h;cx) ==\n")
        for _nid in nodes:
            _x, _y, _w, _h = pos[_nid]
            _s.stderr.write("  %-7s x=%5.1f y=%5.1f w=%5.1f h=%5.1f cx=%5.1f bot=%5.1f\n"
                            % (_nid, _x, _y, _w, _h, _x + _w / 2, _y + _h))
        _s.stderr.write("== edge pts ==\n")
        for _k, _p in edge_polys.items():
            _s.stderr.write("  [%s] %s\n" % (edge_kinds.get(_k, "?"),
                        " -> ".join("(%.1f,%.1f)" % (a, b) for a, b in _p)))
    _overpass_bridges(ax, edge_polys, edge_kinds)
    return fig, ax, node_texts, edge_texts, meta


def draw_grid_sieve(plt, mode, sections, nodes, edges, boundaries=(), print_width_mm=150.0, cjk_style="auto"):
    """decision-sieve 漏斗布局（契约 §1/§3）：中轴等宽审查卡片垂直递进 + 右侧淘汰汇流总线 + 底部通过终态。
    仅当拓扑路由判定为 decision-sieve 时启用；返回与 draw_grid_framework 兼容的 5 元组。"""
    from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch
    from matplotlib.path import Path as MPath
    import matplotlib.patheffects as PE
    meas = _Measurer(cjk_style)
    W_mm = float(print_width_mm) if print_width_mm and print_width_mm > 0 else 150.0
    sec_ids = list(sections.keys())
    BAND_X0, BAND_X1 = MARGIN_X, W_mm - MARGIN_X
    CONTENT_X0 = BAND_X0 + TITLE_COL_W
    CONTENT_W = BAND_X1 - CONTENT_X0
    spine_id, extras = {}, []
    for sid in sec_ids:
        cands = [n for n, v in nodes.items() if v[0] == sid]
        cands.sort(key=lambda n: 0 if nodes[n][2] == "decision" else 1)
        spine_id[sid] = cands[0] if cands else None
        extras += cands[1:]
    SPINE_W = min(CONTENT_W * 0.46, 54.0)
    BUS_W = min(CONTENT_W * 0.30, 40.0)
    NODE_H = 13.0
    row_h = NODE_H + 12.0
    spine_cx = CONTENT_X0 + CONTENT_W * 0.33
    bus_cx = CONTENT_X0 + CONTENT_W * 0.80
    band_boxes, pos = [], {}
    y = MARGIN_Y
    for sid in sec_ids:
        band_boxes.append((sid, BAND_X0, y, BAND_X1 - BAND_X0, row_h))
        s = spine_id.get(sid)
        if s and s in nodes:
            pos[s] = (spine_cx - SPINE_W / 2.0, y + (row_h - NODE_H) / 2.0, SPINE_W, NODE_H)
        for n in extras:
            if nodes[n][0] == sid:
                pos[n] = (bus_cx - BUS_W / 2.0, y + (row_h - NODE_H) / 2.0, BUS_W, NODE_H)
        y += row_h
    H_mm = y + MARGIN_Y
    fig, ax = plt.subplots(figsize=(W_mm / MM_PER_IN, H_mm / MM_PER_IN))
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    ax.set(xlim=(0, W_mm), ylim=(H_mm, 0))
    ax.axis("off")
    for sid, x0, y0, bw, bh in band_boxes:
        ax.add_patch(Rectangle((x0, y0), bw, bh, facecolor="#F8F7F4", edgecolor="#D4D2CA", linewidth=0.6, zorder=0))
        ax.add_patch(Rectangle((x0, y0), TITLE_COL_W, bh, facecolor="#EFEEE9", edgecolor="none", zorder=0))
        ax.plot([CONTENT_X0, CONTENT_X0], [y0, y0 + bh], color="#D4D2CA", linewidth=0.5, zorder=1)
        tl = wrap_text_mm(sections.get(sid, "") or "", TITLE_COL_W - 4.0, TITLE_PT, meas)
        if tl and tl != [""]:
            ax.text(x0 + TITLE_COL_W / 2, y0 + bh / 2, "\n".join(tl), ha="center", va="center",
                    fontsize=TITLE_PT, color="#222222", fontweight="bold", zorder=7, linespacing=1.2)

    def node_lines(nid, tw):
        _sec, label, ntype, nmeta = nodes[nid]
        lines = wrap_text_mm(label, tw, MAIN_PT, meas)
        if isinstance(nmeta, dict) and nmeta.get("expand") and nmeta.get("lines"):
            for it in nmeta["lines"]:
                lines += wrap_text_mm("· " + str(it), tw, MAIN_PT, meas)
        return lines
    node_texts = []
    for nid, (x, ny, w, h) in pos.items():
        _sec, label, ntype, nmeta = nodes[nid]
        term = ntype in ("output", "terminal")
        st = dict(NODE_STYLE.get("terminal", NODE_STYLE["output"]) if ntype == "terminal"
                  else NODE_STYLE.get(ntype, NODE_STYLE["process"]))
        ax.add_patch(FancyBboxPatch((x, ny), w, h,
                                    boxstyle="round,pad=0,rounding_size=" + ("2.6" if term else "1.2"),
                                    facecolor=st["fc"], edgecolor=st["ec"], linewidth=st["lw"],
                                    linestyle=st["ls"], zorder=3.9))
        if st.get("double"):
            ax.add_patch(FancyBboxPatch((x + 0.8, ny + 0.8), w - 1.6, h - 1.6,
                                        boxstyle="round,pad=0,rounding_size=1.0",
                                        facecolor="none", edgecolor="#4A4A4A", linewidth=0.45, zorder=3.9))
        node_texts.append(ax.text(x + w / 2, ny + h / 2, "\n".join(node_lines(nid, max(10.0, w - 2 * TEXT_PAD_X))),
                                  ha="center", va="center", fontsize=MAIN_PT, color="#1F1F1F",
                                  zorder=5, linespacing=1.18))

    edge_texts, edge_polys, edge_kinds = [], {}, {}
    spine_order = [spine_id[s] for s in sec_ids if spine_id.get(s)]
    spine_rank = {n: i for i, n in enumerate(spine_order)}

    def _add(pts, kind):
        est = EDGE_STYLE.get(kind, EDGE_STYLE[DEFAULT_KIND])
        sh = [pts[0]]
        for p in pts[1:]:
            if abs(p[0] - sh[-1][0]) > 1e-4 or abs(p[1] - sh[-1][1]) > 1e-4:
                sh.append(p)
        arr = FancyArrowPatch(path=MPath(sh, [MPath.MOVETO] + [MPath.LINETO] * (len(sh) - 1)),
                              arrowstyle=est["arrow"], mutation_scale=8, linewidth=est["lw"],
                              color=est["color"], linestyle=est["ls"],
                              zorder=2.5 + (1.0 if est["ls"] == "solid" else 0.0), shrinkA=0, shrinkB=-0.5)
        arr.set_path_effects([PE.Normal()])
        ax.add_patch(arr)
        key = tuple(tuple(p) for p in sh)
        edge_polys[key] = sh
        edge_kinds[key] = kind
        return sh

    for (s, d, lab, kind) in edges:
        if s not in pos or d not in pos:
            continue
        sx, sy, sw, sh_ = pos[s]
        dx, dy, dw, dh = pos[d]
        s_rank, d_rank = spine_rank.get(s), spine_rank.get(d)
        if s_rank is not None and d_rank == s_rank + 1 and abs((sx + sw / 2) - (dx + dw / 2)) < 1.5:
            x0 = sx + sw / 2.0
            pts = _add([(x0, sy + sh_), (x0, dy)], kind)
            if lab:
                edge_texts.append(ax.text(x0 + 1.6, (sy + sh_ + dy) / 2.0, lab, ha="left", va="center",
                                          fontsize=EDGE_PT, color="#1F1F1F", zorder=6))
        else:
            x0, y0 = sx + sw, sy + sh_ / 2.0
            xT, yT = dx + dw / 2.0, dy
            pts = _add([(x0, y0), (bus_cx, y0), (bus_cx, yT - 1.2), (xT, yT - 1.2), (xT, yT)], kind)
            if lab:
                edge_texts.append(ax.text((x0 + bus_cx) / 2.0, y0 - 1.4, lab, ha="center", va="bottom",
                                          fontsize=EDGE_PT, color="#1F1F1F", zorder=6))

    box_list = list(pos.values())
    meta = {
        "engine": "grid",
        "archetype": "decision-sieve",
        "canvas_in": [round(W_mm / MM_PER_IN, 2), round(H_mm / MM_PER_IN, 2)],
        "canvas_mm": [round(W_mm, 1), round(H_mm, 1)],
        "aspect_ratio": round(W_mm / max(H_mm, 1e-6), 2),
        "boxes": {nid: [round(v[0], 2), round(v[1], 2), round(v[2], 2), round(v[3], 2)] for nid, v in pos.items()},
        "box_list": box_list,
        "edges_drawn": len(edge_polys),
        "edge_crossings": _count_crossings(edge_polys.values()),
        "dash_solid_crossings": _count_dash_solid(edge_polys, edge_kinds),
        "dangling_endpoints": _count_dangling(pos, edge_polys),
    }
    _overpass_bridges(ax, edge_polys, edge_kinds)
    return fig, ax, node_texts, edge_texts, meta


# —— v14 规格2A：swimlane（角色行 × 阶段列）150mm 毫米网格引擎 ——
SW_MAIN_PT = 8.5
SW_EDGE_PT = 7.8
SW_COL_GAP = 5.5
SW_COL_GAP_WIDE = 11.0
SW_HEADER_H = 10.0
SW_PAD_X = 3.0
SW_RAIL_H = 8.0
SW_NUMS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"


def draw_grid_swimlane(plt, sections, nodes, edges, phases, placement,
                       print_width_mm=150.0, cjk_style="auto"):
    """泳道图网格引擎：角色(行)×阶段(列) 严格毫米网格，零缩字零穿框。
    返回与 draw_graph 兼容的 5 元组 (fig, ax, node_texts, edge_texts, meta)。"""
    from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch
    from matplotlib.path import Path
    from matplotlib import patheffects as PE

    meas = _Measurer(cjk_style)
    W_mm = float(print_width_mm) if print_width_mm and print_width_mm > 0 else 150.0
    MARGIN_Y = 3.0
    phase_ids = list(phases.keys())
    role_ids = list(sections.keys())
    nP, nR = len(phase_ids), len(role_ids)

    col_idx = {}
    for nid in nodes:
        ph = placement.get(nid)
        sec = nodes[nid][0]
        col_idx[nid] = (phase_ids.index(ph) if ph in phase_ids else 0,
                        role_ids.index(sec) if sec in role_ids else 0)

    # 列间走廊：按跨越同行紧邻边的“标签实宽 + 6mm”动态放宽该间隙（修“形成结论”压框/劈穿）
    gap_need = [SW_COL_GAP] * max(nP - 1, 0)
    for (s, d, lab, kind) in edges:
        if s in col_idx and d in col_idx and lab:
            cs, rs = col_idx[s]
            cd, rd = col_idx[d]
            if cd == cs + 1 and 0 <= cs < len(gap_need):   # 任何相邻列带标签边都撑开该列间隙
                need = meas.width_mm(lab, SW_EDGE_PT) + 8.0
                gap_need[cs] = max(gap_need[cs], min(need, 26.0))
    col_gaps = [max(SW_COL_GAP, w) for w in gap_need]

    has_back = any(kind == "feedback" or col_idx[s][0] > col_idx[d][0]
                   for (s, d, _l, kind) in edges if s in col_idx and d in col_idx)
    RAIL_H = SW_RAIL_H if has_back else 0.0

    X0 = MARGIN_X
    X1 = W_mm - MARGIN_X
    CONTENT_X0 = X0 + TITLE_COL_W + SW_PAD_X
    col_w = (W_mm - 2 * MARGIN_X - TITLE_COL_W - 2 * SW_PAD_X - sum(col_gaps)) / max(nP, 1)
    col_x0, cx = {}, CONTENT_X0
    for i, ph in enumerate(phase_ids):
        col_x0[ph] = cx
        cx += col_w + (col_gaps[i] if i < nP - 1 else 0.0)
    gap_mid = {i: col_x0[phase_ids[i]] + col_w + col_gaps[i] / 2.0
               for i in range(nP - 1)}

    # 每列的左右分隔边界（首列左界=内容区左边、末列右界=表格外右边），节点/表头在边界间居中
    col_left_b, col_right_b = {}, {}
    for i, ph in enumerate(phase_ids):
        col_left_b[ph] = CONTENT_X0 if i == 0 else gap_mid[i - 1]
        col_right_b[ph] = X1 if i == nP - 1 else gap_mid[i]
    col_cx = {ph: (col_left_b[ph] + col_right_b[ph]) / 2.0 for ph in phase_ids}

    # 序号按“有向边拓扑顺序”编号（Kahn，tie 列/行序），修列优先导致的 ②→④→③ 倒序
    from collections import deque
    indeg = {n: 0 for n in nodes}
    adj_sw = defaultdict(list)
    for (s, d, _l, k) in edges:
        if k == "feedback" or s not in nodes or d not in nodes or s == d:
            continue
        adj_sw[s].append(d); indeg[d] += 1
    ready = sorted([n for n in nodes if indeg[n] == 0], key=lambda n: (col_idx[n][0], col_idx[n][1]))
    dq = deque(ready)
    order = []
    while dq:
        dq = deque(sorted(dq, key=lambda n: (col_idx[n][0], col_idx[n][1])))
        n = dq.popleft(); order.append(n)
        for m in adj_sw[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                dq.append(m)
    for n in nodes:                      # 环/孤立补尾
        if n not in order:
            order.append(n)
    num_of = {n: SW_NUMS[min(i, len(SW_NUMS) - 1)] for i, n in enumerate(order)}
    node_lines = {}
    for nid in nodes:
        text = f"{num_of[nid]} {nodes[nid][1]}"
        node_lines[nid] = wrap_text_mm(text, max(10.0, col_w - 2 * SW_PAD_X), SW_MAIN_PT, meas)

    # 同行等高 + 行带高
    row_node_h = {}
    for r in range(nR):
        h = 0.0
        for nid in nodes:
            if col_idx[nid][1] == r:
                th = len(node_lines[nid]) * SW_MAIN_PT * LINE_FACTOR * 25.4 / 72.0
                h = max(h, max(9.5, th + 4.4))
        row_node_h[r] = h
    row_h = {r: max(13.0, row_node_h[r] + 7.5) for r in range(nR)}

    header_y0 = MARGIN_Y
    rows_y0, y = {}, header_y0 + SW_HEADER_H
    for r in range(nR):
        rows_y0[r] = y
        y += row_h[r]
    table_bottom = y
    rail_y0 = table_bottom if has_back else None
    H_mm = table_bottom + RAIL_H + MARGIN_Y

    pos = {}
    for nid in nodes:
        ci, r = col_idx[nid]
        ph = phase_ids[ci]
        h = row_node_h[r]
        cy = rows_y0[r] + row_h[r] / 2.0
        bx = col_cx[ph] - col_w / 2.0
        pos[nid] = (bx, cy - h / 2.0, col_w, h)

    fig, ax = plt.subplots(figsize=(W_mm / MM_PER_IN, H_mm / MM_PER_IN))
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    ax.set(xlim=(0, W_mm), ylim=(H_mm, 0))
    ax.axis("off")

    # 表头带
    ax.add_patch(Rectangle((X0, header_y0), X1 - X0, SW_HEADER_H,
                           facecolor="#EFEEE9", edgecolor="none", zorder=0))
    ax.plot([X0, X1], [header_y0, header_y0], color="#D4D2CA", lw=0.6, zorder=1)
    ax.plot([X0, X1], [header_y0 + SW_HEADER_H, header_y0 + SW_HEADER_H],
            color="#D4D2CA", lw=0.6, zorder=1)
    ax.plot([X0, X1], [header_y0 + SW_HEADER_H, header_y0 + SW_HEADER_H],
            color="#8C8C8C", lw=0.8, zorder=1)
    ax.text(X0 + TITLE_COL_W / 2, header_y0 + SW_HEADER_H / 2, "主体＼阶段",
            ha="center", va="center", fontsize=8.0, color="#4A4A4A", zorder=4)
    for ph in phase_ids:
        lines = wrap_text_mm(phases[ph], max(8.0, col_w - 2.0), SW_MAIN_PT, meas)
        ax.text(col_cx[ph], header_y0 + SW_HEADER_H / 2, "\n".join(lines),
                ha="center", va="center", fontsize=SW_MAIN_PT, color="#222222",
                fontweight="bold", zorder=4, linespacing=1.15)

    # 角色行带（交替底色）+ 左列角色栏 + 外框
    # 单一事实来源：登记每条行带的 (y0, y1, 实际底色)，供边标签描边按中心查表，杜绝奇偶反色光晕。
    row_bands = []
    for r in range(nR):
        band_fc = "#F8F7F4" if r % 2 == 0 else "#FFFFFF"
        row_bands.append((rows_y0[r], rows_y0[r] + row_h[r], band_fc))
        ax.add_patch(Rectangle((X0, rows_y0[r]), X1 - X0, row_h[r],
                               facecolor=band_fc,
                               edgecolor="none", zorder=0))
        ax.add_patch(Rectangle((X0, rows_y0[r]), CONTENT_X0 - X0, row_h[r],
                               facecolor="#EFEEE9", edgecolor="none", zorder=0.5))
        title_lines = wrap_text_mm(sections[role_ids[r]] or "", TITLE_COL_W - 4.0,
                                   SW_MAIN_PT, meas)
        if title_lines and title_lines != [""]:
            ax.text(X0 + (CONTENT_X0 - X0) / 2, rows_y0[r] + row_h[r] / 2,
                    "\n".join(title_lines), ha="center", va="center",
                    fontsize=SW_MAIN_PT, color="#222222", fontweight="bold",
                    zorder=4, linespacing=1.15)
    ax.add_patch(Rectangle((X0, header_y0), X1 - X0,
                           table_bottom - header_y0, facecolor="none",
                           edgecolor="#D4D2CA", lw=0.6, zorder=1))
    for i in range(nP - 1):
        mx = gap_mid[i]
        ax.plot([mx, mx], [header_y0 + SW_HEADER_H, table_bottom],
                color="#DCDAD2", lw=0.5, linestyle=(0, (3, 2)), zorder=0.8)

    # 节点（微圆角矩形，zorder=3/4）
    node_texts = []
    box_list = []
    for nid in nodes:
        x, yy, w, h = pos[nid]
        box_list.append((x, yy, w, h))
        st = dict(NODE_STYLE.get(nodes[nid][2], NODE_STYLE["process"]))
        ax.add_patch(FancyBboxPatch((x, yy), w, h,
                                    boxstyle="round,pad=0,rounding_size=1.2",
                                    facecolor=st["fc"], edgecolor=st["ec"],
                                    linewidth=st["lw"], zorder=3.9))
        t = ax.text(x + w / 2, yy + h / 2, "\n".join(node_lines[nid]),
                    ha="center", va="center", fontsize=SW_MAIN_PT,
                    color="#1F1F1F", zorder=5, linespacing=1.18)
        node_texts.append(t)

    # —— 正交走廊连线 ——
    def _bg_color_at(y):
        if min(header_y0, header_y0 + SW_HEADER_H) <= y <= max(header_y0, header_y0 + SW_HEADER_H):
            return "#EFEEE9"
        for by0, by1, bfc in row_bands:
            if min(by0, by1) <= y <= max(by0, by1):
                return bfc
        return "white"

    edge_polys = []
    edge_texts = []
    edges_drawn = 0
    gap_bus_count = {}
    used_faces = {}   # (target, side) -> [enter_y...]，多线共享端面时 ±3.5mm 对称错开
    pending_labels = []
    placed_labels = []

    # 同源多条正向出边 → 在源框右侧竖向对称分离出点（修“②两条出边在右框边未上下分离”）
    out_fwd_sw = defaultdict(list)
    for (s, d, lab, kind) in edges:
        if s in pos and d in pos and kind != "feedback":
            cs, rs = col_idx[s]; cd, rd = col_idx[d]
            if not (cd < cs):
                out_fwd_sw[s].append(d)
    exit_eidx = {}
    for s, ds in out_fwd_sw.items():
        dss = sorted(set(ds), key=lambda d: (col_idx[d][0], col_idx[d][1]))
        m = len(dss)
        for i, d in enumerate(dss):
            exit_eidx[(s, d)] = (i, m)

    def _seg_clear(p1, p2, s, d, pad=2.0):
        """正交线段 p1→p2 是否避开除 s/d 外的所有节点框。"""
        lo_x, hi_x = min(p1[0], p2[0]) - pad, max(p1[0], p2[0]) + pad
        lo_y, hi_y = min(p1[1], p2[1]) - pad, max(p1[1], p2[1]) + pad
        for nid, (bx, by, bw, bh) in pos.items():
            if nid in (s, d):
                continue
            if not (hi_x < bx or bx + bw < lo_x or hi_y < by or by + bh < lo_y):
                return False
        return True

    def _rounded_path(pts, r=2.0):
        """正交折线转带圆角的 matplotlib Path（每拐点 r=min(r,0.35·两侧段长)，CURVE3）。"""
        if len(pts) < 3:
            return Path(pts, [Path.MOVETO] + [Path.LINETO] * (len(pts) - 1))
        verts, codes = [], []
        verts.append(pts[0]); codes.append(Path.MOVETO)
        for i in range(1, len(pts) - 1):
            x0, y0 = pts[i - 1]; x1, y1 = pts[i]; x2, y2 = pts[i + 1]
            l1 = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
            l2 = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
            rr = min(r, 0.35 * l1, 0.35 * l2)
            if rr < 0.05 or l1 < 1e-6 or l2 < 1e-6:
                verts.append((x1, y1)); codes.append(Path.LINETO); continue
            u1 = ((x1 - x0) / l1, (y1 - y0) / l1)
            u2 = ((x2 - x1) / l2, (y2 - y1) / l2)
            p_in = (x1 - u1[0] * rr, y1 - u1[1] * rr)
            p_out = (x1 + u2[0] * rr, y1 + u2[1] * rr)
            verts.append(p_in); codes.append(Path.LINETO)
            verts.append((x1, y1)); codes.append(Path.CURVE3)
            verts.append(p_out); codes.append(Path.CURVE3)
        verts.append(pts[-1]); codes.append(Path.LINETO)
        return Path(verts, codes)

    def add_edge(pts, kind, lab, eid=""):
        nonlocal edges_drawn
        clean = [pts[0]]
        for p in pts[1:]:
            if abs(p[0] - clean[-1][0]) > 1e-4 or abs(p[1] - clean[-1][1]) > 1e-4:
                clean.append(p)
        pts = clean
        est = EDGE_STYLE.get(kind, EDGE_STYLE[DEFAULT_KIND])
        shape = _rounded_path(pts, 2.0)
        arr = FancyArrowPatch(path=shape, arrowstyle=est["arrow"], mutation_scale=8,
                              linewidth=est["lw"], color=est["color"],
                              linestyle=est["ls"],
                              zorder=2.5 + edges_drawn * 0.001 + (1.0 if est["ls"] == "solid" else 0.0),
                              shrinkA=0, shrinkB=-0.5)
        arr.set_path_effects([PE.Normal()])
        ax.add_patch(arr)
        edges_drawn += 1
        edge_polys.append(pts)  # 交叉统计仍按原始折点
        if lab:
            pending_labels.append((lab, pts, eid))

    def _label_hit(box):
        lx, ly, lw, lh = box
        for (bx, by, bw, bh) in box_list:
            if not (lx + lw < bx or bx + bw < lx or ly + lh < by or by + bh < ly):
                return True
        for (px, py, pw, ph_) in placed_labels:
            if not (lx + pw < px or px + pw < lx or py + ph_ < ly or ly + lh < py):
                return True
        return False

    for (s, d, lab, kind) in edges:
        if s not in pos or d not in pos:
            continue
        cs, rs = col_idx[s]
        cd, rd = col_idx[d]
        sx, sy, sw, sh = pos[s]
        dx, dy, dw, dh = pos[d]
        eid = "%s>%s" % (s, d)
        if kind == "feedback" or cd < cs:
            # 回流：源框底 → 底部回流槽 → 目标框底
            lane_y = rail_y0 + RAIL_H / 2.0
            pts = [(sx + sw / 2, sy + sh), (sx + sw / 2, lane_y),
                   (dx + dw / 2, lane_y), (dx + dw / 2, dy + dh)]
            add_edge(pts, kind, lab, eid)
        elif rs == rd and cd == cs + 1:
            # 同行紧邻右向：水平直线，右/左侧边中点
            pts = [(sx + sw, sy + sh / 2), (dx, dy + dh / 2)]
            add_edge(pts, kind, lab, eid)
        elif cd == cs and rd != rs:
            # 同列跨行（如 ③→④ 向上反馈）：顶底直连，不走右侧绕弯
            if rd > rs:
                pts = [(sx + sw / 2, sy + sh), (dx + dw / 2, dy)]
            else:
                pts = [(sx + sw / 2, sy), (dx + dw / 2, dy + dh)]
            add_edge(pts, kind, lab, eid)
        else:
            # R10 正向跨行/跨列：1 弯 L 线优先三级路由（竖先L→横先L→圆角走廊），端面占用错开
            s_cx, s_cy = sx + sw / 2.0, sy + sh / 2.0
            d_cx, d_cy = dx + dw / 2.0, dy + dh / 2.0
            down = rd >= rs
            enter_face = "L" if s_cx <= d_cx else "R"
            face_key = (d, enter_face)
            used = used_faces.setdefault(face_key, [])
            side_off = ((len(used) - (len(used)) // 2) * 3.5) if used else 0.0
            # P1 竖先 L：源底/顶中点出 → (s_cx, 目标侧边中点) 单弯 → 目标左/右边中点入
            ent_y = min(max(d_cy + side_off, dy + 3.0), dy + dh - 3.0)
            ent_pt = (dx, ent_y) if enter_face == "L" else (dx + dw, ent_y)
            ex_pt = (s_cx, sy + sh) if down else (s_cx, sy)
            cand1 = [ex_pt, (s_cx, ent_y), ent_pt]
            ok1 = (_seg_clear(cand1[0], cand1[1], s, d) and _seg_clear(cand1[1], cand1[2], s, d)
                   and abs(s_cx - ent_pt[0]) > 1.0)
            # P2 横先 L：源右/左边中点出 → (目标中x, s_cy) 单弯 → 目标顶/底中点入
            sxp = (sx + sw, s_cy) if d_cx >= s_cx else (sx, s_cy)
            ent2 = (d_cx, dy) if down else (d_cx, dy + dh)
            cand2 = [sxp, (d_cx, s_cy), ent2]
            ok2 = (_seg_clear(cand2[0], cand2[1], s, d) and _seg_clear(cand2[1], cand2[2], s, d)
                   and abs(s_cy - ent2[1]) > 1.0)
            if ok1:
                pts = cand1
                used.append(ent_y)
            elif ok2:
                pts = cand2
            else:
                # P3 圆角走廊：竖段对齐列间隙虚线中心，水平槽取上下行框外沿中点，末段颈长≥4.5
                gi = cs if cs < nP - 1 else cs - 1
                k = gap_bus_count.get(gi, 0)
                gap_bus_count[gi] = k + 1
                x_bus = gap_mid[gi] + (k - 0.5) * 3.5
                if down:
                    gy = dy - 4.5
                    enter = (d_cx, dy)
                else:
                    gy = dy + dh + 4.5
                    enter = (d_cx, dy + dh)
                pts = [(sx + sw, s_cy), (x_bus, s_cy), (x_bus, gy), (d_cx, gy), enter]
            add_edge(pts, kind, lab, eid)

    # 边标签：骑最长水平段，避节点框与已放标签
    for (lab, pts, eid) in pending_labels:
        best = None
        for i in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[i], pts[i + 1]
            if abs(y1 - y2) < 0.6:
                L = abs(x2 - x1)
                if best is None or L > best[0]:
                    best = (L, min(x1, x2), max(x1, x2), y1)
        lw = meas.width_mm(lab, SW_EDGE_PT) + 2.0
        lh = SW_EDGE_PT * 1.6 * 25.4 / 72.0
        placed = None
        if best and best[0] >= 6.0:
            _L, x0, x1, y = best
            is_short = best[0] <= 16.0
            # 悬浮到箭杆正上方后，取消向箭尾的水平偏移，居中于箭杆，避免首字啃左框
            shift = 0.0
            # 悬浮到箭杆正上方（y=箭杆-1.5，va=bottom），标签底部贴该线 → 不遮箭杆、不啃相邻框
            ly = y - 1.5
            for q in (0.5, 0.3, 0.7, 0.2, 0.8):
                lx = x0 + (x1 - x0) * q + shift
                box = (lx - lw / 2, ly - lh, lw, lh)
                if not _label_hit(box):
                    placed = (lx, ly, "center-above", is_short, box)
                    break
            if placed is None:
                lx = x0 + (x1 - x0) * 0.5 + shift
                placed = (lx, ly, "center-above", is_short, (lx - lw / 2, ly - lh, lw, lh))
        else:
            seg = pts[len(pts) // 2]
            nxt = pts[min(len(pts) // 2 + 1, len(pts) - 1)]
            vx = seg[0]
            my = (seg[1] + nxt[1]) / 2 if nxt[1] != seg[1] else (pts[0][1] + pts[-1][1]) / 2
            for off, ha in ((2.5, "left"), (-2.5, "right")):
                box = (vx + off if ha == "left" else vx + off - lw,
                       my - lh / 2, lw, lh)
                if not _label_hit(box):
                    placed = (vx + off, my, ha, False, box)
                    break
            if placed is None:
                placed = (vx + 2.5, my, "left", False, (vx + 2.5, my - lh / 2, lw, lh))
        lx, ly, ha, is_short, box = placed
        placed_labels.append(box)
        _va = "bottom" if ha == "center-above" else "center"
        _ha = "center" if ha == "center-above" else ha
        lt = ax.text(lx, ly, lab, ha=_ha, va=_va, fontsize=SW_EDGE_PT,
                     color="#333333", zorder=6)
        # swimlane 标签一律免描边（线细、且悬浮/侧置都不压字，描边反造成撑宽咬框与行带反色光晕）
        edge_texts.append(lt)

    meta = {
        "engine": "grid",
        "canvas_in": [round(W_mm / MM_PER_IN, 2), round(H_mm / MM_PER_IN, 2)],
        "canvas_mm": [round(W_mm, 1), round(H_mm, 1)],
        "aspect_ratio": round(W_mm / max(H_mm, 1e-6), 2),
        "boxes": {nid: [round(v[0], 2), round(v[1], 2), round(v[2], 2), round(v[3], 2)]
                  for nid, v in pos.items()},
        "box_list": box_list,
        "edges_drawn": edges_drawn,
        "edge_crossings": _count_crossings(edge_polys),
    }
    return fig, ax, node_texts, edge_texts, meta



def draw_grid_matrix(plt, mode, sections, nodes, edges, boundaries=(), print_width_mm=150.0, cjk_style="auto"):
    """争议焦点矩阵：行=焦点，列=[主张/抗辩/认定/依据/裁判结果]。结果列灰度可辨(文字+斜线/边框纹样,非纯色彩)。"""
    from matplotlib.patches import Rectangle
    meas = _Measurer(cjk_style)
    W = float(print_width_mm) if print_width_mm and print_width_mm > 0 else 150.0
    X0, X1 = MARGIN_X, W - MARGIN_X
    rows = sections.get("_rows", [])
    cols = sections.get("_cols", ["原告主张", "被告抗辩", "法院认定", "法条依据", "裁判结果"])
    ncol = len(cols); nrow = len(rows)
    COL_FIRST_W = 26.0
    COL_W = (X1 - X0 - COL_FIRST_W) / max(ncol, 1)          # 修正: 按 ncol 分, 不溢出
    HDR_H = 10.0
    MAIN_PT2 = MAIN_PT - 1.0
    # 自适应行高: 每行取各列折行最大行数
    def _lines(txt, w):
        return wrap_text_mm(str(txt), w, MAIN_PT2, meas) if txt else [""]
    row_h_list = []
    for row in rows:
        ml = len(_lines(row["issue"], COL_FIRST_W - 4.0))
        for cn in cols:
            ml = max(ml, len(_lines(row["cells"].get(cn, ""), COL_W - 3.5)))
        row_h_list.append(max(12.0, ml * (MAIN_PT2 * LINE_FACTOR * 25.4 / 72.0) + 4.5))
    body_h = sum(row_h_list) if row_h_list else 0.0
    table_total = HDR_H + body_h
    H_mm = max(W / 2.15, table_total + 2 * MARGIN_Y + 6.0)   # 矩阵天然宽扁, 撑高到 aspect≤2.15 门禁内
    TBL_TOP = max(MARGIN_Y + 1.5, (H_mm - table_total) / 2.0)  # 垂直居中
    fig, ax = plt.subplots(figsize=(W / MM_PER_IN, H_mm / MM_PER_IN))
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    ax.set(xlim=(0, W), ylim=(H_mm, 0)); ax.axis("off")
    # 表头
    ax.add_patch(Rectangle((X0, TBL_TOP), X1 - X0, HDR_H, facecolor="#EAE8E1", edgecolor="#C4C0B8", lw=0.6, zorder=0))
    ax.text(X0 + COL_FIRST_W / 2, TBL_TOP + HDR_H / 2, "争议焦点", ha="center", va="center",
            fontsize=TITLE_PT, color="#222222", fontweight="bold", zorder=7)
    for ci, cn in enumerate(cols):
        cx = X0 + COL_FIRST_W + ci * COL_W + COL_W / 2
        ax.text(cx, TBL_TOP + HDR_H / 2, cn, ha="center", va="center", fontsize=TITLE_PT,
                color="#222222", fontweight="bold", zorder=7)
    # 结果列灰度可辨: (文字标签, hatch, facecolor, edgecolor)
    def _outcome_style(val):
        # 灰度可辨: 以"文字标签为主、纹样为辅"; 纹样用疏斜线角度区分, 不用低密度点(复印会糊)
        v = str(val)
        if any(k in v for k in ("驳回", "不支持", "不予支持", "不成立", "败")):
            return ("\\\\\\", "#E7E7E7")
        if "部分" in v:
            return ("///", "#F3F2EE")
        return ("", "#F7F7F4")  # 支持/成立 → 极浅底 + 实线边框
    y = TBL_TOP + HDR_H
    ink_cells = []
    cell_boxes, text_boxes = [], []
    for ri, row in enumerate(rows):
        rh = row_h_list[ri]
        ax.add_patch(Rectangle((X0, y), X1 - X0, rh, facecolor="#FFFFFF", edgecolor="none", zorder=0))
        # 焦点列
        itl = _lines(row["issue"], COL_FIRST_W - 4.0)
        ax.text(X0 + COL_FIRST_W / 2, y + rh / 2, "\n".join(itl[:4]), ha="center", va="center",
                fontsize=MAIN_PT2 + 0.3, color="#1F1F1F", fontweight="bold", zorder=4, linespacing=1.1)
        for ci, cn in enumerate(cols):
            cx = X0 + COL_FIRST_W + ci * COL_W
            val = row["cells"].get(cn, "")
            if str(val).strip():
                ink_cells.append({"id": f"r{ri}c{ci}", "rect_mm": [round(cx,2), round(y,2), round(COL_W,2), round(rh,2)],
                                  "label": str(val)[:6]})
            if cn == cols[-1] and val:
                hatch, fc = _outcome_style(val)
                ax.add_patch(Rectangle((cx + 0.6, y + 0.6), COL_W - 1.2, rh - 1.2,
                                       facecolor=fc, edgecolor="#5A5A5A", lw=0.95, hatch=hatch, zorder=1))
            tl = _lines(val, COL_W - 3.5)
            if val:
                ax.text(cx + COL_W / 2, y + rh / 2, "\n".join(tl[:4]), ha="center", va="center",
                        fontsize=MAIN_PT2, color="#2E2E2E", zorder=4, linespacing=1.08)
        cell_boxes.append((X0, y, X1 - X0, rh))
        y += rh
    # 网格线(细线,家族学术风)
    for ci in range(ncol):
        gx = X0 + COL_FIRST_W + ci * COL_W
        ax.plot([gx, gx], [TBL_TOP, TBL_TOP + HDR_H + body_h], color="#D4D2CA", lw=0.4, zorder=2)
    yy = TBL_TOP + HDR_H
    for rh in row_h_list:
        ax.plot([X0, X1], [yy, yy], color="#D4D2CA", lw=0.4, zorder=2); yy += rh
    ax.plot([X0, X1], [yy, yy], color="#262626", lw=1.0, zorder=2)         # 底线(三线表风)
    ax.plot([X0, X1], [TBL_TOP + HDR_H, TBL_TOP + HDR_H], color="#262626", lw=1.0, zorder=2)  # 表头下粗线
    ax.add_patch(Rectangle((X0, TBL_TOP), X1 - X0, HDR_H + body_h, facecolor="none",
                           edgecolor="#8C8C8C", lw=0.6, zorder=2))          # 弱化外框
    meta = {"engine": "grid", "archetype": "issue-matrix",
            "canvas_mm": [round(W, 1), round(H_mm, 1)],
            "aspect_ratio": round(W / max(H_mm, 1e-6), 2),
            "box_overlaps": 0, "text_overflow": 0, "text_overlaps": 0,
            "edges_drawn": 0, "edge_crossings": 0, "dash_solid_crossings": 0,
            "dangling_endpoints": 0,
            "ink_cells": ink_cells,
            "canvas_origin_mm": [0.0, 0.0]}
    return fig, ax, [], [], meta


def draw_grid_timeline(plt, mode, sections, nodes, edges, boundaries=(), print_width_mm=150.0, cjk_style="auto"):
    """timeline-statemachine（契约 §1）：程序/阶段沿水平时间轴自左向右演进——顶部阶段带 + 中部阶段卡片
    + 贯穿时间轴(右端箭头=时间方向)；跨阶段回退/重试(退回补充侦查·上诉·发回重审)以虚线下行 U 弧绘于轴下方。
    用于刑诉/民诉程序、立法流程等时序状态图，取代被误套成竖向泳道/满宽层的程序演进图。
    返回与 draw_grid_framework 兼容的 5 元组。"""
    from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch
    from matplotlib.path import Path as MPath
    import matplotlib.patheffects as PE
    meas = _Measurer(cjk_style)
    W = float(print_width_mm) if print_width_mm and print_width_mm > 0 else 150.0
    sec_ids = list(sections.keys())
    X0, X1 = MARGIN_X, W - MARGIN_X
    ncol = max(len(sec_ids), 1)
    col_w = (X1 - X0) / ncol
    by_col = {sid: [n for n, v in nodes.items() if v[0] == sid] for sid in sec_ids}
    orphans = [n for n, v in nodes.items() if v[0] not in sec_ids]
    if orphans and sec_ids:
        by_col[sec_ids[-1]] += orphans
    TITLE_Y, TITLE_H = 1.0, 9.0
    BOX_TOP = TITLE_Y + TITLE_H + 7.0
    _flab = [len(e[2]) for e in edges if e[2]]
    max_lab = max(_flab, default=2)
    eff = (max_lab + 1) // 2 if max_lab >= 4 else max_lab   # ≥4字自动折两行→有效半宽
    gap_min = eff * 2.2 + 5.0
    # 宽度预算 v2(Gemini 图1差评反推): 边标签留缝后, 剩余宽度全部给节点框(上限 0.84*col_w)
    NODE_W = min(col_w * 0.88, max(16.0, (X1 - X0 - (ncol - 1) * gap_min) / max(ncol, 1)))
    # 节点文案自适应高度: 按最长节点折行数抬升 NODE_H(原固定 15mm → 30字标签折14行溢出60mm)
    meas0 = _Measurer(cjk_style)
    line_h0 = MAIN_PT * LINE_FACTOR * 25.4 / 72.0
    max_lines0 = 1
    for _n, _v in nodes.items():
        for _ln in wrap_text_mm(_v[1], max(NODE_W - 2 * TEXT_PAD_X, 8.0), MAIN_PT, meas0):
            max_lines0 += 0
        _cnt = len(wrap_text_mm(_v[1], max(NODE_W - 2 * TEXT_PAD_X, 8.0), MAIN_PT, meas0))
        max_lines0 = max(max_lines0, _cnt)
    NODE_H = min(max(15.0, max_lines0 * line_h0 + 6.0), 46.0)
    vgap = 6.0
    pos, col_cx = {}, {}
    for ci, sid in enumerate(sec_ids):
        cx = X0 + col_w * (ci + 0.5)
        col_cx[sid] = cx
        for r, n in enumerate(by_col.get(sid, [])):
            pos[n] = (cx - NODE_W / 2.0, BOX_TOP + r * (NODE_H + vgap), NODE_W, NODE_H)
    max_bottom = max((p[1] + p[3] for p in pos.values()), default=BOX_TOP + NODE_H)
    max_rankdiff = 1
    for (s, d, _l, _k) in edges:
        if s in pos and d in pos:
            _rs = sec_ids.index(nodes[s][0]) if nodes[s][0] in sec_ids else 0
            _rd = sec_ids.index(nodes[d][0]) if nodes[d][0] in sec_ids else 0
            max_rankdiff = max(max_rankdiff, _rs - _rd + 1)
    arc_base = max_bottom + 12.0
    H_nat = arc_base + 5.0 * max_rankdiff + 6.0
    H_mm = max(H_nat, W / 2.15)            # 时间轴天然宽扁, 撑高画布把 aspect 拉回 ≤2.15 门禁内
    pad = max(0.0, (H_mm - H_nat) / 2.0)
    pos = {(k): (v[0], v[1] + pad, v[2], v[3]) for k, v in pos.items()}
    TITLE_Y += pad; BOX_TOP += pad; arc_base += pad; max_bottom += pad
    fig, ax = plt.subplots(figsize=(W / MM_PER_IN, H_mm / MM_PER_IN))
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    ax.set(xlim=(0, W), ylim=(H_mm, 0))
    ax.axis("off")
    # 家族视觉容器 (E) — 暖灰外框(包住回退弧区) + 表头底色条
    frame_bottom = max(max_bottom + 4.0, arc_base + 5.0 * max(0, max_rankdiff - 1) + 3.0)
    frame_bottom = min(frame_bottom, H_mm - MARGIN_Y * 0.4)
    ax.add_patch(Rectangle((X0, TITLE_Y), X1 - X0, frame_bottom - TITLE_Y,
                           facecolor="none", edgecolor="#C4C0B8", linewidth=0.9, zorder=0))
    ax.add_patch(Rectangle((X0, TITLE_Y), X1 - X0, TITLE_H,
                           facecolor="#EAE8E1", edgecolor="none", zorder=0))
    for ci in range(ncol + 1):
        gx = X0 + col_w * ci
        ax.plot([gx, gx], [TITLE_Y, max_bottom + 1.0], color="#D4D2CA", linewidth=0.5, zorder=1)
    for sid in sec_ids:
        tl = wrap_text_mm(sections.get(sid, "") or "", col_w - 3.0, TITLE_PT, meas)
        if tl:
            ax.text(col_cx[sid], TITLE_Y + TITLE_H / 2.0, "\n".join(tl), ha="center", va="center",
                    fontsize=TITLE_PT, color="#222222", fontweight="bold", zorder=7, linespacing=1.15)
    rep_row = {}
    for sid in sec_ids:
        ns = by_col.get(sid, [])
        if ns:
            rep_row[sid] = pos[ns[0]]
    axis_y = (rep_row[sec_ids[0]][1] + rep_row[sec_ids[0]][3] / 2.0) if sec_ids and sec_ids[0] in [v[0] for v in nodes.values()] else BOX_TOP + NODE_H / 2.0
    first = next((rep_row[s] for s in sec_ids if s in rep_row), None)
    if first:
        axis_y = first[1] + first[3] / 2.0
    axis_y = TITLE_Y + TITLE_H + 3.0
    ax.add_patch(FancyArrowPatch((X0 + 0.5, axis_y), (X1 - 0.5, axis_y), arrowstyle="-|>",
                                 mutation_scale=10, color="#9A978C", linewidth=1.2, zorder=2))
    for sid in sec_ids:
        ax.plot(col_cx[sid], axis_y, "o", ms=3.2, color="#9A978C", zorder=2)
    def node_lines(nid, tw):
        _sec, label, ntype, nmeta = nodes[nid]
        lines = wrap_text_mm(label, tw, MAIN_PT, meas)
        if isinstance(nmeta, dict) and nmeta.get("expand") and nmeta.get("lines"):
            for it in nmeta["lines"]:
                lines += wrap_text_mm("· " + str(it), tw, MAIN_PT, meas)
        return lines
    node_texts = []
    for nid, (x, y, w, h) in pos.items():
        _sec, label, ntype, nmeta = nodes[nid]
        st = dict(NODE_STYLE.get(ntype, NODE_STYLE["process"]))
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.4",
                                    facecolor=st["fc"], edgecolor=st["ec"], linewidth=st["lw"],
                                    linestyle=st["ls"], zorder=3.9))
        node_texts.append(ax.text(x + w / 2.0, y + h / 2.0,
                                  "\n".join(node_lines(nid, max(10.0, w - 2 * TEXT_PAD_X))),
                                  ha="center", va="center", fontsize=MAIN_PT, color="#1F1F1F",
                                  zorder=5, linespacing=1.18))
    edge_texts, edge_polys, edge_kinds = [], {}, {}

    def rank(nid):
        _sec = nodes[nid][0]
        return sec_ids.index(_sec) if _sec in sec_ids else (ncol - 1)

    def _add(pts, kind):
        est = EDGE_STYLE.get(kind, EDGE_STYLE[DEFAULT_KIND])
        sh = [pts[0]]
        for p in pts[1:]:
            if abs(p[0] - sh[-1][0]) > 1e-4 or abs(p[1] - sh[-1][1]) > 1e-4:
                sh.append(p)
        arr = FancyArrowPatch(path=MPath(sh, [MPath.MOVETO] + [MPath.LINETO] * (len(sh) - 1)),
                              arrowstyle=est["arrow"], mutation_scale=8, linewidth=est["lw"],
                              color=est["color"], linestyle=est["ls"],
                              zorder=2.5 + (1.0 if est["ls"] == "solid" else 0.0), shrinkA=0, shrinkB=-0.5)
        arr.set_path_effects([PE.Normal()])
        ax.add_patch(arr)
        key = tuple(tuple(p) for p in sh)
        edge_polys[key] = sh
        edge_kinds[key] = kind
        return sh

    stagger = {}
    for (s, d, lab, kind) in edges:
        if s not in pos or d not in pos:
            continue
        sx, sy, sw, sh_ = pos[s]
        dx, dy, dw, dh = pos[d]
        rs, rd = rank(s), rank(d)
        same_row = abs((sy + sh_ / 2.0) - (dy + dh / 2.0)) < 0.6
        if rd > rs and same_row:
            x0 = sx + sw
            x1 = dx
            ym = sy + sh_ / 2.0
            _add([(x0, ym), (x1, ym)], "feedback" if kind == "feedback" else kind)
            if lab:
                _show = (lab[:len(lab) // 2] + "\n" + lab[len(lab) // 2:]) if len(lab) >= 4 else lab
                edge_texts.append(ax.text((x0 + x1) / 2.0, ym - 1.8, _show, ha="center", va="bottom",
                                          fontsize=EDGE_PT, color="#1F1F1F", zorder=6, linespacing=1.05,
                                          bbox=dict(boxstyle="square,pad=0.12", facecolor="white", edgecolor="none")))
        elif rs == rd:
            x0 = sx + sw / 2.0
            _add([(x0, sy + sh_), (x0, dy)], kind)
            if lab:
                edge_texts.append(ax.text(x0 + 1.3, (sy + sh_ + dy) / 2.0, lab, ha="left", va="center",
                                          fontsize=EDGE_PT, color="#1F1F1F", zorder=6))
        else:
            depth = rs - rd - 1
            ay = arc_base + 5.0 * depth
            stagger[depth] = ay
            x0 = sx + sw * 0.35   # 向左出端口偏左(B: port separation)
            x1 = dx + dw * 0.65   # 向右入端口偏右
            k = kind if EDGE_STYLE.get(kind, EDGE_STYLE[DEFAULT_KIND]).get("ls", "solid") != "solid" else "feedback"
            _add([(x0, sy + sh_), (x0, ay), (x1, ay), (x1, dy + dh)], k)
            if lab:
                edge_texts.append(ax.text((x0 + x1) / 2.0, ay + 1.1, lab, ha="center", va="top",
                                          fontsize=EDGE_PT, color="#1F1F1F", zorder=6))
    meta = {
        "engine": "grid",
        "archetype": "timeline-statemachine",
        "canvas_in": [round(W / MM_PER_IN, 2), round(H_mm / MM_PER_IN, 2)],
        "canvas_mm": [round(W, 1), round(H_mm, 1)],
        "aspect_ratio": round(W / max(H_mm, 1e-6), 2),
        "boxes": {nid: [round(v[0], 2), round(v[1], 2), round(v[2], 2), round(v[3], 2)] for nid, v in pos.items()},
        "box_list": list(pos.values()),
        "edges_drawn": len(edge_polys),
        "edge_crossings": _count_crossings(edge_polys.values()),
        "dash_solid_crossings": _count_dash_solid(edge_polys, edge_kinds),
        "dangling_endpoints": _count_dangling(pos, edge_polys),
    }
    _overpass_bridges(ax, edge_polys, edge_kinds)
    return fig, ax, node_texts, edge_texts, meta


def _count_dash_solid(polys_map, kinds_map):
    """统计 虚线kind × 实线kind 边对的几何相交数：比总 edge_crossings 更贴近"虚线穿实线"这一视觉杂乱来源。"""
    keys = [k for k in polys_map if len(polys_map[k]) >= 2]

    def is_dash(k):
        return EDGE_STYLE.get(k, EDGE_STYLE[DEFAULT_KIND]).get("ls", "solid") != "solid"

    def ccw(A, B, C):
        return (C[1] - A[1]) * (B[0] - A[0]) - (B[1] - A[1]) * (C[0] - A[0])

    def hit(p1, p2, p3, p4):
        return ccw(p1, p3, p4) * ccw(p2, p3, p4) < 0 and ccw(p1, p2, p3) * ccw(p1, p2, p4) < 0

    n = 0
    for a in range(len(keys)):
        for b in range(a + 1, len(keys)):
            if is_dash(kinds_map.get(keys[a])) == is_dash(kinds_map.get(keys[b])):
                continue
            pa, pb = polys_map[keys[a]], polys_map[keys[b]]
            if any(hit(pa[i], pa[i + 1], pb[j], pb[j + 1])
                   for i in range(len(pa) - 1) for j in range(len(pb) - 1)):
                n += 1
    return n


def _detect_arch(mode, sec_ids, nodes):
    """拓扑原型路由（契约 §1）。返回 swimlane-grid / decision-sieve / tree-matrix / layered-chain。"""
    if mode == "timeline":
        return "timeline-statemachine"
    if mode == "swimlane":
        return "swimlane-grid"
    if mode == "quadrant":
        return "tree-matrix"
    npl = [sum(1 for v in nodes.values() if v[0] == s) for s in sec_ids]
    avg = len(nodes) / max(len(sec_ids), 1)
    ndec = sum(1 for v in nodes.values() if v[2] == "decision")
    if ndec >= 1 and avg <= 1.8 and npl and max(npl) <= 2:
        return "decision-sieve"          # 链式筛选(比例原则/犯罪构成/涵摄) → 漏斗，勿用满宽泳道
    if npl and max(npl) >= 2:
        return "swimlane-grid"
    return "layered-chain"


def _count_dangling(pos, polys_map):
    """契约 §4-2：边终点未吸附任何节点框 = 幽灵/悬空箭头。"""
    tol = 2.5
    n = 0
    for pts in polys_map.values():
        if len(pts) < 2:
            continue
        px, py = pts[-1]
        if not any(v[0] - tol <= px <= v[0] + v[2] + tol and v[1] - tol <= py <= v[1] + v[3] + tol
                   for v in pos.values()):
            n += 1
    return n


def _count_crossings(polys):
    polys = [p for p in polys if p and len(p) >= 2]

    def ccw(A, B, C):
        return (C[1] - A[1]) * (B[0] - A[0]) - (B[1] - A[1]) * (C[0] - A[0])

    def hit(p1, p2, p3, p4):
        return ccw(p1, p3, p4) * ccw(p2, p3, p4) < 0 and ccw(p1, p2, p3) * ccw(p1, p2, p4) < 0
    n = len(polys)
    crossed = 0
    for a in range(n):
        for b in range(a + 1, n):
            pa, pb = polys[a], polys[b]
            if any(hit(pa[i], pa[i + 1], pb[j], pb[j + 1])
                   for i in range(len(pa) - 1) for j in range(len(pb) - 1)):
                crossed += 1
    return crossed


def draw_grid_quadrant(plt, axes, cells, title, print_width_mm=150.0, cjk_style="auto",
                       cell_align="center"):
    """四象限矩阵网格引擎：2×2 单元按毫米网格等宽等高排布，十字坐标轴 + 轴端极性与
    轴标题，零缩字零穿框。cells 为 parse_quadrant 的 [(id,label,items),...]。
    返回与 draw_graph 兼容的 5 元组 (fig, ax, node_texts, edge_texts, meta)。"""
    from matplotlib.patches import FancyBboxPatch, Rectangle

    meas = _Measurer(cjk_style)
    W_mm = float(print_width_mm) if print_width_mm and print_width_mm > 0 else 150.0
    MARGIN_Y = 3.0

    # —— 版芯硬规约（mm/pt），全部取自既有规范，不自由发挥 ——
    Q_MAIN_PT = 9.0
    Q_HEAD_PT = 9.5
    Q_POL_PT = 8.5          # 轴端极性词（高/低、实质审查/形式审查）
    Q_LABEL_PT = 9.0        # 轴标题（竖排旋转）
    Q_PAD = 3.0             # 单元内左右安全垫
    TOP_BAND = 8.0          # 上端放纵轴 high
    BOT_BAND = 12.0         # 下端放横轴标签 + low/high + 纵轴 low
    RIGHT_BAND = 9.0
    CENTER_GAP = 3.0
    ROW_GAP = 3.0
    LEFT_BAND = 20.0        # 放纵轴标题（正立竖排）+ high/low 极性词的左余量
    HEAD_TOP = 3.0          # Gemini R3-B：同行标题顶锚定统一基线（距框顶 mm）
    shades = ("#F4F3EF", "#FFFFFF", "#FFFFFF", "#F4F3EF")

    # —— 按 cell 标签里的极性词解析真实列/行（修复轴极性左右镜像致命错）——
    def _axis_val(tok):
        for ax in ("x", "y"):
            a = axes.get(ax, {})
            hi, lo = a.get("high", ""), a.get("low", "")
            if hi and (tok == hi or hi.startswith(tok) or tok in hi):
                return (ax, "high")
            if lo and (tok == lo or lo.startswith(tok) or tok in lo):
                return (ax, "low")
        return None

    posmap = {}
    coord_only = {}
    for index, (cid, clabel, items) in enumerate(cells):
        toks = re.split(r"[·/／、，,]", str(clabel))
        xv = yv = None
        for t in toks:
            m = _axis_val(t.strip())
            if m is None:
                continue
            if m[0] == "x":
                xv = m[1]
            elif m[0] == "y":
                yv = m[1]
        if xv and yv:
            col = 0 if xv == "low" else 1        # x 低→左、高→右
            row = 0 if yv == "high" else 1        # y 高→顶行、低→底行
            posmap[cid] = (col, row)
        else:
            posmap[cid] = (index % 2, index // 2)
        # 纯坐标复述标题（如“高·实质”）：坐标轴已表达 → 格内省略，避免冗余编码
        coord_only[cid] = bool(xv and yv)

    X0 = MARGIN_X
    plot_x0 = X0 + LEFT_BAND
    plot_x1 = W_mm - MARGIN_X - RIGHT_BAND
    cell_w = max(30.0, (plot_x1 - plot_x0 - CENTER_GAP) / 2.0)
    plot_x1 = plot_x0 + 2 * cell_w + CENTER_GAP          # 收紧到实际，右侧余量随之确定

    matrix_top = MARGIN_Y + TOP_BAND
    item_pt_h = Q_MAIN_PT * LINE_FACTOR * 25.4 / 72.0
    head_pt_h = Q_HEAD_PT * LINE_FACTOR * 25.4 / 72.0

    blocks = {}
    need_h = 0.0
    for index, (cid, clabel, items) in enumerate(cells):
        if coord_only.get(cid) or not str(clabel).strip():
            head = []          # 纯坐标复述/空标题 → 省略，坐标轴已表达
        else:
            head = wrap_text_mm(clabel, max(6.0, cell_w - 2 * Q_PAD), Q_HEAD_PT, meas)
        item_lines = [wrap_text_mm("· " + it, max(10.0, cell_w - 2 * Q_PAD), Q_MAIN_PT, meas)
                      for it in items]
        hh = max(1, len(head)) * head_pt_h if head else 0.0
        ih = sum(max(1, len(l)) for l in item_lines) * item_pt_h + len(items) * 1.4
        blocks[cid] = (head, item_lines, hh, ih)
        need_h = max(need_h, hh + ih + 6.0)
    row_h = max(24.0, need_h)                            # 等高两行
    matrix_bottom = matrix_top + 2 * row_h + ROW_GAP
    H_mm = matrix_bottom + BOT_BAND + MARGIN_Y

    fig, ax = plt.subplots(figsize=(W_mm / MM_PER_IN, H_mm / MM_PER_IN))
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    ax.set(xlim=(0, W_mm), ylim=(H_mm, 0))
    ax.axis("off")

    cx_axis = plot_x0 + cell_w + CENTER_GAP / 2.0        # 纵轴 x
    cy_axis = matrix_top + row_h + ROW_GAP / 2.0         # 横轴 y

    # —— 单元矩形（等宽等高，行带交替）——
    node_texts = []
    box_list = []
    for index, (cid, clabel, items) in enumerate(cells):
        cxi, cyi = posmap.get(cid, (index % 2, index // 2))
        bx = plot_x0 + cxi * (cell_w + CENTER_GAP)
        by = matrix_top + cyi * (row_h + ROW_GAP)
        box_list.append((bx, by, cell_w, row_h))
        ax.add_patch(Rectangle((bx, by), cell_w, row_h,
                               facecolor=shades[index % 4], edgecolor="#D5D3CC",
                               linewidth=0.7, zorder=1))
        head, item_lines, hh, ih = blocks[cid]
        # Gemini R3-B：同行标题顶锚定到统一基线（距各自框顶 HEAD_TOP），
        # 使 低·实质 与 高·实质 严格水平对齐；条目块整体水平居中、块内左对齐，
        # 既杜绝逐行居中的圆点锯齿，又消除贴左边框造成的右半大片空白。
        head_top = by + HEAD_TOP
        tx = bx + cell_w / 2.0
        ha = "center" if cell_align == "center" else ("left" if cell_align == "left" else "right")
        if cell_align == "left":
            tx = bx + Q_PAD
        elif cell_align == "right":
            tx = bx + cell_w - Q_PAD
        max_w = 0.0
        for lines in item_lines:
            for ln in lines:
                max_w = max(max_w, meas.width_mm(ln, Q_MAIN_PT))
        block_w = min(max_w, cell_w - 2 * Q_PAD)
        itx = bx + max(Q_PAD, (cell_w - block_w) / 2.0)
        itha = "left"
        if head:
            ax.text(tx, head_top, "\n".join(head), ha=ha, va="top",
                    fontsize=Q_HEAD_PT, color=INK, fontweight="bold", zorder=4,
                    linespacing=1.15)
            yy = head_top + hh + 1.0
        else:
            # 无标题（纯坐标复述已省略）→ 条目块在框内垂直居中
            yy = by + (row_h - ih) / 2.0
        for lines in item_lines:
            ax.text(itx, yy, "\n".join(lines), ha=itha, va="top",
                    fontsize=Q_MAIN_PT, color=INK, zorder=4, linespacing=1.15)
            yy += max(1, len(lines)) * item_pt_h + 1.4

    # —— 十字坐标轴（轴端箭头延伸出四个方框之外，不与框边齐平）——
    AX_EXT = 3.5
    ax.annotate("", xy=(cx_axis, matrix_top - AX_EXT - 1.0), xytext=(cx_axis, matrix_bottom),
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.0, mutation_scale=9), zorder=3)
    ax.annotate("", xy=(plot_x1 + AX_EXT + 1.0, cy_axis), xytext=(plot_x0 - 1.0, cy_axis),
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.0, mutation_scale=9), zorder=3)

    # —— 轴端极性 + 轴标题（均在空白带内，y 极性/标题移到左带、与底轴彻底隔离）——
    edge_texts = []

    def _stack(txt):   # 正立竖排：逐字成行，避免中文躺倒 90°
        return "\n".join(txt[:1]) if len(txt) == 1 else "\n".join(list(txt))

    # y 轴：标题 + 极性词都放左侧带（竖排正立），顶端=high、底端=low
    ax.text(X0 + 3.0, cy_axis, _stack(axes["y"]["label"]), ha="center", va="center",
            fontsize=Q_LABEL_PT, color=INK, zorder=5, linespacing=1.05)
    ax.text(X0 + 12.0, matrix_top + row_h * 0.5, _stack(axes["y"]["high"]), ha="center", va="center",
            fontsize=Q_POL_PT, color=INK, zorder=5, linespacing=1.05)
    ax.text(X0 + 12.0, matrix_bottom - row_h * 0.5, _stack(axes["y"]["low"]), ha="center", va="center",
            fontsize=Q_POL_PT, color=INK, zorder=5, linespacing=1.05)
    # x 轴：低/高 落在底轴左右端，轴标题居中下方
    ax.text(plot_x0, matrix_bottom + 2.8, axes["x"]["low"], ha="left", va="top",
            fontsize=Q_POL_PT, color=INK, zorder=5)
    ax.text(plot_x1, matrix_bottom + 2.8, axes["x"]["high"], ha="right", va="top",
            fontsize=Q_POL_PT, color=INK, zorder=5)
    ax.text(cx_axis, matrix_bottom + 2.8, axes["x"]["label"], ha="center", va="top",
            fontsize=Q_LABEL_PT, color=INK, zorder=5)

    meta = {
        "engine": "grid",
        "canvas_in": [round(W_mm / MM_PER_IN, 2), round(H_mm / MM_PER_IN, 2)],
        "canvas_mm": [round(W_mm, 1), round(H_mm, 1)],
        "aspect_ratio": round(W_mm / max(H_mm, 1e-6), 2),
        "boxes": {cells[i][0]: [round(v[0], 2), round(v[1], 2), round(v[2], 2), round(v[3], 2)]
                  for i, v in enumerate(box_list)},
        "box_list": box_list,
        "edges_drawn": 0,
        "edge_crossings": 0,
    }
    return fig, ax, node_texts, edge_texts, meta
