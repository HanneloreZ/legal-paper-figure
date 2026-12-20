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
