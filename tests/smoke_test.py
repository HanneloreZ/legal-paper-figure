"""仓库冒烟测试：脱敏拦截、确定性渲染、交付核对、工作台无绘图代码。

运行：python tests/smoke_test.py
全部通过输出 PASS 并以 0 退出；任何失败以 1 退出。
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "legal-paper-figure" / "scripts"
EXAMPLES = ROOT / "examples"
failures = []


def check(name, condition, detail=""):
    status = "OK " if condition else "NO "
    print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(name)


def run(args, **kwargs):
    return subprocess.run([sys.executable] + args, capture_output=True, text=True, **kwargs)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="lpf-smoke-"))
    print(f"工作目录：{tmp}\n")

    # 1. 脱敏预检：正常样本通过
    r = run([str(SCRIPTS / "validate_and_mask.py"),
             str(EXAMPLES / "sample_empirical_cases.csv"), "--mode", "check"])
    check("脱敏预检：脱敏样本通过", r.returncode == 0)

    # 2. 脱敏预检：含真实案号的样本被阻断
    bad = tmp / "bad.csv"
    bad.write_text("年份,案号,频数\n2023,(2023)京01民初123号,10\n", encoding="utf-8")
    r = run([str(SCRIPTS / "validate_and_mask.py"), str(bad), "--mode", "check"])
    check("脱敏预检：真实案号被阻断", r.returncode == 3 and "E_PRIVACY" in r.stderr)

    # 3-5. 三类代表性渲染
    cases = [
        ("trend_line", str(EXAMPLES / "sample_empirical_cases.csv"),
         ["--x-col", "年份", "--y-col", "频数", "--group-col", "裁判结果"], "chart"),
        ("stacked_bar", str(EXAMPLES / "sample_empirical_cases.csv"),
         ["--x-col", "年份", "--y-col", "频数", "--group-col", "裁判结果", "--percent"], "chart"),
        ("framework_layered", str(EXAMPLES / "sample_review_framework.json"), [], "framework"),
    ]
    for name, data, extra, stem in cases:
        out = tmp / name
        cmd = [str(SCRIPTS / ("render_framework_svg.py" if stem == "framework"
                              else "render_empirical_chart.py")), data]
        if stem == "chart":
            cmd += ["--chart-type", name, "--title", "冒烟测试", "--x-col", extra[1],
                    "--y-col", extra[3], "--unit", "件"]
            if "--group-col" in extra:
                cmd += ["--group-col", extra[5]]
            if "--percent" in extra:
                cmd.append("--percent")
        cmd += extra + ["--out-dir", str(out), "--print-width-mm", "150"]
        r = run(cmd)
        produced = out.exists() and (out / f"{stem}.png").exists() and (out / f"{stem}.svg").exists()
        check(f"渲染 {name}", r.returncode == 0 and produced, (r.stderr or "").strip()[-90:])

        # 6. 交付核对：自动项零未通过
        if produced:
            c = run([str(SCRIPTS / "delivery_check.py"), str(out)])
            verdict = (c.stdout or "").splitlines()[0] if c.stdout else ""
            check(f"交付核对 {name}", c.returncode == 0, verdict[:60])

    # 7. 字号达标（150mm 版芯）
    stats = tmp / "trend_line" / "stats_summary.json"
    if stats.exists():
        data = json.loads(stats.read_text(encoding="utf-8"))
        pt = data.get("print_size", {}).get("min_font_pt_at_target")
        check("150mm 版芯有效字号 ≥ 9pt", pt is not None and pt >= 9, f"实测 {pt}pt")

    # 8. 文字审计与图面一致（无幻影刻度）
    audit = tmp / "trend_line" / "text_audit.json"
    if audit.exists():
        listed = set(json.loads(audit.read_text(encoding="utf-8"))["all_text"])
        import xml.etree.ElementTree as xmltree
        svg = xmltree.parse(tmp / "trend_line" / "chart.svg").getroot()
        shown = {"".join(node.itertext()) for node in svg.findall(".//{*}text")}
        check("文字清单与 SVG 图面一致", not (listed - shown) and not (shown - listed),
              f"清单独有: {sorted(listed - shown)[:3]}；图面独有: {sorted(shown - listed)[:3]}")

    # 9. 工作台不含绘图代码
    r = run([str(SCRIPTS / "build_workbench.py"), "--out", str(tmp / "wb.html")])
    content = (tmp / "wb.html").read_text(encoding="utf-8") if (tmp / "wb.html").exists() else ""
    hits = re.findall(r"getContext|drawImage|appendChild|<canvas", content)
    check("工作台无绘图代码", r.returncode == 0 and not hits, f"命中 {hits}")

    # 10. 仓库内禁二进制
    binaries = [p.name for p in ROOT.rglob("*") if p.is_file()
                and p.suffix.lower() in {".png", ".jpg", ".pdf", ".zip", ".csv"}
                and "examples" not in p.parts]
    check("仓库无二进制文件（examples 的 CSV 除外）", not binaries, str(binaries[:4]))

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'PASS — 全部通过' if not failures else 'FAIL — ' + '、'.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
