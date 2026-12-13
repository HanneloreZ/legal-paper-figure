#!/usr/bin/env python3
"""setup_environment.py — 法学配图运行环境自检与适配（纯本地，零联网安装建议离线给出）。

用法:
  python setup_environment.py                 # 只探测，输出诊断报告
  python setup_environment.py --install       # 缺失 Python 包时尝试 pip 安装（仅 matplotlib/pandas）
  python setup_environment.py --export-word   # 输出面向 Word/PDF 工作流的交付建议
退出码: 0=环境就绪; 1=存在缺失项(未加 --install); 2=安装失败。
"""
import argparse
import json
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

CJK_FONTS = {
    "Darwin": ["Songti SC", "PingFang SC", "STFangsong", "STSong"],
    "Windows": ["SimSun", "FangSong", "Microsoft YaHei"],
    "Linux": ["Noto Serif CJK SC", "Noto Serif CJK JP", "Noto Sans CJK SC",
                  "Noto Sans CJK JP", "WenQuanYi Zen Hei"],
}
FONT_INSTALL_HINT = {
    "Darwin": "macOS 系统自带 Songti SC / PingFang SC，通常无需安装。",
    "Windows": "Windows 系统自带 SimSun / FangSong，通常无需安装。",
    "Linux": "Ubuntu/Debian: sudo apt install fonts-noto-cjk fonts-noto-cjk-extra",
}
LATIN_FONTS = ["Times New Roman", "Times", "Nimbus Roman", "Liberation Serif", "DejaVu Serif"]


def probe_fonts():
    """不依赖 matplotlib 的轻量字体探测：扫描系统字体目录。"""
    found = set()
    dirs = {
        "Darwin": ["/System/Library/Fonts", "/Library/Fonts",
                   str(Path.home() / "Library/Fonts")],
        "Windows": [r"C:\Windows\Fonts"],
        "Linux": ["/usr/share/fonts", str(Path.home() / ".fonts"),
                  "/usr/local/share/fonts"],
    }.get(platform.system(), [])
    for d in dirs:
        p = Path(d)
        if p.is_dir():
            for f in p.rglob("*"):
                if f.suffix.lower() in (".ttf", ".otf", ".ttc"):
                    found.add(f.stem.lower())

    def norm(s):
        return s.lower().replace(" ", "").replace("-", "")

    stems = [s for s in found]

    def has(name):
        # 字体文件名常为 NotoSerifCJK-Regular.ttc，不含区域后缀；
        # 按字体族名匹配，避免已装 Noto CJK 却误报缺失。
        n = norm(name)
        for region in ("sc", "tc", "hk", "jp", "kr"):
            if n.endswith(region) and "cjk" in n:
                n = n[: -len(region)]
                break
        for stem in stems:
            st = norm(stem)
            for suffix in ("regular", "bold", "light", "medium", "thin", "black"):
                if st.endswith(suffix):
                    st = st[: -len(suffix)]
            if st.startswith(n) or n.startswith(st):
                return True
        return False
    cjk_ok = [n for n in CJK_FONTS.get(platform.system(), []) if has(n)]
    latin_ok = [n for n in LATIN_FONTS if has(n)]
    return cjk_ok, latin_ok


def probe():
    report = {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": sys.version.split()[0],
        "python_ok": sys.version_info >= (3, 9),
        "packages": {},
        "cjk_fonts": [], "latin_fonts": [], "word_pdf_targets": [],
    }
    for pkg in ("matplotlib", "pandas", "cairosvg"):
        try:
            mod = __import__(pkg)
            report["packages"][pkg] = getattr(mod, "__version__", "installed")
        except Exception:  # 含 OSError：cairosvg 已装但系统缺 cairo 原生库
            report["packages"][pkg] = None
    cjk, latin = probe_fonts()
    report["cjk_fonts"] = cjk
    report["latin_fonts"] = latin
    return report


def diagnose(report):
    missing = []
    if not report["python_ok"]:
        missing.append("Python ≥ 3.9")
    mpl = report["packages"]["matplotlib"]
    if mpl is None:
        missing.append('matplotlib（必需，pip install "matplotlib>=3.8,<3.11"）')
    else:
        try:
            ver = tuple(int(x) for x in str(mpl).split(".")[:2])
        except ValueError:
            ver = ()
        if ver and not ((3, 8) <= ver < (3, 11)):
            missing.append(f'matplotlib 版本 {mpl} 不在支持范围 >=3.8,<3.11 内')
    if not report["cjk_fonts"]:
        missing.append("任一中文字体（" + FONT_INSTALL_HINT.get(platform.system(), "") + "）")
    if not report["latin_fonts"]:
        missing.append("衬线西文字体（Times/Nimbus/Liberation 任一）")
    return missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--export-word", action="store_true")
    args = ap.parse_args()
    report = probe()
    missing = diagnose(report)

    print("=== legal-paper-figure 环境自检报告 ===")
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if args.install and any(m.startswith("matplotlib") for m in missing):
        print("\n[安装] 正在安装 matplotlib ...")
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "matplotlib>=3.8,<3.11"])
            report = probe()
            missing = diagnose(report)
        except subprocess.CalledProcessError:
            print('[失败] pip 安装失败，请手动执行: pip install "matplotlib>=3.8,<3.11"')
            sys.exit(2)

    if missing:
        print("\n[缺失] 以下环境项需处理：")
        for m in missing:
            print(f"  - {m}")
        print(f"\n字体安装参考: {FONT_INSTALL_HINT.get(platform.system(), '')}")
        print("目标文档环境适配建议：")
        print("  - Word 工作流：直接插入 300 DPI PNG；微调时打开同名 SVG（Word 2016+ 支持插入 SVG）。")
        print("  - LaTeX/PDF 工作流：使用 SVG/PDF 矢量版，字体以系统字体名引用。")
        print("  - Agent 工作流：传 render_params.json 给本 Skill 复渲染，勿手改 SVG 内数值文本。")
        sys.exit(1)

    print("\n[就绪] 环境满足本 Skill 全部渲染需求。")
    if args.export_word:
        print("Word/PDF 交付建议：投稿位图用 PNG(300DPI)；终稿排版建议嵌入 SVG 分层源以便期刊技术编辑调整。")
    Path(".legal_figure_audit.jsonl").open("a", encoding="utf-8").write(
        json.dumps({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "task_type": "env_check",
                    "template": "setup_environment", "desensitize_status": "not_applicable",
                    "output_paths": []}, ensure_ascii=False) + "\n")
    sys.exit(0)


if __name__ == "__main__":
    main()
