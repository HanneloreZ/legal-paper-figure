"""框架图布局回归：四种模式应无重叠/穿框，dot 可用则用 dot，缺 dot 走纯 Python 回退。"""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "skills" / "legal-paper-figure" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import framework_layout as FL

SAMPLES = {
    "layered": REPO / "examples" / "sample_review_framework.json",
    "swimlane": REPO / "examples" / "sample_governance_swimlane.json",
    "governance": REPO / "examples" / "sample_governance_complex.json",
    "semantic": REPO / "examples" / "sample_governance_semantic.json",
    "clean_gov": REPO / "examples" / "sample_governance_clean.json",
    "quadrant_matrix": REPO / "examples" / "sample_quadrant_matrix.json",
}

def importlib_has_d2():
    try:
        import framework_d2 as _D2
        return _D2.has_d2()
    except Exception:
        return False


def _render(struct_file, out, renderer=None):
    cmd = [sys.executable, str(SCRIPTS / "render_framework_svg.py"),
           str(struct_file), "--out-dir", str(out), "--print-width-mm", "150"]
    if renderer:
        cmd += ["--renderer", renderer]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO))

def test_four_modes_clean():
    quad = {"layout": "quadrant", "title": "矩阵",
            "axes": {"x": {"label": "横", "low": "低", "high": "高"},
                     "y": {"label": "纵", "low": "低", "high": "高"}},
            "cells": [{"id": "q1", "label": "高·低", "items": ["条目甲内容较长需要折行处理", "乙"]},
                      {"id": "q2", "label": "高·高", "items": ["丙"]},
                      {"id": "q3", "label": "低·低", "items": ["丁"]},
                      {"id": "q4", "label": "低·高", "items": ["戊很长很长很长很长", "己"]}],
            "source": "作者绘制"}
    tmp = REPO / ".fw_test_tmp"; shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir()
    gv_mode = {"layered", "governance", "semantic", "clean_gov"}
    try:
        qp = tmp / "quad.json"; qp.write_text(json.dumps(quad, ensure_ascii=False), encoding="utf-8")
        cases = dict(SAMPLES); cases["quadrant"] = qp
        for mode, f in cases.items():
            # graphviz 主路径（layered/governance）：引擎应为 graphviz、出 PNG、关系完整
            if mode in gv_mode:
                outg = tmp / (mode + "_gv")
                rg = _render(f, outg)
                assert rg.returncode == 0, f"{mode}(graphviz) 失败: {(rg.stderr or rg.stdout)[-160:]}"
                assert (outg / "framework.png").exists(), f"{mode}(graphviz) 无 PNG"
                mg = json.loads((outg / "framework_summary.json").read_text(encoding="utf-8"))
                n_edges = len(json.loads(Path(str(f)).read_text(encoding="utf-8")).get("edges", []))
                if FL.has_dot() or importlib_has_d2():
                    assert mg.get("layout_engine") in ("grid", "d2", "graphviz"), \
                        f"{mode} 未走矢量引擎: {mg.get('layout_engine')}"
                    assert len(mg.get("relations", [])) == n_edges, f"{mode} 矢量关系不全"
            # matplotlib 兜底路径：布局干净/文字不重叠/连线数契约
            out = tmp / mode
            r = _render(f, out, renderer="matplotlib")
            assert r.returncode == 0, f"{mode}(mpl) 失败: {(r.stderr or r.stdout)[-160:]}"
            assert (out / "framework.png").exists(), f"{mode}(mpl) 无 PNG"
            m = json.loads((out / "framework_summary.json").read_text(encoding="utf-8"))
            fb = m.get("layout_feedback", {})
            assert m.get("layout_engine") in ("dot", "python", "measured"), f"{mode} 引擎异常"
            advices = " ".join(fb.get("advice", []))
            assert fb.get("clean") or ("拆" in advices or "精简" in advices), \
                f"{mode} 既不干净也未给出改进建议: {fb.get('advice')}"
            assert fb.get("text_overlaps", 0) == 0, f"{mode} 文字重叠: {fb.get('advice')}"
            if mode in ("layered", "governance", "semantic"):
                n_edges = len(json.loads(Path(str(f)).read_text(encoding="utf-8")).get("edges", []))
                assert m.get("edges_drawn") == n_edges, \
                    f"{mode} 连线丢失: drawn={m.get('edges_drawn')} expect={n_edges}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_auto_split():
    import render_framework_svg as RF
    g = {"layout":"governance","title":"大", "groups":[{"id":f"s{i}","label":f"模块{i}"} for i in range(4)],
         "nodes":[{"id":f"n{j}","label":f"节点{j}","section":f"s{j//4}","type":"actor"} for j in range(14)],
         "edges":[{"from":f"n{j}","to":f"n{j+1}","kind":"flow"} for j in range(13)]}
    parts, cross = RF.split_parts(RF.parse(g), max_nodes=8)
    assert len(parts) >= 2, "14 节点应被拆分"
    total_nodes = sum(len(pt[2]) for pt in parts)
    assert total_nodes >= 14, "拆分不应丢节点"
    # 每份可独立再 parse 成合法结构
    for pt in parts:
        st = RF._tuple_to_struct(pt, 1, len(parts))
        RF.parse(st)  # 不抛异常即结构合法


def test_d2_no_text_overlap():
    """D2 主路径：真实 SVG 的 <text> 必须零重叠，且引擎应为 d2。"""
    if not importlib_has_d2():
        return
    import framework_gv as G, framework_d2 as D2
    for mode_key in ("semantic", "governance", "clean_gov", "layered"):
        out = REPO / f".d2ov_{mode_key}"; shutil.rmtree(out, ignore_errors=True)
        r = _render(SAMPLES[mode_key], out)
        assert r.returncode == 0, (r.stderr or r.stdout)[-160:]
        svg = (out / "framework.svg").read_text(encoding="utf-8")
        eng = json.loads((out / "framework_summary.json").read_text(encoding="utf-8")).get("layout_engine")
        c, smp = G.svg_text_overlaps(svg)
        assert eng in ("grid", "d2", "graphviz"), f"{mode_key} 矢量/网格默认应走 grid/d2/graphviz，实际 {eng}"
        assert c == 0, f"{mode_key} 矢量文字重叠 {c} 处 {smp[:3]}"
        shutil.rmtree(out, ignore_errors=True)


def test_graphviz_no_text_overlap():
    """graphviz 主路径：真实 SVG 的 <text> 必须零重叠（用户核心诉求的回归护栏）。"""
    if not FL.has_dot():
        return
    import framework_gv as G
    for mode_key in ("semantic", "governance", "clean_gov", "layered"):
        out = REPO / f".gvov_{mode_key}"; shutil.rmtree(out, ignore_errors=True)
        r = _render(SAMPLES[mode_key], out)
        assert r.returncode == 0, (r.stderr or r.stdout)[-160:]
        svg = (out / "framework.svg").read_text(encoding="utf-8")
        c, _ = G.svg_text_overlaps(svg)
        assert c == 0, f"{mode_key} graphviz 文字重叠 {c} 处"
        shutil.rmtree(out, ignore_errors=True)


def test_no_dot_fallback_no_overlap():
    """强制走纯 Python 回退，仍应无框重叠。"""
    d = json.loads((SAMPLES["governance"]).read_text(encoding="utf-8"))
    nodes = []
    for n in d["nodes"]:
        w, h, _ = FL.node_size_in(n["label"]); nodes.append((n["id"], n["label"], w, h))
    edges = [(e["from"], e["to"]) for e in d["edges"]]
    lay = FL.fallback_layered(nodes, edges)
    ps = list(lay["pos"].values())
    def ovl(a, b):
        ix = max(0, min(a[0]+a[2], b[0]+b[2]) - max(a[0], b[0]))
        iy = max(0, min(a[1]+a[3], b[1]+b[3]) - max(a[1], b[1]))
        return ix*iy
    assert all(ovl(ps[i], ps[j]) == 0 for i in range(len(ps)) for j in range(i+1, len(ps))), "回退布局有框重叠"

def test_lint_guidance():
    sys.path.insert(0, str(SCRIPTS))
    import render_framework_svg as RF
    # 富结构应高分、无"无连线"类硬伤
    rich = json.loads((SAMPLES["semantic"]).read_text(encoding="utf-8"))
    rep = RF.lint_structure(*[RF.parse(rich)[0], RF.parse(rich)])
    assert rep["score"] >= 85, rep
    # 无连线必须报警
    flat = {"layout":"governance","title":"t","groups":[{"id":"g","label":"组"}],
            "nodes":[{"id":"a","label":"甲","section":"g"}],"edges":[]}
    fp = RF.parse(flat)
    rep2 = RF.lint_structure(fp[0], fp)
    assert any("连线" in a for a in rep2["advice"]), rep2


if __name__ == "__main__":
    test_four_modes_clean(); test_auto_split(); test_d2_no_text_overlap(); test_graphviz_no_text_overlap(); test_no_dot_fallback_no_overlap(); test_lint_guidance()
    print("framework layout tests PASS  (dot available:", FL.has_dot(), ")")
