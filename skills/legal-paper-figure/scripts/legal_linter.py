"""法理 Linter：对 L1 IRGraph 跑最小规则集，返回可跳回原文的结构化告警。
M1 规则：金额算术对账 / 利息超 LPR4倍 / 保证期间起算冲突 / 越级备案 / source_span 缺失 / 请求权无抗辩。
每条告警带 source_span，前端可点红跳原文高亮——护城河第一优先级。"""
from __future__ import annotations
from typing import List, Dict, Any
from intake_ir import IRGraph

LPR4_DEFAULT = 14.8  # 2024 年 1 年期 LPR 3.7% × 4（示意，可换）


def lint(g: IRGraph) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    span_of = {n.id: n.source_span for n in g.nodes}

    # R1 金额对账：本金 + 利息 + 违约金 ≈ 判项合计（容差 1 元）
    claim = next((n for n in g.nodes if n.type == "claim" and "principal" in n.meta), None)
    verdict = next((n for n in g.nodes if n.type == "court" and "amount_total" in n.meta), None)
    if claim and verdict:
        total = (claim.meta.get("principal", 0) + claim.meta.get("interest", 0)
                 + claim.meta.get("penalty", 0))
        diff = abs(total - verdict.meta["amount_total"])
        if diff > 1:
            issues.append({"rule": "R1_AMOUNT_MISMATCH", "severity": "error",
                           "message": f"本金+利息+违约金={total:.2f} 与判项合计 {verdict.meta['amount_total']:.2f} 不符（差 {diff:.2f}）",
                           "source_span": verdict.source_span})

    # R2 LPR 上限
    if claim:
        rate = claim.meta.get("interest_rate")
        if rate is not None and rate > LPR4_DEFAULT:
            issues.append({"rule": "R2_LPR_OVER", "severity": "warn",
                           "message": f"约定利率 {rate}% 超过 LPR 4 倍上限 {LPR4_DEFAULT}%（法释〔2020〕27号）",
                           "source_span": claim.source_span})

    # R3 保证期间起算 ≥ 主债务履行期届满日
    for guar in [n for n in g.nodes if n.kind == "保证人"]:
        sp = guar.meta.get("guarantee_period_start")
        due = guar.meta.get("principal_due_date")
        if sp and due and str(sp) < str(due):
            issues.append({"rule": "R3_GUAR_PERIOD", "severity": "error",
                           "message": f"保证期间起算 {sp} 早于主债务到期 {due}，与《民法典》692 条冲突",
                           "source_span": guar.source_span})

    # R4 越级备案：人大常委会 → 政府 备案
    pc = {n.id: n for n in g.nodes if n.type == "party"}
    for e in g.edges:
        src, dst = pc.get(e.src), pc.get(e.dst)
        if src and dst and "人大常委会" in src.label and "人民政府" in dst.label and "备案" in e.rel:
            issues.append({"rule": "R4_FILING_LEVEL", "severity": "error",
                           "message": f"『{src.label}』向『{dst.label}』备案违宪/组织法",
                           "source_span": e.source_span})

    # R5 关键节点缺 source_span
    for n in g.nodes:
        if (n.source_span == [0, 0] or not n.source_span) and n.type in ("claim", "issue", "norm", "event"):
            issues.append({"rule": "R5_NO_SPAN", "severity": "warn",
                           "message": f"节点『{n.label}』缺 source_span，不可追溯", "refs": [n.id]})

    # R6 请求权无抗辩边
    claims = [n for n in g.nodes if n.type == "claim"]
    for c in claims:
        has_defense = any(e.dst == c.id and e.rel in ("抗辩", "反驳", "免责") for e in g.edges)
        if not has_defense and c.status == "inferred":
            issues.append({"rule": "R6_CLAIM_NO_DEFENSE", "severity": "warn",
                           "message": f"请求权『{c.label}』为推断项但无抗辩边", "source_span": c.source_span})

    return issues
