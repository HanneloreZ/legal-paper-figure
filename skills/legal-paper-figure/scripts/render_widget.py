"""把一次渲染结果变成「图＋编辑面板」组件（Gemini Canvas 式的对话内编辑窗口）。

用法：
    python scripts/render_widget.py out/图1 --out panel.html

生成自包含 HTML：左侧成品图（base64 内嵌），右侧与本次渲染对应的编辑控件，
改动即时重写渲染命令与参数。**页面不含绘图代码**（无 canvas/getContext），
图片是静态展示；所有修改以「参数 + 命令」输出，渲染仍由 Python 脚本执行。
"""
import argparse
import base64
import json
from pathlib import Path


def load(path):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def select(items, selected):
    return "".join(f'<option value="{esc(v)}"{" selected" if v == selected else ""}>{esc(t)}</option>'
                   for v, t in items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out_dir", help="渲染输出目录")
    parser.add_argument("--out", default="panel.html")
    args = parser.parse_args()

    root = Path(args.out_dir)
    png = root / "chart.png"
    if not png.exists():
        png = root / "framework.png"
    if not png.exists():
        raise SystemExit("E_INPUT 目录内没有成品 PNG")
    summary = load(root / "stats_summary.json") or load(root / "framework_summary.json")
    audit = load(root / "text_audit.json") or {}
    delivery = load(root / "delivery_check.json") or {}

    chart_type = str(summary.get("chart_type", "unknown"))
    is_framework = chart_type.startswith("framework")
    ps = summary.get("print_size") or {}
    fonts = summary.get("fonts") or {}
    cols = summary.get("columns") or {}
    data_file = summary.get("data_file") or (Path(str(delivery.get("target") or root)).name + ".csv")

    x_col = cols.get("x_col") or ""
    group_col_recorded = cols.get("group_col") or ""
    y_col = cols.get("y_col") or ""
    if not x_col:
        for cell in summary.get("cells") or []:
            if cell.get("x"):
                x_col = str(cell.get("x"))
                break
    group_names = sorted({str(c.get("group")) for c in summary.get("cells") or []} - {"样本"})
    if not group_col_recorded and len(group_names) == 1:
        group_col_recorded = group_names[0]
    if not y_col or y_col.startswith("（"):
        y_col = summary.get("unit") or "值"
    width_mm = int(ps.get("target_width_mm") or 150)
    font_scale = float(summary.get("font_scale") or 1.0)
    ramp = "coolink" if summary.get("palette") and summary["palette"][:1] != ["#1f1f1f"] else "cprint"
    cjk_default = "auto"
    for key in ("songti", "fangsong", "kaiti"):
        if key in (fonts.get("chinese") or "").lower():
            cjk_default = key
            break
    dpi = 600 if (root / "chart.png").exists() and "600" in json.dumps(ps) else 300

    params = {
        "is_framework": is_framework,
        "chart_type": chart_type,
        "data_file": data_file + (".csv" if "." not in data_file else ""),
        "x_col": x_col, "y_col": y_col,
        "group_col": group_col_recorded,
        "unit": summary.get("unit") or "件",
        "percent": bool(summary.get("percent_denominator")),
        "title": str(summary.get("title") or ""),
        "source": str(summary.get("source") or ""),
        "period": str(summary.get("period") or ""),
        "scope": str(summary.get("scope") or ""),
        "cjk": cjk_default, "font_scale": font_scale, "ramp": ramp,
        "width_mm": width_mm, "dpi": dpi,
    }
    png_b64 = base64.b64encode(png.read_bytes()).decode("ascii")

    auto = delivery.get("auto") or []
    auto_ok = delivery.get("auto_passed", sum(1 for a in auto if a["passed"]))
    auto_no = delivery.get("auto_failed", sum(1 for a in auto if not a["passed"]))
    manual = delivery.get("manual_pending") or []

    checks_html = "".join(
        f'<div class="row"><span class="tag {"ok" if a["passed"] else "no"}">'
        f'{"通过" if a["passed"] else "未过"}</span>'
        f'<div class="body">{esc(a["item"])}<div class="meta">{esc(a["evidence"])}</div></div></div>'
        for a in auto) or ('<div class="row"><span class="tag pend">人工</span>'
                           '<div class="body">尚无 delivery_check.json，先运行 delivery_check.py</div></div>')
    manual_html = "".join(
        f'<div class="row"><span class="tag pend">人工</span>'
        f'<div class="body">{esc(m["item"])}<div class="meta">{esc(m["how"])}</div></div></div>'
        for m in manual)

    cjk_opts = select([("songti", "宋体"), ("fangsong", "仿宋"), ("kaiti", "楷体"), ("auto", "自动")],
                      params["cjk"])
    fs_opts = select([("1.0", "标准"), ("1.15", "放大一档"), ("1.3", "放大两档")], str(font_scale))
    ramp_opts = select([("cprint", "黑白灰（C 刊印刷）"), ("coolink", "低饱和冷墨蓝")], ramp)
    w_opts = select([("150", "150mm"), ("155", "155mm"), ("170", "170mm")], str(width_mm))
    dpi_opts = select([("300", "300 DPI"), ("600", "600 DPI")], str(dpi))

    page = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>配图编辑面板</title><style>
*{box-sizing:border-box}
body{margin:0;padding:22px;background:#fafafa;color:#1f1f1f;
 font-family:"Songti SC","SimSun",serif;font-size:14px;line-height:1.6}
h1{font-size:17px;margin:0 0 12px}
img{width:100%;border:1px solid #e0e0dc;border-radius:8px;background:#fff}
.wrap{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(290px,.9fr);gap:20px;max-width:1240px;margin:0 auto}
.panel{background:#fff;border:1px solid #e3e3e0;border-radius:10px;padding:16px}
.sec{font-size:12px;font-weight:600;color:#6b6b6b;margin:14px 0 8px;padding-left:8px;border-left:3px solid #1f1f1f}
label{display:block;font-size:12px;color:#6b6b6b;margin:8px 0 4px}
select,input{width:100%;padding:8px 10px;border:1px solid #d4d4d0;border-radius:7px;
 font:inherit;font-size:13px;background:#fff;color:#1f1f1f}
.row{display:flex;align-items:flex-start;gap:8px;padding:5px 0;border-bottom:1px solid #f0f0ee;font-size:13px}
.tag{flex:none;font-size:11px;padding:1px 7px;border-radius:5px}
.ok{background:#e8f3ea;color:#256d34;border:1px solid #cfe6d5}
.no{background:#fbeaea;color:#a33;border:1px solid #f0d5d5}
.pend{background:#fdf5e6;color:#8a6d1f;border:1px solid #f0e2c4}
.meta{font-size:11.5px;color:#8a8a8a;margin-top:2px}
.btn{margin-top:14px;width:100%;padding:10px;background:#1f1f1f;color:#fff;border:none;
 border-radius:8px;font:inherit;font-size:14px;cursor:pointer}
.btn2{background:#fff;color:#1f1f1f;border:1px solid #1f1f1f;margin-top:8px}
pre{background:#f5f5f3;border:1px solid #e3e3e0;border-radius:8px;padding:10px;
 font-size:11.5px;white-space:pre-wrap;word-break:break-all}
@media (max-width:900px){.wrap{grid-template-columns:1fr}}
</style></head><body><div class="wrap">
<div><h1>__TITLE__</h1><img src="data:image/png;base64,__PNG__" alt="成品图"></div>
<div class="panel">
<div class="sec">图型与数据</div>
<label>图型</label><select id="tpl"><option>__CHART__</option></select>
<label>横轴列</label><select id="x"><option>__X__</option></select>
<label>分组列</label><select id="g"><option>__G__</option></select>
<div class="sec">呈现方式</div>
<label>构成模式</label><select id="pct">__PCT__</select>
<label>条形方向</label><select id="dir">__DIR__</select>
<label>读数标注</label><select id="vals">__VALS__</select>
<label>多序列拆分</label><select id="mult">__MULT__</select>
<div class="sec">版式与印刷</div>
<label>中文字体</label><select id="cjk">__CJK__</select>
<label>字号档</label><select id="fs">__FS__</select>
<label>色阶</label><select id="ramp">__RAMP__</select>
<label>版芯宽</label><select id="w">__W__</select>
<label>位图分辨率</label><select id="dpi">__DPI__</select>
<div class="sec">交付核对（__AUTOOK__ 项通过 / __AUTON__ 项未过）</div>
__CHECKS__
__MANUAL__
<div class="sec">调整后的命令</div>
<pre id="cmd">—</pre>
<button class="btn" onclick="copy()">复制调整后的命令</button>
<div class="meta" style="margin-top:8px">改动只体现在命令与参数上；图形始终由 Python 脚本确定性渲染，页面不含绘图代码。</div>
</div></div></body>
<script>
const P = __PARAMS__;
function cmd(){
 const fw = P.is_framework;
 const base = fw
   ? `python3 scripts/render_framework_svg.py chart.json --font-scale ${P.font_scale} --print-width-mm ${v("w")} --dpi ${v("dpi")} --out-dir out/新图`
   : `python3 scripts/render_empirical_chart.py ${P.data_file} --chart-type ${v("tpl").value || P.chart_type}` +
     ` --title "${P.title || "〔待填图题〕"}" --x-col ${v("x").value || P.x_col} --y-col ${P.y_col}` +
     (P.group_col ? ` --group-col ${v("g").value || P.group_col}` : "") +
     ` --unit ${P.unit}` +
     (v("pct").value ? " --percent" : "") +
     (v("dir").value ? ` --horizontal --sort desc` : "") +
     (v("vals").value ? ` ${v("vals").value}` : "") +
     (v("mult").value ? ` ${v("mult").value}` : "") +
     (P.source ? ` --source "${P.source}"` : "") +
     (P.period ? ` --period "${P.period}"` : "") +
     (P.scope ? ` --scope "${P.scope}"` : "");
 return base +
   ` --cjk-style ${v("cjk").value} --font-scale ${v("fs").value} --palette-preset ${v("ramp").value}` +
   ` --print-width-mm ${v("w").value} --dpi ${v("dpi").value}`;
}
function v(id){return document.getElementById(id);}
function upd(){v("cmd").textContent = cmd();}
function copy(){navigator.clipboard.writeText(cmd());}
document.querySelectorAll("select").forEach(s=>s.addEventListener("change",upd));
upd();
</script></body></html>"""

    page = (page
            .replace("__TITLE__", esc(params["title"]) or "未命名图")
            .replace("__PNG__", png_b64)
            .replace("__CHART__", esc(chart_type))
            .replace("__X__", esc(x_col) or "—")
            .replace("__G__", esc(group_names[0] if group_names else "—"))
            .replace("__PCT__", select([("", "频数"), ("--percent", "占比（%）")],
                                       "--percent" if params["percent"] else ""))
            .replace("__DIR__", select([("", "纵向柱"), ("--horizontal", "横向条（长名称）")], ""))
            .replace("__VALS__", select([("", "不标注"), ("--show-values", "柱顶/条末数值")], ""))
            .replace("__MULT__", select([("", "同图多系列"), ("--small-multiples", "小多图面板")], ""))
            .replace("__CJK__", cjk_opts)
            .replace("__FS__", fs_opts)
            .replace("__RAMP__", ramp_opts)
            .replace("__W__", w_opts)
            .replace("__DPI__", dpi_opts)
            .replace("__AUTOOK__", str(auto_ok))
            .replace("__AUTON__", str(auto_no))
            .replace("__CHECKS__", checks_html)
            .replace("__MANUAL__", manual_html)
            .replace("__PARAMS__", json.dumps(params, ensure_ascii=False)))

    Path(args.out).write_text(page, encoding="utf-8")
    print("OK", args.out, f"（{round(len(page) / 1024)} KB，含内嵌成品图、编辑控件与核对结论）")
    return 0


if __name__ == "__main__":
    main()
