"""L1 → L2 投影：把 IRGraph 转成各引擎族的强校验 Spec。

M1 实现：
- to_timeline(g)  → layout=timeline 引擎输入（事实/程序时间轴），端到端可渲。
- to_matrix_spec(g) → 争议焦点矩阵的 MatrixSpec（数据层，渲染器 M2 接）。
其余 RelationGraphSpec/TreeSpec 在 M2 补。每个投影都保留 source_span 引用以便红点回跳。
"""
from __future__ import annotations
from typing import Dict, Any, List
from intake_ir import IRGraph


def to_timeline(g: IRGraph, axis: str = "event") -> Dict[str, Any]:
    """事件节点按 meta.date 升序排成水平时间轴。axis='event'|'procedure'。"""
    evs = [n for n in g.nodes if n.type in ("event",) and (axis == "event" or n.kind == "procedure")]
    evs.sort(key=lambda n: str(n.meta.get("date", "")))
    layers, nodes, edges = [], [], []
    prev = None
    for i, n in enumerate(evs):
        sec_label = n.section or n.id
        sec = f"s{len(layers)}" if sec_label not in [l["label"] for l in layers] \
            else next(l["id"] for l in layers if l["label"] == sec_label)
        if sec not in [l["id"] for l in layers]:
            layers.append({"id": sec, "label": sec_label})
        nodes.append({"id": n.id, "label": n.label, "section": sec, "type": "process"})
        if prev:
            edges.append({"from": prev, "to": n.id, "kind": "flow"})
        prev = n.id
    return {"layout": "timeline", "title": g.title or "案件事实时间轴",
            "source": g.case.get("citation", "作者绘制"),
            "layers": layers, "nodes": nodes, "edges": edges}


def to_matrix_spec(g: IRGraph) -> Dict[str, Any]:
    """争议焦点矩阵：行=焦点(issue)，列=[原告主张,被告抗辩,法院认定,法条依据]。
    仅产出数据 Spec，渲染由 M2 的 MatrixSpec 引擎负责。"""
    cols = ["原告主张", "被告抗辩", "法院认定", "法条依据"]
    rows = []
    for iss in [n for n in g.nodes if n.type == "issue"]:
        rows.append({
            "issue": iss.label,
            "cells": {c: iss.meta.get(c, "") for c in cols},
            "outcome": iss.meta.get("outcome", "待定"),
            "source_span": iss.source_span,
            "confidence": iss.confidence, "status": iss.status,
        })
    return {"spec": "MatrixSpec", "title": "争议焦点矩阵", "columns": cols, "rows": rows,
            "case": g.case}


def to_relation_spec(g: IRGraph) -> Dict[str, Any]:
    """当事人-关系图（超图：带角色/从属性标签的边）。数据 Spec，渲染 M2。"""
    nodes = [{"id": n.id, "label": n.label, "role": n.kind, "source_span": n.source_span}
             for n in g.nodes if n.type == "party"]
    ids = {n["id"] for n in nodes}
    edges = [{"from": e.src, "to": e.dst, "rel": e.rel, "role": e.meta.get("role", ""),
              "subordinate": bool(e.meta.get("subordinate", False))}
             for e in g.edges if e.src in ids and e.dst in ids]
    return {"spec": "RelationGraphSpec", "title": "法律关系图", "nodes": nodes, "edges": edges}


def to_matrix_figure(g: IRGraph) -> Dict[str, Any]:
    """L1 → 可直接渲染的 layout=matrix JSON（争议焦点矩阵）。"""
    cols = ["原告主张", "被告抗辩", "法院认定", "法条依据", "结果"]
    rows = []
    for iss in [n for n in g.nodes if n.type == "issue"]:
        c = iss.meta
        rows.append({"issue": iss.label,
                     "cells": {k: c.get(k, "") for k in ["原告主张", "被告抗辩", "法院认定", "法条依据"]},
                     "outcome": c.get("outcome", "待定"), "source_span": iss.source_span})
    return {"layout": "matrix", "title": "争议焦点矩阵", "columns": cols, "rows": rows,
            "source": g.case.get("citation", "作者绘制")}


# 角色→泳道分层（法律关系的语义轴：主体身份决定它在哪一层）
_ROLE_SECTION = {
    "出借人": ("s_credit", "债权方"), "债权人": ("s_credit", "债权方"), "原告": ("s_credit", "债权方"),
    "借款人": ("s_debt", "债务方"), "债务人": ("s_debt", "债务方"), "被告": ("s_debt", "债务方"),
    "保证人": ("s_guar", "担保方"), "抵押人": ("s_guar", "担保方"), "出质人": ("s_guar", "担保方"),
    "第三人": ("s_third", "其他主体"),
}


def to_relation_projection(g: IRGraph) -> Dict[str, Any]:
    """[DRAFT/M2] L1→关系图投影。当前临时借 layout=governance 渲染，但关系三角(债权↔债务↔担保)在泳道引擎会产生悬空/重叠，未达门禁；需接专用 RelationGraphSpec 布局渲染器(见 PM spec §4 L2)。勿作成品交付。"""
    """
    by_party = {n.id: n for n in g.nodes if n.type == "party"}
    if not by_party:
        return {"layout": "governance", "title": "法律关系图", "source": "作者绘制",
                "groups": [], "nodes": [], "edges": []}
    section_order = ["s_credit", "s_debt", "s_guar", "s_third", "s_court"]
    labels = {"s_credit": "债权方", "s_debt": "债务方", "s_guar": "担保方",
              "s_third": "其他主体", "s_court": "裁判机关"}
    used = set()
    nodes_out = []
    for pid, n in by_party.items():
        if n.kind == "法院" or n.type == "court":
            sid = "s_court"
        else:
            sid = _ROLE_SECTION.get(n.kind or "", ("s_third", "其他主体"))[0]
        used.add(sid)
        nodes_out.append({"id": pid, "label": n.label, "section": sid,
                          "type": "actor" if sid != "s_court" else "output"})
    groups = [{"id": sid, "label": labels[sid]} for sid in section_order if sid in used]
    edges_out = []
    pids = set(by_party.keys())
    for e in g.edges:
        if e.src in pids and e.dst in pids and e.src != e.dst:
            sub = bool(e.meta.get("subordinate"))
            kind = "guide" if sub else "authorize"
            edges_out.append({"from": e.src, "to": e.dst, "label": e.rel[:6], "kind": kind})
    return {"layout": "governance", "title": "本案法律关系图",
            "source": g.case.get("citation", "作者绘制"),
            "description": "主体按债权/债务/担保分层，从属关系（担保）用虚线。",
            "groups": groups, "nodes": nodes_out, "edges": edges_out}
