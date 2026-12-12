"""生成一个本地参数工作台（HTML）。

设计边界：工作台**不画图**。它只把法学作者的选择（构型、字号档、色阶、
版芯宽、虚线域、图题与来源口径）写成 chart.json / style.json，并给出对应的
渲染命令；实际图形始终由本技能的 Python 脚本确定性渲染，避免浏览器即兴
生成带来的数值与文字失真。

用法：
    python scripts/build_workbench.py --out workbench.html
然后在浏览器打开该文件，编辑后按提示运行命令。
"""
import argparse
import json
from pathlib import Path

PRESETS = ["triad-dual-track", "crown-crescent", "layered", "governance", "swimlane", "quadrant"]
FONT_STEPS = [("1.0", "标准（默认）"), ("1.15", "放大一档"), ("1.3", "放大两档")]
RAMPS = [("cprint", "纯正黑白灰（C 刊印刷）"), ("coolink", "低饱和冷墨蓝（彩色投稿）")]
WIDTHS = [("150", "单栏 150mm"), ("155", "单栏 155mm"), ("170", "通栏 170mm")]

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>法学配图参数工作台</title>
<style>
  body { font-family: "Songti SC", "SimSun", serif; margin: 28px; color: #1f1f1f; background: #fff; }
  h1 { font-size: 20px; margin: 0 0 6px; }
  .note { font-size: 13px; color: #595959; margin-bottom: 18px; }
  .grid { display: grid; grid-template-columns: repeat(2, minmax(260px, 1fr)); gap: 14px 22px; }
  label { display: block; font-size: 13px; margin-bottom: 4px; }
  select, input[type=text], textarea { width: 100%; box-sizing: border-box; padding: 7px 9px;
    font: inherit; font-size: 13px; border: 1px solid #bfbfbf; background: #fff; }
  textarea { min-height: 220px; font-family: ui-monospace, Menlo, monospace; font-size: 12px; }
  .row { margin-top: 18px; display: flex; gap: 10px; flex-wrap: wrap; }
  button { font: inherit; font-size: 13px; padding: 8px 14px; border: 1px solid #1f1f1f;
    background: #fff; cursor: pointer; }
  button.primary { background: #1f1f1f; color: #fff; }
  pre { background: #f5f5f3; border: 1px solid #d5d3cc; padding: 12px; font-size: 12px;
    white-space: pre-wrap; word-break: break-all; }
  .hint { font-size: 12px; color: #595959; margin-top: 6px; }
</style>
</head>
<body>
<h1>法学配图参数工作台</h1>
<div class="note">本页面只负责把选择写成参数文件；图形由本地 Python 脚本确定性渲染，
因此不会出现浏览器即兴生成的数字或文字。</div>

<div class="grid">
  <div><label>图型 / 构型预设</label><select id="preset">__PRESET_OPTIONS__</select></div>
  <div><label>字号档位</label><select id="fontScale">__FONT_OPTIONS__</select></div>
  <div><label>色阶</label><select id="ramp">__RAMP_OPTIONS__</select></div>
  <div><label>目标版芯宽</label><select id="widthMm">__WIDTH_OPTIONS__</select></div>
  <div><label>位图分辨率</label><select id="dpi"><option value="300">300 DPI（默认）</option>
    <option value="600">600 DPI（高清印刷）</option></select></div>
  <div><label>外围系统虚线域</label><select id="boundary">
    <option value="on">显示（虚线框标域外主体）</option>
    <option value="off">不显示</option></select></div>
  <div><label>图题（≤64 字）</label><input type="text" id="title" placeholder="如：规范性文件司法审查分层路径"></div>
  <div><label>资料来源</label><input type="text" id="source" placeholder="如：作者基于裁判文书网检索样本自制"></div>
</div>

<div style="margin-top:18px"><label>结构 JSON（chart.json）</label><textarea id="json"></textarea>
  <div class="hint">可直接编辑节点与关系；字段约束见 references/chart-selection-matrix.md。</div></div>

<div class="row">
  <button class="primary" onclick="saveJson()">下载 chart.json</button>
  <button onclick="saveStyle()">下载 style.json</button>
  <button onclick="copyCmd()">复制渲染命令</button>
  <button onclick="loadPreset()">载入所选构型骨架</button>
</div>

<div style="margin-top:20px"><label>对应命令</label><pre id="cmd"></pre></div>

<script>
const PRESETS = __PRESET_JSON__;
const state = document.getElementById.bind(document);

function currentStyle() {
  return {
    cjk_style: "songti",
    font_scale: parseFloat(state("fontScale").value),
    palette_preset: state("ramp").value,
    print_width_mm: parseFloat(state("widthMm").value),
    dpi: parseInt(state("dpi").value, 10),
    boundary_visible: state("boundary").value === "on"
  };
}

function command() {
  const s = currentStyle();
  const layout = state("preset").value;
  const isFramework = ["triad-dual-track", "crown-crescent", "layered", "governance", "swimlane", "quadrant"]
    .includes(layout);
  const title = state("title").value || "〔待填图题〕";
  const source = state("source").value || "";
  if (!isFramework) {
    return "python scripts/render_empirical_chart.py 数据表.csv --chart-type " + layout +
      " --title \\"" + title + "\\" --x-col 类别 --y-col 件数 --group-col 分组 --unit 件" +
      " --print-width-mm " + s.print_width_mm + " --dpi " + s.dpi +
      " --font-scale " + s.font_scale + " --style-file style.json --out-dir out/图";
  }
  return "python scripts/render_framework_svg.py chart.json" +
    " --print-width-mm " + s.print_width_mm + " --dpi " + s.dpi +
    " --font-scale " + s.font_scale + " --self-check-mm " + s.print_width_mm +
    " --style-file style.json --out-dir out/框架图";
}

function refresh() { state("cmd").textContent = command(); }

function loadPreset() {
  const key = state("preset").value;
  const body = PRESETS[key] || {layout: "layered", title: state("title").value, groups: [], nodes: [], edges: []};
  const clone = JSON.parse(JSON.stringify(body));
  if (state("boundary").value === "off") {
    ["groups", "layers"].forEach(k => (clone[k] || []).forEach(g => delete g.boundary));
  }
  if (state("title").value) clone.title = state("title").value;
  if (state("source").value) clone.source = state("source").value;
  state("json").value = JSON.stringify(clone, null, 2);
  refresh();
}

function save(name, text) {
  const blob = new Blob([text], {type: "application/json;charset=utf-8"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

function saveJson() {
  try { JSON.parse(state("json").value); } catch (e) { alert("结构 JSON 语法有误：" + e.message); return; }
  save("chart.json", state("json").value);
}

function saveStyle() { save("style.json", JSON.stringify(currentStyle(), null, 2)); }

function copyCmd() {
  navigator.clipboard.writeText(command()).then(() => alert("命令已复制"));
}

["preset", "fontScale", "ramp", "widthMm", "dpi", "boundary", "title", "source"]
  .forEach(id => state(id).addEventListener("change", refresh));
loadPreset();
</script>
</body>
</html>
"""

EMPTY = {
    "layout": "layered", "title": "", "source": "",
    "layers": [{"id": "l1", "label": "第一层"}],
    "nodes": [{"id": "n1", "label": "节点", "section": "l1"}], "edges": [],
}


def build(out_path, preset_source):
    presets = dict(preset_source)
    presets["layered"] = presets.get("layered") or EMPTY
    html = (TEMPLATE
            .replace("__PRESET_OPTIONS__", "\n".join(
                f'    <option value="{name}">{name}</option>' for name in PRESETS))
            .replace("__FONT_OPTIONS__", "\n".join(
                f'    <option value="{v}">场域字号 ×{v}（{t}）</option>' for v, t in FONT_STEPS))
            .replace("__RAMP_OPTIONS__", "\n".join(
                f'    <option value="{v}">{t}</option>' for v, t in RAMPS))
            .replace("__WIDTH_OPTIONS__", "\n".join(
                f'    <option value="{v}">{t}</option>' for v, t in WIDTHS))
            .replace("__PRESET_JSON__", json.dumps(presets, ensure_ascii=False, indent=2)))
    Path(out_path).write_text(html, encoding="utf-8")
    return out_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="workbench.html")
    args = parser.parse_args()
    try:
        import render_framework_svg as framework
        presets = framework.PRESETS
    except Exception:
        presets = {}
    path = build(args.out, presets)
    print("OK", path, "（本文件只生成参数，不渲染图形）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
