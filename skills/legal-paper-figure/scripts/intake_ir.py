"""legal-paper-figure · Intake 两层 IR（v1 原型）

L1 = Canonical Fact/Norm Graph（可溯源领域中间层，与版式无关）
L2 = Layout-Specific Projection（投影到现有/新增渲染引擎族的强校验 Spec）

设计要点（采纳 Gemini PM 评审）：
- 每个原子对象带 source_span / confidence / status，支撑"点红点跳原文"的可追溯护城河。
- L1 只回答"从原料抽出了什么、可不可信、出自哪句"；L2 回答"画成哪种图、怎么排版"。
- 不宣称"引擎零改"：L2 是分族投影，新图型走新 Spec（TimelineSpec/MatrixSpec/…）。
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Dict, Any, Tuple

NODE_TYPES = {"party", "event", "norm", "claim", "issue", "evidence", "relation", "metric", "court"}
STATUSES = {"confirmed", "inferred", "ambiguous"}


@dataclass
class Fact:
    id: str
    type: str                       # NODE_TYPES
    label: str
    section: Optional[str] = None   # 分组/阶段（时间轴段、焦点组）
    kind: Optional[str] = None      # 子类：party→原告/被告/保证人；norm→法条/司法解释…
    source_span: List[int] = field(default_factory=lambda: [0, 0])  # [start,end] 字符偏移
    confidence: float = 1.0         # 0..1
    status: str = "confirmed"       # STATUSES
    meta: Dict[str, Any] = field(default_factory=dict)  # 金额/日期/法条号/角色等


@dataclass
class Edge:
    src: str
    dst: str
    rel: str                        # "请求"/"担保"/"依据"/"反驳"/"导致"/"移送"…
    source_span: List[int] = field(default_factory=lambda: [0, 0])
    confidence: float = 1.0
    status: str = "confirmed"
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class IRGraph:
    """L1：事实/规范中间层。"""
    nodes: List[Fact] = field(default_factory=list)
    edges: List[Edge] = field(default_factory=list)
    source_text: str = ""           # 原文（供 source_span 回跳高亮）
    doc_type: str = "judgment"      # judgment|law|prose|table|manual
    role: str = "scholar"           # student|scholar|lawyer|judge
    case: Dict[str, Any] = field(default_factory=dict)  # 案由/审级/法院/案号/裁判日期
    title: str = ""
    warnings: List[str] = field(default_factory=list)   # Linter 注入

    def node(self, nid: str) -> Optional[Fact]:
        return next((n for n in self.nodes if n.id == nid), None)

    def by_type(self, t: str) -> List[Fact]:
        return [n for n in self.nodes if n.type == t]

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "IRGraph":
        nodes = [Fact(**{k: v for k, v in n.items() if k in Fact.__dataclass_fields__})
                 for n in d.get("nodes", [])]
        edges = [Edge(**{k: v for k, v in e.items() if k in Edge.__dataclass_fields__})
                 for e in d.get("edges", [])]
        return cls(nodes=nodes, edges=edges, source_text=d.get("source_text", ""),
                   doc_type=d.get("doc_type", "judgment"), role=d.get("role", "scholar"),
                   case=d.get("case", {}), title=d.get("title", ""))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_l1(g: IRGraph) -> List[str]:
    """L1 结构校验，返回问题列表（空=通过）。"""
    errs: List[str] = []
    ids = set()
    for n in g.nodes:
        if n.type not in NODE_TYPES:
            errs.append(f"E_IR_TYPE 未知节点类型 {n.type}（{n.id}）")
        if n.status not in STATUSES:
            errs.append(f"E_IR_STATUS 未知状态 {n.status}（{n.id}）")
        if not 0.0 <= n.confidence <= 1.0:
            errs.append(f"E_IR_CONF confidence 须在 0..1（{n.id}）")
        if n.id in ids:
            errs.append(f"E_IR_DUP 节点 ID 重复 {n.id}")
        ids.add(n.id)
        span = n.source_span
        if g.source_text and span and span != [0, 0] and span[1] > len(g.source_text):
            errs.append(f"E_IR_SPAN source_span 越界（{n.id}）")
    for e in g.edges:
        if e.src not in ids or e.dst not in ids or e.src == e.dst:
            errs.append(f"E_IR_EDGE 边端点无效 {e.src}->{e.dst}")
    if not g.nodes:
        errs.append("E_IR_EMPTY L1 无任何节点")
    return errs
