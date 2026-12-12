"""生成本地参数工作台（HTML）。

边界：工作台**不绘图**。它只把作者的选择写成 chart.json / style.json，
并给出对应的渲染命令；图形始终由本技能的 Python 脚本确定性渲染，
因此不会出现浏览器即兴生成的数字或文字。

用法：
    python scripts/build_workbench.py --out workbench.html
    python scripts/build_workbench.py --data 表格.csv --out workbench.html \
        --preview out/chart.png          # 有上一版成品时，页面内显示实寸预览

参数说明：
    --data     读取该 CSV/TSV 表头，把列名做成下拉，避免手打错字段
    --preview  把指定 PNG 复制到工作台同目录并在页面中展示；重跑本命令即刷新
"""
import argparse
import csv
import json
from pathlib import Path
import shutil

DATA_TEMPLATES = [
    ("auto", "自动推荐（按列类型与数据形态判断）"),
    ("trend_line", "趋势折线（年度变化）"),
    ("stacked_bar", "堆叠柱（构成占比）"),
    ("grouped_bar", "分组柱（跨组比较）"),
    ("box_plot", "箱线（分布与离散度）"),
    ("sankey_flow", "桑基（流转与分流）"),
    ("heatmap", "灰度热力（交叉分布）"),
    ("pie", "饼图（单维构成 ≤6 类）"),
    ("table", "对照表（精确读数）"),
]
FRAMEWORK_TEMPLATES = [
    ("layered", "分层审查路径"),
    ("governance", "多主体治理架构"),
    ("swimlane", "角色×阶段泳道图"),
    ("quadrant", "四象限类型矩阵"),
    ("triad-dual-track", "构型预设：三极双轨互构"),
    ("crown-crescent", "构型预设：顶冠双列·外环约束"),
]
CJK = [("songti", "宋体"), ("fangsong", "仿宋"), ("kaiti", "楷体"), ("auto", "自动回退")]
RAMPS = [("cprint", "纯正黑白灰（C 刊印刷）"), ("coolink", "低饱和冷墨蓝（彩色投稿）")]
FONTS = [("1.0", "标准"), ("1.15", "放大一档"), ("1.3", "放大两档")]
WIDTHS = [("150", "单栏 150mm"), ("155", "单栏 155mm"), ("170", "通栏 170mm")]

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>法学配图参数工作台</title>
<style>
  body { font-family: "Songti SC", "SimSun", serif; margin: 26px; color: #1f1f1f; background: #fff; }
  h1 { font-size: 19px; margin: 0 0 4px; }
  h2 { font-size: 14px; margin: 22px 0 8px; border-left: 3px solid #1f1f1f; padding-left: 8px; }
  .note { font-size: 12.5px; color: #595959; margin-bottom: 14px; }
  .grid { display: grid; grid-template-columns: repeat(3, minmax(200px, 1fr)); gap: 12px 18px; }
  label { display: block; font-size: 12.5px; margin-bottom: 3px; color: #333; }
  select, input[type=text], textarea { width: 100%; box-sizing: border-box; padding: 6px 8px;
    font: inherit; font-size: 12.5px; border: 1px solid #bfbfbf; background: #fff; }
  textarea { min-height: 190px; font-family: ui-monospace, Menlo, monospace; font-size: 12px; }
  .row { margin-top: 16px; display: flex; gap: 8px; flex-wrap: wrap; }
  button { font: inherit; font-size: 12.5px; padding: 7px 12px; border: 1px solid #1f1f1f;
    background: #fff; cursor: pointer; }
  button.primary { background: #1f1f1f; color: #fff; }
  pre { background: #f5f5f3; border: 1px solid #d5d3cc; padding: 10px; font-size: 12px;
    white-space: pre-wrap; word-break: break-all; }
  .hint { font-size: 12px; color: #595959; margin-top: 5px; }
  #preview { margin-top: 10px; max-width: 100%; border: 1px solid #d5d3cc; }
  .off { display: none; }
</style>
</head>
<body>
<h1>法学配图参数工作台</h1>
<div class="note">本页面只生成参数与命令，不绘图。图形由本地 Python 脚本确定性渲染，
所以不会出现模型即兴编造的数字或文字。</div>

<h2>一、图型</h2>
<div class="grid">
  <div><label>类别</label><select id="kind">
    <option value="data">数据实证图（需数据表）</option>
    <option value="framework">框架 / 流程图（结构 JSON）</option>
  </select></div>
  <div><label>图型 / 构型</label><select id="template"></select></div>
  <div><label>图题（≤64 字）</label><input type="text" id="title" placeholder="如：规范性文件司法审查分层路径"></div>
</div>

<h2 id="dataBlock">二、数据与口径</h2>
<div class="grid">
  <div><label>数据文件</label><input type="text" id="dataFile" value="__DATA_FILE__"></div>
  <div><label>横轴列 --x-col</label><select id="xCol">__X_OPTIONS__</select></div>
  <div><label>数值列 --y-col</label><select id="yCol">__Y_OPTIONS__</select></div>
  <div><label>分组列 --group-col</label><select id="gCol">__G_OPTIONS__</select></div>
  <div><label>计量单位 --unit</label><input type="text" id="unit" value="件"></div>
  <div><label>图号（可留空）</label><input type="text" id="figNo" placeholder="如 3"></div>
</div>

<h2>三、图面选项</h2>
<div class="grid">
  <div><label>构成模式</label><select id="percent">
    <option value="off">频数（绝对数）</option><option value="on">占比（仅堆叠柱）</option></select></div>
  <div><label>条形方向</label><select id="horizontal">
    <option value="off">纵向柱</option><option value="on">横向条（长名称）</option></select></div>
  <div><label>排序</label><select id="sort">
    <option value="none">按输入顺序</option><option value="desc">由大到小</option>
    <option value="asc">由小到大</option></select></div>
  <div><label>多序列处理</label><select id="multiples">
    <option value="off">同图多系列</option><option value="on">拆同构小多图面板</option></select></div>
  <div><label>读数标注</label><select id="values">
    <option value="off">不标注</option><option value="on">柱顶/条末标数值</option></select></div>
  <div><label>其他标注</label><select id="extras">
    <option value="none">无</option><option value="median">箱线标中位数</option>
    <option value="steps">热力图分档图例</option><option value="totals">桑基节点合计</option></select></div>
  <div><label>图注关注类别 --focus</label><input type="text" id="focus" placeholder="留空＝描述最高组合"></div>
  <div><label>关注横轴取值 --focus-x</label><input type="text" id="focusX" placeholder="如 2024"></div>
  <div><label>外围系统虚线域</label><select id="boundary">
    <option value="on">显示（虚线框标域外主体）</option><option value="off">不显示</option></select></div>
</div>

<h2>四、版式与印刷</h2>
<div class="grid">
  <div><label>中文字体风格</label><select id="cjk">__CJK_OPTIONS__</select></div>
  <div><label>字号档位</label><select id="fontScale">__FONT_OPTIONS__</select></div>
  <div><label>色阶</label><select id="ramp">__RAMP_OPTIONS__</select></div>
  <div><label>自定义色板（填了则覆盖色阶）</label><input type="text" id="palette" placeholder="#1f1f1f,#595959,#999999"></div>
  <div><label>图号 --figure-number</label><input type="text" id="figNo" placeholder="留空＝排版时再编号"></div>
  <div><label>版面宽度</label><select id="width"><option value="wide">通栏（默认）</option><option value="single">单栏</option></select></div>
  <div><label>计数方式</label><select id="countRows"><option value="off">按数值列求和</option><option value="on">每行计一个观察单位</option></select></div>
  <div><label>西文缺 Times 时</label><select id="latinFallback"><option value="off">阻断并提示装字体</option><option value="on">允许回退（须复核）</option></select></div>
  <div><label>目标版芯宽</label><select id="widthMm">__WIDTH_OPTIONS__</select></div>
  <div><label>位图分辨率</label><select id="dpi">
    <option value="300">300 DPI（默认）</option><option value="600">600 DPI（高清）</option></select></div>
  <div><label>实寸自检</label><select id="selfCheck">
    <option value="off">不需要</option><option value="on">输出 self_check.png</option></select></div>
  <div><label>SVG 文字</label><select id="svgMode">
    <option value="none">真文字（Word 可改字）</option><option value="path">字形轮廓（归档）</option></select></div>
  <div><label>输出目录</label><input type="text" id="outDir" value="out/图1"></div>
</div>

<h2>五、来源注与正文口径</h2>
<div class="grid">
  <div><label>资料来源</label><input type="text" id="source" placeholder="如：作者基于裁判文书网检索样本自制"></div>
  <div><label>样本区间 --period</label><input type="text" id="period" placeholder="如：2021—2025年"></div>
  <div><label>清洗与纳入口径 --scope</label><input type="text" id="scope" placeholder="如：每件申诉仅计一次，三类结果互斥穷尽"></div>
</div>

<h2>六、结构 JSON（框架 / 流程图用）</h2>
<textarea id="json"></textarea>
<div class="hint">数据图无需该文件；框架图的骨架会随上方控件<b>实时改写</b>；一旦手动编辑过此处内容，切换控件不再覆盖。<span id="dirty"></span></div>

<div class="row">
  <button onclick="loadPreset()">载入所选构型骨架</button>
  <button onclick="saveJson()">下载 chart.json</button>
  <button onclick="saveStyle()">下载 style.json</button>
  <button class="primary" onclick="copyCmd()">复制渲染命令</button>
  <button onclick="copyPre()">复制脱敏预检命令</button>
</div>

<h2>渲染命令</h2>
<pre id="cmd"></pre>
<div class="hint" id="summary">—</div>
<h2>预览</h2>
__PREVIEW_BLOCK__

<script>
const PRESETS = __PRESET_JSON__;
const DATA_T = __DATA_TEMPLATES__;
const FRAME_T = __FRAMEWORK_TEMPLATES__;
const el = document.getElementById.bind(document);

function syncTemplates() {
  const framework = el("kind").value === "framework";
  const list = framework ? FRAME_T : DATA_T;
  el("template").innerHTML = list.map(t => `<option value="${t[0]}">${t[1]}</option>`).join("");
  el("dataBlock").classList.toggle("off", framework);
  refresh();
}

function styleObj() {
  const s = {
    cjk_style: el("cjk").value,
    font_scale: parseFloat(el("fontScale").value),
    palette_preset: el("ramp").value,
    palette: el("palette").value.trim(),
    print_width_mm: parseFloat(el("widthMm").value),
    dpi: parseInt(el("dpi").value, 10),
    svg_text_mode: el("svgMode").value,
    boundary_visible: el("boundary").value === "on"
  };
  if (el("palette").value.trim()) s.palette = el("palette").value.trim();
  return s;
}

function command() {
  const s = styleObj();
  const out = el("outDir").value || "out/图";
  let common = ` --print-width-mm ${s.print_width_mm} --dpi ${s.dpi} --font-scale ${s.font_scale}` +
    ` --cjk-style ${s.cjk_style} --svg-text-mode ${s.svg_text_mode} --out-dir ${out}`;
  common += s.palette ? ` --palette "${s.palette}"` : ` --palette-preset ${s.palette_preset}`;
  if (el("selfCheck").value === "on") common += ` --self-check-mm ${s.print_width_mm}`;
  if (el("figNo").value.trim()) common += ` --figure-number ${el("figNo").value.trim()}`;
  if (el("width").value === "single") common += " --width single";
  if (el("countRows").value === "on") common += " --count-rows";
  if (el("latinFallback").value === "on") common += " --allow-latin-fallback";
  if (el("kind").value === "framework") {
    return `python scripts/render_framework_svg.py chart.json${common}`;
  }
  const t = el("template").value;
  let cmd = `python scripts/render_empirical_chart.py ${el("dataFile").value || "数据表.csv"}`;
  if (t === "auto") cmd += " --auto";
  else cmd += ` --chart-type ${t}`;
  cmd += ` --title "${el("title").value || "〔待填图题〕"}"`;
  if (t !== "table") cmd += ` --x-col ${el("xCol").value}`;
  else cmd += ` --x-col ${el("xCol").value} --group-col ${el("gCol").value}`;
  if (t !== "table" && t !== "heatmap") cmd += ` --y-col ${el("yCol").value}`;
  else cmd += ` --y-col ${el("yCol").value}`;
  if (["stacked_bar", "grouped_bar", "heatmap", "sankey_flow", "table"].includes(t) && el("kind").value === "data") {
    if (t !== "table") cmd += ` --group-col ${el("gCol").value}`;
  }
  cmd += ` --unit ${el("unit").value || "件"}`;
  if (el("percent").value === "on") cmd += " --percent";
  if (el("horizontal").value === "on") cmd += ` --horizontal --sort ${el("sort").value}`;
  if (el("multiples").value === "on") cmd += " --small-multiples";
  if (el("values").value === "on") cmd += " --show-values";
  const extra = el("extras").value;
  if (extra === "median") cmd += " --show-median";
  if (extra === "steps") cmd += " --legend-steps";
  if (extra === "totals") cmd += " --show-totals";
  if (el("focus").value.trim()) cmd += ` --focus ${el("focus").value.trim()}`;
  if (el("focusX").value.trim()) cmd += ` --focus-x ${el("focusX").value.trim()}`;
  if (el("source").value.trim()) cmd += ` --source "${el("source").value.trim()}"`;
  if (el("period").value.trim()) cmd += ` --period "${el("period").value.trim()}"`;
  if (el("scope").value.trim()) cmd += ` --scope "${el("scope").value.trim()}"`;
  return cmd + common;
}

function preflight() {
  return `python scripts/validate_and_mask.py ${el("dataFile").value || "数据表.csv"} --mode check`;
}

let jsonDirty = false;

function refresh() {
  if (!jsonDirty) syncSkeleton();          // 未手改时，控件变化实时重写骨架
  el("cmd").textContent = command();
  const s = styleObj();
  const sm = el("summary");
  if (sm) sm.textContent =
    `图型 ${el("template").value}｜中文 ${s.cjk_style}｜字号 ×${s.font_scale}｜` +
    (s.palette ? "自定义色板" : "色阶 " + s.palette_preset) +
    `｜版芯 ${s.print_width_mm}mm｜${s.dpi} DPI｜虚线域 ${s.boundary_visible ? "显示" : "隐藏"}` +
    (el("figNo").value.trim() ? `｜图号 ${el("figNo").value.trim()}` : "");
}

function skeleton() {
  const key = el("template").value;
  let body = PRESETS[key] || PRESETS["layered"];
  const clone = JSON.parse(JSON.stringify(body));
  ["groups", "layers"].forEach(k => {
    const list = clone[k] || [];
    if (el("boundary").value === "off") list.forEach(g => delete g.boundary);
    else if (list.length && !list.some(g => g.boundary)) {
      list[list.length - 1].boundary = true;   // 默认把最后一个分区标为域外，可再手改
    }
  });
  if (el("title").value) clone.title = el("title").value;
  if (el("source").value) clone.source = el("source").value;
  return clone;
}

function syncSkeleton() { el("json").value = JSON.stringify(skeleton(), null, 2); }

function loadPreset() { jsonDirty = false; syncSkeleton(); refresh(); }

function save(name, text) {
  const blob = new Blob([text], {type: "application/json;charset=utf-8"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name; a.click();
  URL.revokeObjectURL(a.href);
}
function saveJson() {
  try { JSON.parse(el("json").value); } catch (e) { alert("结构 JSON 语法有误：" + e.message); return; }
  save("chart.json", el("json").value);
}
function saveStyle() { save("style.json", JSON.stringify(styleObj(), null, 2)); }
function copyCmd() { navigator.clipboard.writeText(command()).then(() => alert("命令已复制")); }
function copyPre() { navigator.clipboard.writeText(preflight()).then(() => alert("预检命令已复制")); }

el("json").addEventListener("input", () => { jsonDirty = true; el("dirty").textContent = "（已手改，切换控件不再覆盖；点「载入所选构型骨架」可恢复）"; refresh(); });
el("kind").addEventListener("change", syncTemplates);
["template", "cjk", "fontScale", "ramp", "widthMm", "dpi", "selfCheck", "svgMode", "boundary",
 "percent", "horizontal", "sort", "multiples", "values", "extras", "xCol", "yCol", "gCol",
 "dataFile", "unit", "title", "source", "period", "scope", "focus", "focusX", "figNo",
 "palette", "width", "countRows", "latinFallback"]
  .forEach(id => el(id).addEventListener("change", refresh));
syncTemplates();
loadPreset();
</script>
</body>
</html>
"""

LAYERED = {
    "layout": "layered", "title": "", "source": "【待补依据】",
    "layers": [{"id": "l1", "label": "第一层"}, {"id": "l2", "label": "第二层"}],
    "nodes": [{"id": "n1", "label": "节点一", "section": "l1"},
              {"id": "n2", "label": "节点二", "section": "l2"}],
    "edges": [{"from": "n1", "to": "n2", "label": "条件"}],
}


def read_headers(path):
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        return []
    sep = "\t" if p.suffix.lower() == ".tsv" else ","
    with p.open(encoding="utf-8-sig", newline="") as f:
        return [c.strip() for c in next(csv.reader(f, delimiter=sep), [])]


def classify(path):
    """按样例值把列分成数值列与类别列，用于给 x/y/group 合理默认值。"""
    if not path or not Path(path).exists():
        return [], []
    sep = "\t" if Path(path).suffix.lower() == ".tsv" else ","
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=sep)
        headers = [c.strip() for c in next(reader, [])]
        samples = list(zip(*[next(reader, []) for _ in range(20)])) if headers else []
    numeric, categorical = [], []
    for index, name in enumerate(headers):
        column = [row[index] for row in samples if index < len(row)]
        def is_num(value):
            try:
                float(str(value).replace(",", ""))
                return True
            except ValueError:
                return False
        hits = sum(is_num(v) for v in column)
        (numeric if column and hits >= max(1, len(column) * 0.8) else categorical).append(name)
    return numeric, categorical


def options(headers, selected=None):
    if not headers:
        return '<option value="">（未读取到列名，请手填）</option>'
    return "\n".join(
        f'    <option value="{h}"{" selected" if h == selected else ""}>{h}</option>'
        for h in headers)


def build(out, data_file, preview, presets):
    headers = read_headers(data_file)
    numeric, categorical = classify(data_file)
    year_like = next((h for h in categorical if h in {"年份", "年度", "日期"}), categorical[0] if categorical else "")
    x_default = year_like
    y_default = numeric[0] if numeric else (categorical[-1] if categorical else "")
    g_default = next((h for h in categorical if h != x_default), "")
    preview_block = ""
    if preview and Path(preview).exists():
        target = Path(out).with_name("workbench_preview.png")
        shutil.copyfile(preview, target)
        preview_block = (f'<img id="preview" src="{target.name}" alt="上一版渲染结果">'
                         '<div class="hint">重跑同一条 build_workbench 命令即可刷新预览'
                         '（预览图由 Python 渲染产出，页面本身不绘图）。</div>')
    else:
        preview_block = '<div class="hint">尚无预览图。先执行渲染，再带 --preview out/chart.png 重新生成本页。</div>'

    html = (HTML
            .replace("__DATA_FILE__", data_file or "")
            .replace("__X_OPTIONS__", options(headers, x_default))
            .replace("__Y_OPTIONS__", options(headers, y_default))
            .replace("__G_OPTIONS__", options(headers, g_default))
            .replace("__CJK_OPTIONS__", "".join(f'<option value="{v}">{t}</option>' for v, t in CJK))
            .replace("__FONT_OPTIONS__", "".join(f'<option value="{v}">{t}</option>' for v, t in FONTS))
            .replace("__RAMP_OPTIONS__", "".join(f'<option value="{v}">{t}</option>' for v, t in RAMPS))
            .replace("__WIDTH_OPTIONS__", "".join(f'<option value="{v}">{t}</option>' for v, t in WIDTHS))
            .replace("__PREVIEW_BLOCK__", preview_block)
            .replace("__PRESET_JSON__", json.dumps(presets, ensure_ascii=False))
            .replace("__DATA_TEMPLATES__", json.dumps(DATA_TEMPLATES, ensure_ascii=False))
            .replace("__FRAMEWORK_TEMPLATES__", json.dumps(FRAMEWORK_TEMPLATES, ensure_ascii=False)))
    Path(out).write_text(html, encoding="utf-8")
    return {"out": out, "columns": len(headers), "preview": bool(preview_block.startswith("<img"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="workbench.html")
    parser.add_argument("--data", default=None, help="读取该 CSV/TSV 表头生成列下拉")
    parser.add_argument("--preview", default=None, help="上一版渲染 PNG，嵌入页面作实寸预览")
    args = parser.parse_args()
    try:
        import render_framework_svg as framework
        presets = dict(framework.PRESETS)
    except Exception:
        presets = {}
    presets.setdefault("layered", LAYERED)
    presets.setdefault("governance", {"layout": "governance", "title": "", "source": "【待补依据】",
                                      "groups": [{"id": "g1", "label": "主体一"}],
                                      "nodes": [{"id": "n1", "label": "动作", "section": "g1"}],
                                      "edges": []})
    presets.setdefault("swimlane", {"layout": "swimlane", "title": "", "source": "【待补依据】",
                                    "groups": [{"id": "r1", "label": "角色一"}],
                                    "phases": [{"id": "p1", "label": "阶段一"}, {"id": "p2", "label": "阶段二"}],
                                    "nodes": [{"id": "n1", "label": "动作", "section": "r1", "phase": "p1"}],
                                    "edges": []})
    presets.setdefault("quadrant", {"layout": "quadrant", "title": "", "source": "【待补依据】",
                                    "axes": {"x": {"label": "标准一", "low": "低", "high": "高"},
                                             "y": {"label": "标准二", "low": "低", "high": "高"}},
                                    "cells": [{"id": f"q{i}", "label": f"象限{i}", "items": ["条目"]}
                                              for i in range(1, 5)]})
    info = build(args.out, args.data, args.preview, presets)
    print("OK", info["out"], "| 列下拉:", info["columns"], "| 预览:", "有" if info["preview"] else "无")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
