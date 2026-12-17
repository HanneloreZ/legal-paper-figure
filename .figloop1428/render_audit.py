import json, os, sys, subprocess, shutil
from pathlib import Path
REPO = Path("/Users/zhangxiaohan/.qwenworkcn/workspace/2026-12-11/mxhigtx6ny8ozjsh/repo-stage")
SC = REPO / "skills" / "legal-paper-figure" / "scripts"
sys.path.insert(0, str(SC))
import framework_gv as GV
from PIL import Image
PY = sys.executable
OUT = REPO / ".figloop1428"
EX = REPO / "examples"

FRAMEWORKS = {
    "complex": "sample_governance_complex.json",
    "clean": "sample_governance_clean.json",
    "semantic": "sample_governance_semantic.json",
    "layered": "sample_review_framework.json",
    "swimlane": "sample_governance_swimlane.json",
    "quad": "sample_quadrant_matrix.json",
}

def run(args):
    return subprocess.run([PY] + args, capture_output=True, text=True, cwd=str(REPO))

results = {}
for name, spec in FRAMEWORKS.items():
    d = OUT / name
    shutil.rmtree(d, ignore_errors=True)
    r = run([str(SC / "render_framework_svg.py"), str(EX / spec), "--out-dir", str(d),
             "--print-width-mm", "150", "--renderer", "grid", "--min-font-pt", "7.5"])
    summ = d / "framework_summary.json"
    if not summ.exists():
        results[name] = {"PASS": False, "err": "no summary", "rc": r.returncode, "stderr": (r.stderr or "")[-200:]}
        continue
    m = json.loads(summ.read_text(encoding="utf-8"))
    lf = m.get("layout_feedback", {})
    ps = m.get("print_size", {})
    w = ps.get("figure_width_mm", 0); mf = ps.get("min_font_pt", 0)
    eng = m.get("layout_engine")
    # svg overlap
    svgp = d / "framework.svg"
    svgov = -1; svgsrc = None
    if svgp.exists():
        svgov, smp = GV.svg_text_overlaps(svgp.read_text(encoding="utf-8"))
    # aspect from png
    png = d / "framework.png"; ar = None
    if png.exists():
        iw, ih = Image.open(png).size; ar = iw / ih
    ok = (eng == "grid" and 149 <= w <= 150.6 and mf >= 7.5
          and lf.get("box_overlaps") == 0 and lf.get("text_overflow") == 0
          and lf.get("text_overlaps") == 0 and lf.get("clean") is True
          and svgov == 0 and ar is not None and 0.9 <= ar <= 2.2)
    results[name] = {"PASS": ok, "eng": eng, "w": round(w, 1), "minfont": mf,
                     "boxov": lf.get("box_overlaps"), "ovf": lf.get("text_overflow"),
                     "txov": lf.get("text_overlaps"), "svgov": svgov,
                     "aspect": round(ar, 2) if ar else None, "xcross": lf.get("edge_crossings")}

# empirical
for name, ctype in (("bar", "stacked_bar"), ("table", "table")):
    d = OUT / name
    shutil.rmtree(d, ignore_errors=True)
    args = [str(SC / "render_empirical_chart.py"), str(EX / "sample_empirical_cases.csv"),
            "--chart-type", ctype, "--title", "校验", "--x-col", "年份", "--y-col", "频数",
            "--group-col", "裁判结果", "--unit", "件", "--out-dir", str(d),
            "--print-width-mm", "150"]
    if ctype == "stacked_bar":
        args.append("--percent")
    r = run(args)
    summ = None
    for cand in ("stats_summary.json", "chart_summary.json"):
        if (d / cand).exists():
            summ = json.loads((d / cand).read_text(encoding="utf-8")); break
    png = d / "chart.png"; ar = None
    if png.exists():
        iw, ih = Image.open(png).size; ar = iw / ih
    lf = (summ or {}).get("layout_feedback", {})
    svgp = d / "chart.svg"; svgov = -1
    if svgp.exists():
        svgov, _ = GV.svg_text_overlaps(svgp.read_text(encoding="utf-8"))
    print(f"--- {name} rc={r.returncode} keys={list((summ or {}).keys())}")
    if r.returncode != 0:
        results[name] = {"PASS": False, "rc": r.returncode, "stderr": (r.stderr or "")[-250:]}
    else:
        # empirical: require clean svg overlap=0; table aspect may exceed (non-blocking note)
        ok = svgov == 0 and (lf.get("clean", True) if lf else True) and png.exists()
        results[name] = {"PASS": bool(ok), "aspect": round(ar, 2) if ar else None, "svgov": svgov,
                         "lf": lf}

print(json.dumps(results, ensure_ascii=False, indent=2))
