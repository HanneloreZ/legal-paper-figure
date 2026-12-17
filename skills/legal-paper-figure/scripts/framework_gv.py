"""framework_gv.py — layered/governance 框架图：生成 Graphviz DOT 并直接渲染 SVG/PNG。

治本方案（与公开最佳实践一致）：graphviz 负责布局+连线绕障+分组（cluster）+按语义类型
的节点形状与关系线型；我们只生成 DOT、调用 dot 渲染、再对 SVG 轻后处理（绑 CJK 字体、
保留可编辑 <text>）。matplotlib 仅在无 dot 时兜底。

依赖：系统 graphviz（dot）。CJK 需系统装有 Noto Sans/Serif CJK 或 PingFang/宋体等。
"""
import json
import os
import re
import subprocess
from html import escape as hescape

import framework_layout as FL
import framework_style as FS

# graphviz 原生节点形状（按语义类型）
GV_NODE = {
    "actor":     ("box", "rounded,filled", "#ffffff"),
    "norm":      ("box", "filled", "#f1f0ec"),            # peripheries=2 双线
    "decision":  ("diamond", "filled", "#ffffff"),
    "output":    ("note", "filled", "#eef1f4"),              # 折角=产出/交付物（扁平，学术插图一致风格）
    "mechanism": ("hexagon", "filled", "#f5f4f0"),
    "external":  ("box", "rounded,filled,dashed", "#fafafa"),
    "process":   ("box", "filled", "#ffffff"),
}
# graphviz 关系线型（按 kind）：style, penwidth, arrowhead, constraint
GV_EDGE = {
    "authorize": ("solid", "1.3", "normal", True),
    "guide":     ("dashed", "0.9", "normal", False),
    "link":      ("dashed", "0.9", "normal", False),
    "supervise": ("solid", "0.9", "dot", True),
    "file":      ("dotted", "0.9", "normal", False),
    "feedback":  ("dashed", "0.9", "normal", False),
    "flow":      ("solid", "1.0", "normal", True),
}


def _node_label(label, items, expand, font_pt=11):
    """有子条目且 expand → HTML 表格标签（主标题加粗 + 子项），否则纯文本（\\n 换行）。"""
    if items and expand:
        rows = "".join(f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="{font_pt-2.5}" COLOR="#333333">· {hescape(it)}</FONT></TD></TR>'
                       for i, it in enumerate(items))
        return (f'<<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="2" CELLPADDING="1">'
                f'<TR><TD><B><FONT POINT-SIZE="{font_pt}">{hescape(label)}</FONT></B></TD></TR>'
                f'{rows}</TABLE>>')
    return '"' + "\\n".join(FL.wrap_label(label, max_w_pt=110.0, font_pt=11)).replace('"', '\\"') + '"'


def build_dot(mode, sections, nodes, edges, boundaries, title="", fontname="Noto Sans CJK SC",
              splines="polyline"):
    """生成 DOT 源码。nodes: {id:(section,label,type,meta)}；edges: [(s,d,label,kind)]。
    swimlane 以"角色=cluster、rankdir=LR"表达泳道语义。
    默认 splines=polyline（含 HTML 表格标签时唯一稳定、且 0 重叠）。
    splines=ortho 仅在无 HTML 展开标签时才走直角；若带标签则拆为 s→标签节点→d。
    注意：graphviz ortho 与 HTML-like 标签不兼容会静默降级，故 ortho 为实验性。"""
    rankdir = "LR" if mode == "swimlane" else "TB"
    lines = ["digraph G {",
             '  graph [rankdir=%s, splines=%s, newrank=true, concentrate=false, '
             'nodesep=0.7, ranksep=1.15, margin=0.25, pad=0.12, '
             'fontname="%s", label=""];' % (rankdir, splines, fontname),
             '  node  [fontname="%s", fontsize=11, penwidth=0.8, margin="0.20,0.13"];' % fontname,
             '  edge  [fontname="%s", fontsize=9, color="#40403a", penwidth=1.0, arrowsize=0.8, '
             'labeldistance=1.1, decorate=false];' % fontname]

    # 分组 cluster（治理图/分层带的语义分区）
    if sections:
        for si, (sid, stitle) in enumerate(sections.items()):
            dashed = sid in boundaries
            style = "rounded,filled,dashed" if dashed else "rounded,filled"
            fill = "#fcfcfb" if dashed else "#f5f4f0"
            edge_c = "#a9a7a0" if dashed else "#d8d6cd"
            lines.append(f'  subgraph cluster_{sid} {{ label="{stitle}"; style="{style}"; '
                         f'fillcolor="{fill}"; color="{edge_c}"; fontsize=10.5; labeljust="l"; '
                         f'labelloc="t"; margin=0.22; ')
            for nid, (sec, label, ntype, nmeta) in nodes.items():
                if sec != sid:
                    continue
                lines.append("    " + _node_line(nid, label, ntype, nmeta))
            lines.append("  }")
    else:
        for nid, (sec, label, ntype, nmeta) in nodes.items():
            lines.append("  " + _node_line(nid, label, ntype, nmeta))

    # 边：按 kind 设线型；ortho 下带标签边拆为 s→标签节点→d（直角且不压线），polyline 用内联 label
    lbl_seq = 0
    for s, d, lab, kind in edges:
        style, pw, ah, constraint = GV_EDGE.get(kind, GV_EDGE[FS.DEFAULT_EDGE_KIND])
        cons = "" if constraint else "constraint=false"
        base = 'color="#40403a", style=%s, penwidth=%s' % (style, pw)
        if lab and splines == "ortho":
            ln = "_el%d" % lbl_seq; lbl_seq += 1
            safe = lab.replace('"', '\\"')
            lines.append(f'  "{ln}" [label="{safe}", shape=none, margin=0, fixedsize=false, '
                         f'fontsize=9, fontname="{fontname}", color="#40403a"];')
            lines.append(f'  "{s}" -> "{ln}" [{base}, arrowhead=none{", " + cons if cons else ""}];')
            lines.append(f'  "{ln}" -> "{d}" [{base}, arrowhead={ah}{", " + cons if cons else ""}];')
        elif lab:
            lines.append(f'  "{s}" -> "{d}" [{base}, arrowhead={ah}, label="{lab.replace(chr(34), chr(92)+chr(34))}"'
                         f'{", " + cons if cons else ""}];')
        else:
            lines.append(f'  "{s}" -> "{d}" [{base}, arrowhead={ah}{", " + cons if cons else ""}];')

    lines.append("}")
    return "\n".join(lines)


def _node_line(nid, label, ntype, nmeta):
    shape, style, fill = GV_NODE.get(ntype, GV_NODE["process"])
    items = nmeta.get("lines") if isinstance(nmeta, dict) else None
    expand = bool(nmeta.get("expand")) if isinstance(nmeta, dict) else False
    lbl = _node_label(label, items, expand)
    extra = ""
    if ntype == "norm":
        extra = ", peripheries=2"          # 双线框=规范/依据
    if shape in ("diamond", "hexagon", "note"):
        style = "filled" + (",dashed" if ntype == "external" else "")
    return (f'"{nid}" [label={lbl}, shape={shape}, style="{style}", fillcolor="{fill}"{extra}];')


def render(dot_src, out_dir, basename="framework", dpi=300, timeout=15):
    """调用 graphviz 渲染 SVG + PNG。返回 {ok, svg_path, png_path, error}。"""
    from pathlib import Path
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    gv = out_dir / (basename + ".gv")
    gv.write_text(dot_src, encoding="utf-8")
    svg = out_dir / (basename + ".svg")
    png = out_dir / (basename + ".png")
    try:
        r1 = subprocess.run(["dot", f"-Tsvg", "-o", str(svg), str(gv)],
                            capture_output=True, text=True, timeout=timeout)
        if r1.returncode != 0:
            return {"ok": False, "error": r1.stderr.strip()[:300]}
        r2 = subprocess.run(["dot", f"-Tpng", f"-Gdpi={dpi}", "-o", str(png), str(gv)],
                            capture_output=True, text=True, timeout=timeout)
        return {"ok": True, "svg": svg, "png": png if r2.returncode == 0 else None,
                "png_err": (r2.stderr.strip()[:200] if r2.returncode else "")}
    except FileNotFoundError:
        return {"ok": False, "error": "no_dot"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def postprocess_svg(svg_text, fontname="Noto Sans CJK SC"):
    """轻后处理：CJK 字体 + 文字白色光晕（paint-order:stroke）注入 <svg> 根内，
    去除 graphviz 注释。光晕让连线在字形笔画后被遮断，消除"文字压线"，学术插图标准做法。"""
    svg_text = re.sub(r"<!--.*?-->\s*", "", svg_text, flags=re.S)
    style = ('<style>text{font-family:"%s","Songti SC",serif;'
             'paint-order:stroke;stroke:#ffffff;stroke-width:3px;'
             'stroke-linejoin:round;stroke-linecap:round;}</style>' % fontname)
    m = re.search(r"<svg\b[^>]*>", svg_text)
    if m:
        i = m.end()
        svg_text = svg_text[:i] + style + svg_text[i:]
    return svg_text


def svg_to_png(svg_path, png_path, dpi=300, timeout=20):
    """优先用 rsvg-convert 从（含光晕样式的）SVG 生成 PNG，使预览反映修复。
    返回 True 成功；无转换器或失败返回 False（调用方回退 dot 原生 PNG）。"""
    import shutil as _sh
    conv = _sh.which("rsvg-convert")
    if not conv:
        return False
    try:
        r = subprocess.run([conv, "--format=png", "--dpi-x", str(dpi),
                            "--dpi-y", str(dpi), "-o", str(png_path), str(svg_path)],
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0 and os.path.exists(str(png_path))
    except Exception:
        return False


def svg_texts(svg_text):
    """抽取 SVG 中所有 <text>/<tspan> 文本，供审计（与 matplotlib text_audit 同构）。"""
    out = []
    for m in re.finditer(r"<text[^>]*>(.*?)</text>", svg_text, re.S):
        s = re.sub(r"<[^>]+>", "", m.group(1)).replace("&amp;", "&").replace("&quot;", '"').strip()
        if s:
            out.append(s)
    return out


def svg_text_overlaps(svg_text, tol=1.0):
    """对 graphviz 真实输出的 <text> 做包围盒两两求交，返回 (重叠对数, 样例)。
    这是发布前"文字不得重叠"的硬校验（graphviz 路径专用，不依赖 matplotlib 摘要）。"""
    import xml.etree.ElementTree as _et
    try:
        root = _et.fromstring(svg_text)
    except _et.ParseError:
        return (-1, ["SVG 解析失败"])
    svg_ns = "{http://www.w3.org/2000/svg}"
    boxes = []
    for el in root.iter(svg_ns + "text"):
        def _prop(name):
            v = el.get(name)
            if v:
                return v
            st = el.get("style") or ""
            m = re.search(r"(?:^|;)\s*%s\s*:\s*([^;]+)" % name, st)
            return m.group(1).strip() if m else None
        try:
            x = float(el.get("x")); y = float(el.get("y"))
        except (TypeError, ValueError):
            continue
        fs_raw = _prop("font-size")
        if not fs_raw:
            # matplotlib 用 `font: 7.04px 'Family'` 简写，需从中取字号
            st = el.get("style") or ""
            mf = re.search(r"font:\s*(?:[A-Za-z0-9]+\s+)*([\d.]+)px", st)
            fs_raw = mf.group(1) if mf else "11"
        try:
            fs = float(re.sub(r"[^0-9.]", "", fs_raw) or 11)
        except (TypeError, ValueError):
            fs = 11.0
        anchor = _prop("text-anchor") or "start"
        content = (el.text or "").strip()
        if not content:
            continue
        cjk = any(ord(c) > 0x2e80 for c in content)
        w = len(content) * fs * (1.1 if cjk else 0.62)
        x0 = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x)
        boxes.append((content, (x0, y - fs * 0.85, x0 + w, y + fs * 0.28)))
    cnt = 0; sample = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i][1], boxes[j][1]
            ix = min(a[2], b[2]) - max(a[0], b[0]); iy = min(a[3], b[3]) - max(a[1], b[1])
            if ix > tol and iy > tol:
                cnt += 1
                if len(sample) < 6:
                    sample.append(f"「{boxes[i][0][:10]}」×「{boxes[j][0][:10]}」")
    return cnt, sample
