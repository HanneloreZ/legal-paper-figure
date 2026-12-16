# -*- coding: utf-8 -*-
"""D2 原生渲染（framework 图首选）。

为何引入：D2（terrastruct）单二进制、dagre/elk 双布局，ELK 给出干净的正交直角
连线且原生支持边标签；内置主题"现代简约、配色克制"，比 graphviz 默认更接近
学术/工程正式插图。视觉复核（layout=elk）评价"接近、比 graphviz 更现代"。

设计红线不变：LLM 只产出结构 JSON；本模块是确定性 Python，把结构映射成 D2 DSL
并交给 `d2` CLI 渲染，无任何数值臆造、无浏览器端绘制。
"""
import os
import re
import shutil
import subprocess

# 学术克制配色：以"角色/语义"区分，低饱和、可黑白打印。
# 每类: (fill, stroke, extra_style)
D2_NODE_STYLE = {
    "actor":     ("#fbfbf9", "#5b5b54"),
    "norm":      ("#f1f0ec", "#3a3a34"),   # 规范/依据：加粗描边
    "decision":  ("#ffffff", "#6b5d3f"),   # 判断：菱形，暖边
    "output":    ("#eef1f4", "#4a5a6a"),   # 产出/交付物
    "mechanism": ("#f5f4f0", "#6a6a5f"),   # 机制
    "external":  ("#fafafa", "#9a9a92"),   # 外部/待定：虚线边
    "process":   ("#ffffff", "#54544d"),
}
# 边 kind → (stroke, dash, 说明色)
D2_EDGE_STYLE = {
    "authorize": ("#40403a", 0),
    "guide":     ("#6b6b62", 3),
    "link":      ("#6b6b62", 3),
    "supervise": ("#6b6b62", 0),
    "file":      ("#7a7a70", 2),
    "feedback":  ("#8a5a4a", 3),
    "flow":      ("#40403a", 0),
}
DEFAULT_EDGE_KIND = "flow"

# 主题：0 = 现代默认（白底墨字），克制专业，黑白友好。
D2_THEME = 0


def has_d2():
    return shutil.which("d2") is not None


def _q(s):
    """D2 字符串安全加引号（中文/空格/标点一律带引号）。"""
    return '"%s"' % str(s).replace('"', "'")


def build_d2(mode, sections, nodes, edges, boundaries, title="", direction="down"):
    """把结构映射为 D2 DSL。
    nodes: {id:(section,label,type,meta)}；edges: [(s,d,label,kind)]；
    sections: {sid:stitle}；boundaries: 虚线分组 id 集合。"""
    if not has_d2():
        return None
    L = []
    L.append("vars: {")
    L.append("  d2-config: {")
    L.append("    layout-engine: elk")
    L.append("    theme: %d" % D2_THEME)
    L.append("    sketch: false")
    L.append("    pad: 24")
    L.append("  }")
    L.append("}")
    L.append("direction: %s" % direction)

    def _label_text(label, nmeta):
        if isinstance(nmeta, dict) and nmeta.get("expand") and nmeta.get("lines"):
            return label + "\\n" + "\\n".join("· " + x for x in nmeta["lines"])
        return label

    def _style_inline(ntype):
        fill, stroke = D2_NODE_STYLE.get(ntype, D2_NODE_STYLE["process"])
        extra = (" stroke-width: 2.2;" if ntype == "norm"
                 else (" stroke-dash: 4;" if ntype == "external" else " stroke-width: 1.4;"))
        if ntype == "decision":
            return "{ shape: diamond; style: { fill: %s; stroke: %s;%s } }" % (fill, stroke, extra)
        return "{ style: { fill: %s; stroke: %s; border-radius: 8;%s } }" % (fill, stroke, extra)

    fqid = {}  # nid -> 容器限定路径，供边正确引用，避免 D2 另建空节点
    placed = set()

    def emit_standalone(nid, sec, lab, ty, me):
        placed.add(nid)
        fqid[nid] = _q(nid)
        L.append("  %s: %s %s" % (_q(nid), _q(_label_text(lab, me)), _style_inline(ty)))

    if sections:
        for sid, stitle in sections.items():
            members = [(nid, (lab, ty, me)) for nid, (sec, lab, ty, me) in nodes.items() if sec == sid]
            if not members:
                continue
            dashed = sid in boundaries
            cstyle = "font-size: 16; bold: true;" + (" stroke-dash: 4;" if dashed else "")
            L.append("  %s: %s { style: { %s }" % (_q(sid), _q(stitle), cstyle))
            for nid, (lab, ty, me) in members:
                fqid[nid] = '%s.%s' % (_q(sid), _q(nid))
                L.append("    %s: %s %s" % (_q(nid), _q(_label_text(lab, me)), _style_inline(ty)))
                placed.add(nid)
            L.append("  }")
        # 未归入任何 section 的散节点
        for nid, (sec, lab, ty, me) in nodes.items():
            if nid not in placed:
                emit_standalone(nid, sec, lab, ty, me)
    else:
        for nid, (sec, lab, ty, me) in nodes.items():
            emit_standalone(nid, sec, lab, ty, me)

    # 边：用容器限定路径引用节点（否则 D2 会另建只显示 id 的空节点并连错）
    for s, d, lab, kind in edges:
        if s not in fqid or d not in fqid:
            continue  # 端点缺失则跳过，避免幻影节点
        stroke, dash = D2_EDGE_STYLE.get(kind, D2_EDGE_STYLE[DEFAULT_EDGE_KIND])
        head = "  %s -> %s" % (fqid[s], fqid[d])
        style_bits = "style: { stroke: %s;%s }" % (
            stroke, (" stroke-dash: %d;" % dash) if dash else "")
        if lab:
            L.append("%s: %s {\n    %s\n  }" % (head, _q(lab), style_bits))
        else:
            L.append("%s { %s }" % (head, style_bits))
    return "\n".join(L) + "\n"


DEFAULT_ELK_FLAGS = (
    "--elk-nodeNode=60",                # 同层节点最小水平间距（默认 20 → 60，缓解拥挤）
    "--elk-nodeNodeBetweenLayers=120",  # 层间垂直间距（默认 70 → 120，强化层级带与标签避让）
    "--elk-edgeEdge=30",                # 同层平行边间距（默认 10 → 30，复杂图不再挤叠）
    "--elk-edgeNode=50",                # 边-节点最小间隙（默认 40 → 50）
    "--elk-edgeEdgeBetweenLayers=60",   # 跨层平行边间距
    "--elk-feedbackEdges=true",         # 回边（如"退回补正"）绕主流程走 → 不穿主体、不制造长折返
    "--elk-mergeEdges=true",            # 同一对节点多边共用端点 → 减交叉、防标签拥挤
    "--elk-padding=[top=30,left=30,bottom=30,right=30]",  # 容器内边距（默认 50 → 30，更紧凑）
)


def render(d2_src, out_dir, basename="framework", scale=2, timeout=25,
           elk_flags=None):
    """调用 d2 渲染 SVG + PNG（layout=elk）。返回 {ok, svg, png, error}。
    elk_flags 覆盖默认（None=DEFAULT_ELK_FLAGS；空 tuple=不加）。"""
    from pathlib import Path
    if not has_d2():
        return {"ok": False, "error": "no_d2"}
    flags = list(DEFAULT_ELK_FLAGS if elk_flags is None else elk_flags)
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    d2f = out_dir / (basename + ".d2")
    d2f.write_text(d2_src, encoding="utf-8")
    svg = out_dir / (basename + ".svg")
    png = out_dir / (basename + ".png")
    try:
        r1 = subprocess.run(["d2", str(d2f), str(svg), "--layout", "elk",
                             "--theme", str(D2_THEME), "--pad", "24"] + flags,
                            capture_output=True, text=True, timeout=timeout)
        if r1.returncode != 0:
            return {"ok": False, "error": (r1.stderr or r1.stdout).strip()[:300]}
        r2 = subprocess.run(["d2", str(d2f), str(png), "--layout", "elk",
                             "--theme", str(D2_THEME), "--pad", "24",
                             "--scale", str(scale)] + flags,
                            capture_output=True, text=True, timeout=timeout)
        return {"ok": True, "svg": svg, "png": png if r2.returncode == 0 else None,
                "png_err": (r2.stderr.strip()[:200] if r2.returncode else "")}
    except FileNotFoundError:
        return {"ok": False, "error": "no_d2"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


if __name__ == "__main__":  # 最小自检
    demo_nodes = {"a": ("s1", "全国人大授权决定", "norm", {}),
                  "b": ("s1", "上海市人大", "actor", {}),
                  "c": ("s2", "浦东常委会", "process", {}),
                  "d": ("s2", "是否变通?", "decision", {})}
    demo_edges = [("a", "c", "授权", "authorize"), ("b", "c", "指导", "guide"),
                  ("c", "d", "", "flow")]
    src = build_d2("layered", {"s1": "授权来源", "s2": "立法主体"},
                   demo_nodes, demo_edges, set(), "demo")
    print(src)
