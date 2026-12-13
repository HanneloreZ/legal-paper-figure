"""仓库冒烟测试：脱敏拦截、确定性渲染、交付核对、工作台无绘图代码。

运行：python tests/smoke_test.py
全部通过输出 PASS 并以 0 退出；任何失败以 1 退出。

注意：所有子进程以 cwd=ROOT 运行，脚本内部 local_path 校验才能通过。
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "legal-paper-figure" / "scripts"
EXAMPLES = ROOT / "examples"
failures = []


def check(name, condition, detail=""):
    status = "OK " if condition else "NO "
    print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(name)


def run(args):
    """以 ROOT 为 cwd 运行脚本子进程。"""
    return subprocess.run([sys.executable] + args, capture_output=True, text=True, cwd=str(ROOT))


def main():
    # 保证可重复运行：先清空上一轮可能残留的临时目录
    import shutil
    shutil.rmtree(ROOT / ".smoke_test_tmp", ignore_errors=True)
    # 1. 脱敏预检：正常样本通过
    r = run([str(SCRIPTS / "validate_and_mask.py"),
             str(EXAMPLES / "sample_empirical_cases.csv"), "--mode", "check"])
    check("脱敏预检：脱敏样本通过", r.returncode == 0)

    # 2. 脱敏预检：含真实案号的样本被阻断（在仓库内创建临时坏文件）
    bad_dir = ROOT / ".smoke_test_tmp"
    bad_dir.mkdir(exist_ok=True)
    bad = bad_dir / "bad.csv"
    bad.write_text("年份,案号,频数\n2023,(2023)京01民初123号,10\n", encoding="utf-8")
    r = run([str(SCRIPTS / "validate_and_mask.py"), str(bad), "--mode", "check"])
    check("脱敏预检：真实案号被阻断", r.returncode == 3 and "E_PRIVACY" in r.stderr)

    # 3-5. 三类代表性渲染（使用仓库内相对路径，cwd=ROOT）
    cases = [
        ("trend_line", str(EXAMPLES / "sample_empirical_cases.csv"),
         ["--x-col", "年份", "--y-col", "频数", "--group-col", "裁判结果"], "chart"),
        ("stacked_bar", str(EXAMPLES / "sample_empirical_cases.csv"),
         ["--x-col", "年份", "--y-col", "频数", "--group-col", "裁判结果", "--percent"], "chart"),
        ("framework_layered", str(EXAMPLES / "sample_review_framework.json"), [], "framework"),
    ]
    for name, data, extra, stem in cases:
        out = ROOT / ".smoke_test_tmp" / name
        cmd = [str(SCRIPTS / ("render_framework_svg.py" if stem == "framework"
                              else "render_empirical_chart.py")), data]
        if stem == "chart":
            cmd += ["--chart-type", name, "--title", "冒烟测试",
                    "--x-col", extra[1], "--y-col", extra[3], "--unit", "件",
                    "--source", "合成样本，仅供测试", "--period", "2021—2026年",
                    "--scope", "每件仅计一次，类别互斥穷尽"]
            if "--group-col" in extra:
                cmd += ["--group-col", extra[5]]
            if "--percent" in extra:
                cmd.append("--percent")
        cmd += ["--out-dir", str(out), "--print-width-mm", "150"]
        r = run(cmd)
        produced = out.exists() and (out / f"{stem}.png").exists()
        check(f"渲染 {name}", r.returncode == 0 and produced,
              (r.stderr or "").strip()[-90:])

        # 交付核对
        if produced:
            c = run([str(SCRIPTS / "delivery_check.py"), str(out)])
            verdict = (c.stdout or "").splitlines()[0] if c.stdout else ""
            check(f"交付核对 {name}", "可进入人工核对" in verdict, verdict[:60])

    # 6. 字号达标（150mm 版芯）
    stats = ROOT / ".smoke_test_tmp" / "trend_line" / "stats_summary.json"
    if stats.exists():
        data = json.loads(stats.read_text(encoding="utf-8"))
        pt = data.get("print_size", {}).get("min_font_pt_at_target")
        check("150mm 版芯有效字号 ≥ 9pt", pt is not None and pt >= 9, f"实测 {pt}pt")

    # 7. 文字审计与图面一致
    audit = ROOT / ".smoke_test_tmp" / "trend_line" / "text_audit.json"
    if audit.exists():
        listed = set(json.loads(audit.read_text(encoding="utf-8"))["all_text"])
        import xml.etree.ElementTree as xmltree
        svg_path = ROOT / ".smoke_test_tmp" / "trend_line" / "chart.svg"
        if svg_path.exists():
            svg = xmltree.parse(svg_path).getroot()
            shown = {"".join(node.itertext()) for node in svg.findall(".//{*}text")}
            check("文字清单与 SVG 图面一致",
                  not (listed - shown) and not (shown - listed),
                  f"清单独有: {sorted(listed - shown)[:3]}；图面独有: {sorted(shown - listed)[:3]}")

    # 7.5 数值红线：刻度与数字不得被打可改 id（零数值幻觉的交互层保障）
    sb = ROOT / ".smoke_test_tmp" / "stacked_bar" / "chart.svg"
    if sb.exists():
        import xml.etree.ElementTree as _et
        _root = _et.parse(sb).getroot()
        idtexts = {"".join(g.itertext()).strip()
                   for g in _root.iter()
                   if g.get("id") and re.fullmatch(r"t\d+", g.get("id", ""))}
        bad = {t for t in idtexts if re.fullmatch(r"[-+]?[\d,.]+\s*%?", t)}
        check("刻度/数字未被打可改 id（数值不可手改）", not bad, f"违规 id 文字: {sorted(bad)[:5]}")

    # 7.6 渲染缓存：同参指纹一致、输入变则失效（不破坏 Python 渲染红线）
    sys.path.insert(0, str(SCRIPTS))
    try:
        import workbench_serve as wb
        csvp = str(EXAMPLES / "sample_empirical_cases.csv")
        k_cmd = [sys.executable, str(SCRIPTS / "render_empirical_chart.py"), csvp,
                 "--chart-type", "stacked_bar", "--out-dir", "x1"]
        k_cmd2 = [sys.executable, str(SCRIPTS / "render_empirical_chart.py"), csvp,
                  "--chart-type", "stacked_bar", "--out-dir", "x2"]
        check("缓存指纹忽略 out-dir 而稳定", wb.render_key(k_cmd) == wb.render_key(k_cmd2),
              f"{wb.render_key(k_cmd)} vs {wb.render_key(k_cmd2)}")
        k_pct = k_cmd + ["--percent"]
        check("改参数使缓存失效", wb.render_key(k_pct) != wb.render_key(k_cmd))
    except Exception as exc:
        check("缓存接口可用", False, repr(exc))
    finally:
        sys.path.remove(str(SCRIPTS))

    # 8. 工作台不含绘图代码
    r = run([str(SCRIPTS / "build_workbench.py"), "--out",
             str(ROOT / ".smoke_test_tmp" / "wb.html")])
    content = (ROOT / ".smoke_test_tmp" / "wb.html").read_text(encoding="utf-8") if (ROOT / ".smoke_test_tmp" / "wb.html").exists() else ""
    hits = [m for m in ["getContext", "drawImage", "appendChild", "<canvas"] if m in content]
    check("工作台无绘图代码", r.returncode == 0 and not hits, f"命中 {hits}")

    # 9. 仓库无二进制文件（仅扫 git 追踪文件，避免扫描 .git 与未入库产物）
    r = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=str(ROOT))
    tracked = r.stdout.strip().splitlines()
    bin_ext = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".mp4", ".xlsx"}
    binaries = [f for f in tracked if Path(f).suffix.lower() in bin_ext]
    check("仓库无二进制文件", not binaries, str(binaries[:4]))

    # 清理测试临时目录
    import shutil
    shutil.rmtree(bad_dir, ignore_errors=True)
    shutil.rmtree(ROOT / ".smoke_test_tmp", ignore_errors=True)

    print(f"\n{'PASS — 全部通过' if not failures else 'FAIL — ' + '、'.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
