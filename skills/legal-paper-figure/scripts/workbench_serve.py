"""本地一键出图工作台（零第三方依赖，仅监听 127.0.0.1）。

用法：
    python scripts/workbench_serve.py --root . --port 8765
然后浏览器打开 http://127.0.0.1:8765

设计取向：默认**不要求用户配置任何参数**。页面只做三件事——
指定数据文件、选图型（或留空由脚本按列类型推荐）、填图题，点「生成」。
渲染由本服务调用同目录下的 Python 脚本完成，页面只回显结果图与核对结论；
其余参数收在「高级」抽屉里，默认折叠，且全部有可用默认值。

安全边界：只监听 127.0.0.1；所有读写限制在 --root 之内；不联网、不上传数据。
"""
import argparse
import csv
import json
import subprocess
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCRIPTS = Path(__file__).resolve().parent
ROOT = Path.cwd()

DATA_TEMPLATES = [
    ("auto", "自动推荐（按列类型判断）"),
    ("trend_line", "趋势折线"),
    ("stacked_bar", "堆叠柱（构成）"),
    ("grouped_bar", "分组柱（比较）"),
    ("heatmap", "灰度热力（交叉分布）"),
    ("table", "对照表（精确读数）"),
    ("pie", "饼图（单维构成）"),
    ("box_plot", "箱线（分布离散度）"),
    ("sankey_flow", "桑基（流转）"),
]
FRAMEWORK_TEMPLATES = [
    ("layered", "分层审查路径"),
    ("governance", "多主体治理架构"),
    ("swimlane", "角色×阶段泳道图"),
    ("quadrant", "四象限类型矩阵"),
]

PAGE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>法学配图 · 一键出图</title><style>
*{box-sizing:border-box}
body{margin:0;padding:28px 20px 60px;background:#fafafa;color:#1f1f1f;
 font-family:"Songti SC","SimSun",serif;font-size:14px;line-height:1.6}
.wrap{max-width:860px;margin:0 auto}
h1{font-size:20px;margin:0 0 4px}
.sub{font-size:13px;color:#6b6b6b;margin-bottom:22px}
.card{background:#fff;border:1px solid #e3e3e0;border-radius:10px;padding:18px 20px;margin-bottom:14px}
.f{margin-bottom:12px}
.f:last-child{margin-bottom:0}
label{display:block;font-size:12px;color:#6b6b6b;margin-bottom:4px}
input,select{width:100%;padding:9px 11px;border:1px solid #d4d4d0;border-radius:7px;
 background:#fff;color:#1f1f1f;font:inherit;font-size:14px}
input:focus,select:focus{outline:none;border-color:#1f1f1f}
.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.go{width:100%;padding:12px;background:#1f1f1f;color:#fff;border:none;border-radius:8px;
 font:inherit;font-size:15px;font-weight:600;cursor:pointer;margin-top:6px}
.go:disabled{opacity:.5;cursor:default}
details{margin-top:14px;border-top:1px solid #eee;padding-top:12px}
summary{font-size:13px;color:#6b6b6b;cursor:pointer}
.adv{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-top:12px}
.adv .f{margin-bottom:0}
#status{font-size:13px;margin-top:12px;min-height:20px}
.bad{color:#a33}.good{color:#256d34}
#shot{width:100%;border:1px solid #e3e3e0;border-radius:8px;margin-top:12px;background:#fff;display:none}
.cap{font-size:13px;background:#fff;border:1px solid #e3e3e0;border-radius:8px;padding:14px;
 margin-top:12px;white-space:pre-wrap;display:none}
.chk{font-size:12.5px;margin-top:10px;display:none}
.chk div{padding:5px 0;border-bottom:1px solid #f0f0ee}
.chk div:last-child{border-bottom:none}
.pill{display:inline-block;font-size:11px;padding:1px 7px;border-radius:5px;margin-right:6px}
.pok{background:#e8f3ea;color:#256d34;border:1px solid #cfe6d5}
.pno{background:#fbeaea;color:#a33;border:1px solid #f0d5d5}
.pend{background:#fdf5e6;color:#8a6d1f;border:1px solid #f0e2c4}
.hint{font-size:12px;color:#8a8a8a;margin-top:6px}
</style></head><body><div class="wrap">
<h1>法学配图 · 一键出图</h1>
<div class="sub">填数据、选图型、点生成。渲染由本地 Python 完成，页面不画图、不联网。</div>

<div class="card">
 <div class="f"><label>数据文件（CSV / TSV）</label><input id="file" placeholder="如 数据/裁判结果.csv"></div>
 <div class="row">
  <div class="f"><label>图型</label><select id="tpl"></select></div>
  <div class="f"><label>图题</label><input id="title" placeholder="如：各年裁判结果分布"></div>
 </div>
 <button class="go" id="go" onclick="gen()">生成图片</button>
 <div id="status"></div>
 <details><summary>高级设置（都有默认值，一般不用动）</summary>
  <div class="adv">
   <div class="f"><label>横轴列</label><select id="x"><option value="">自动</option></select></div>
   <div class="f"><label>数值列</label><select id="y"><option value="">自动</option></select></div>
   <div class="f"><label>分组列</label><select id="g"><option value="">自动</option></select></div>
   <div class="f"><label>单位</label><input id="unit" placeholder="件"></div>
   <div class="f"><label>呈现</label><select id="mode"><option value="count">频数</option><option value="pct">占比</option></select></div>
   <div class="f"><label>方向</label><select id="dir"><option value="v">纵向</option><option value="h">横向（长名称）</option></select></div>
   <div class="f"><label>中文字体</label><select id="cjk"><option value="songti">宋体</option><option value="fangsong">仿宋</option><option value="kaiti">楷体</option><option value="auto">自动</option></select></div>
   <div class="f"><label>色阶</label><select id="ramp"><option value="cprint">黑白灰（C刊）</option><option value="coolink">冷墨蓝</option></select></div>
   <div class="f"><label>版芯宽</label><select id="w"><option value="150">150mm</option><option value="155">155mm</option><option value="170">170mm</option></select></div>
   <div class="f"><label>字号</label><select id="fs"><option value="1.0">标准</option><option value="1.15">放大一档</option><option value="1.3">放大两档</option></select></div>
   <div class="f"><label>位图</label><select id="dpi"><option value="300">300 DPI</option><option value="600">600 DPI</option></select></div>
   <div class="f"><label>图号</label><input id="fig" placeholder="留空自动留待排版"></div>
   <div class="f"><label>资料来源</label><input id="src" placeholder="作者基于…自制"></div>
   <div class="f"><label>样本区间</label><input id="per" placeholder="2021—2025年"></div>
   <div class="f"><label>纳入口径</label><input id="scp" placeholder="每件仅计一次"></div>
  </div>
 </details>
</div>

<div class="card" id="result" style="display:none">
 <img id="shot" alt="生成结果">
 <div class="cap" id="cap"></div>
 <div class="chk" id="chk"></div>
 <div class="hint" id="where"></div>
</div>
</div>
<script>
const DATA=__DATA_T__, FW=__FW_T__;
const el=document.getElementById.bind(document);
el("tpl").innerHTML=DATA.map(t=>`<option value="${t[0]}">${t[1]}</option>`).join("")
 +FW.map(t=>`<option value="fw:${t[0]}">框架图 · ${t[1]}</option>`).join("");
async function gen(){
 el("go").disabled=true; el("status").textContent="正在渲染…"; el("status").className="";
 const body={file:el("file").value,tpl:el("tpl").value,title:el("title").value,
  x:el("x").value,y:el("y").value,g:el("g").value,unit:el("unit").value,
  mode:el("mode").value,dir:el("dir").value,cjk:el("cjk").value,ramp:el("ramp").value,
  w:el("w").value,fs:el("fs").value,dpi:el("dpi").value,fig:el("fig").value,
  src:el("src").value,per:el("per").value,scp:el("scp").value};
 try{
  const r=await fetch("/api/render",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  const j=await r.json();
  if(!j.ok){el("status").textContent="失败："+j.error;el("status").className="bad";el("go").disabled=false;return;}
  el("result").style.display="block";
  const shot=el("shot"); shot.src=j.image; shot.style.display="block";
  const cap=el("cap"); cap.textContent=j.caption; cap.style.display="block";
  const chk=el("chk"); chk.style.display="block";
  chk.innerHTML=(j.checks||[]).map(c=>`<div><span class="pill ${c.passed?"pok":"pno"}">${c.passed?"通过":"未过"}</span>${c.item}<div class="hint">${c.evidence||""}</div></div>`).join("")
   +(j.manual||[]).map(m=>`<div><span class="pill pend">待核</span>${m.item}<div class="hint">${m.how||""}</div></div>`).join("");
  el("where").textContent="产物目录："+j.dir+"（含 PNG、可编辑 SVG、图注、数值与文字审计）";
  el("status").textContent=j.meets?"已生成，印刷有效字号 "+j.font_pt+"pt":"已生成，但有效字号 "+j.font_pt+"pt 低于 9pt，建议缩短标签或拆图";
  el("status").className=j.meets?"good":"bad";
 }catch(e){el("status").textContent="请求失败："+e.message;el("status").className="bad";}
 el("go").disabled=false;
}
</script></body></html>"""


def jsonable(value):
    return json.dumps(value, ensure_ascii=False)


def inside(path_text):
    try:
        target = Path(path_text).resolve()
    except OSError:
        return None
    return target if target.is_relative_to(ROOT) else None


def columns_of(path):
    sep = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = [c.strip() for c in next(reader, [])]
        body = [row for row in reader][:20]
    numeric, categorical = [], []
    for index, name in enumerate(header):
        values = [row[index] for row in body if index < len(row)]

        def is_num(v):
            try:
                float(str(v).replace(",", ""))
                return True
            except ValueError:
                return False
        hits = sum(is_num(v) for v in values)
        (numeric if values and hits >= max(1, len(values) * 0.8) else categorical).append(name)
    return header, numeric, categorical


def suggest_kind(path, numeric, categorical):
    """按数据实样推荐图型：年份重复出现说明是多系列长表，不宜用趋势折线。"""
    kind = recommend(numeric, categorical)
    if kind != "trend_line" or not path.exists():
        return kind
    sep = "\t" if path.suffix.lower() == ".tsv" else ","
    year_col = next((c for c in numeric if c in {"年份", "年度", "日期"}), None)
    if not year_col:
        return kind
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=sep)
        header = [c.strip() for c in next(reader, [])]
        col = header.index(year_col) if year_col in header else None
        values = [row[col] for row in reader if col is not None and col < len(row)][:50]
    if len(values) != len(set(values)):
        return "stacked_bar" if len(categorical) == 1 else "grouped_bar"
    return kind


def recommend(numeric, categorical):
    year_like = next((c for c in numeric if c in {"年份", "年度", "日期"}), None)
    if year_like and len(categorical) >= 1:
        return "trend_line" if len(categorical) == 1 else "stacked_bar"
    if len(categorical) >= 2:
        return "stacked_bar"
    if numeric and categorical:
        return "grouped_bar"
    return "table"


def print_font(target):
    """从渲染摘要里取目标版芯下的有效字号。"""
    for name in ("stats_summary.json", "framework_summary.json"):
        path = target / name
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            value = (data.get("print_size") or {}).get("min_font_pt_at_target")
            if value is not None:
                return value
    return None


def render(payload):
    root_file = payload.get("file", "").strip()
    path = inside(root_file) if root_file else None
    if not path or not path.exists():
        return {"ok": False, "error": "数据文件不存在或不在工作目录内"}
    tpl = payload.get("tpl", "auto")
    out_dir = ROOT / "out" / "工作台"
    out_dir.mkdir(parents=True, exist_ok=True)

    if tpl.startswith("fw:"):
        cmd = [sys.executable, str(SCRIPTS / "render_framework_svg.py")]
        structure = inside(payload.get("structure", ""))
        if not structure:
            return {"ok": False, "error": "框架图需要提供结构 JSON 文件"}
        cmd += [str(structure)]
    else:
        header, numeric, categorical = columns_of(path)
        kind = tpl if tpl != "auto" else suggest_kind(path, numeric, categorical)
        year_like = next((c for c in numeric + categorical
                          if c in {"年份", "年度", "日期"}), None)
        x = payload.get("x") or year_like or (categorical[0] if categorical
                                              else (numeric[0] if numeric else header[0]))
        y = payload.get("y") or next((c for c in numeric if c != x),
                                     header[-1] if len(header) > 1 else header[0])
        g = payload.get("g") or next((c for c in categorical if c != x), "")
        cmd = [sys.executable, str(SCRIPTS / "render_empirical_chart.py"), str(path),
               "--chart-type", kind, "--title", payload.get("title") or "未命名图",
               "--x-col", x, "--y-col", y, "--unit", payload.get("unit") or "件"]
        if g and kind in {"stacked_bar", "grouped_bar", "heatmap", "sankey_flow", "table"}:
            cmd += ["--group-col", g]
        if payload.get("mode") == "pct" and kind == "stacked_bar":
            cmd.append("--percent")
        if payload.get("dir") == "h" and kind in {"grouped_bar", "stacked_bar"}:
            cmd += ["--horizontal", "--sort", "desc"]
    cmd += ["--out-dir", str(out_dir / "last"), "--print-width-mm", str(payload.get("w") or 150),
            "--dpi", str(payload.get("dpi") or 300), "--font-scale", str(payload.get("fs") or 1.0),
            "--cjk-style", payload.get("cjk") or "songti",
            "--palette-preset", payload.get("ramp") or "cprint"]
    if payload.get("fig"):
        cmd += ["--figure-number", str(payload["fig"])]
    for key, flag in (("src", "--source"), ("per", "--period"), ("scp", "--scope")):
        if payload.get(key):
            cmd += [flag, str(payload[key])]

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode:
        tail = (proc.stderr or proc.stdout).strip().splitlines()
        return {"ok": False, "error": tail[-1] if tail else "渲染失败"}

    target = out_dir / "last"
    check = subprocess.run([sys.executable, str(SCRIPTS / "delivery_check.py"), str(target)],
                           capture_output=True, text=True)
    verdict = {}
    summary = target / "delivery_check.json"
    if summary.exists():
        verdict = json.loads(summary.read_text(encoding="utf-8"))
    caption_path = target / "caption.md"
    image = target / ("chart.png" if (target / "chart.png").exists() else "framework.png")
    return {
        "ok": True,
        "image": "/img?p=" + str(image.relative_to(ROOT)),
        "caption": caption_path.read_text(encoding="utf-8") if caption_path.exists() else "",
        "checks": verdict.get("auto", []),
        "manual": verdict.get("manual_pending", []),
        "font_pt": print_font(target),
        "meets": not any(not c["passed"] for c in verdict.get("auto", []) if "字号" in c["item"]),
        "dir": str(target.relative_to(ROOT)),
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            page = (PAGE.replace("__DATA_T__", jsonable(DATA_TEMPLATES))
                        .replace("__FW_T__", jsonable(FRAMEWORK_TEMPLATES)))
            return self._send(200, page)
        if parsed.path == "/img":
            target = inside(parse_qs(parsed.query).get("p", [""])[0])
            if not target or not target.exists():
                return self._send(404, b"not found", "image/png")
            return self._send(200, target.read_bytes(), "image/png")
        if parsed.path == "/api/columns":
            path = inside(parse_qs(parsed.query).get("file", [""])[0])
            if not path or not path.exists():
                return self._send(200, jsonable({"ok": False}))
            header, numeric, categorical = columns_of(path)
            return self._send(200, jsonable({"ok": True, "header": header, "numeric": numeric,
                                            "categorical": categorical,
                                            "suggest": suggest_kind(path, numeric,
                                                                    categorical)}))
        return self._send(404, "not found", "text/plain")

    def do_POST(self):
        if urlparse(self.path).path != "/api/render":
            return self._send(404, "{}", "application/json")
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send(200, '{"ok":false,"error":"请求格式有误"}', "application/json")
        return self._send(200, jsonable(render(payload)), "application/json")

    def log_message(self, *args):
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    global ROOT
    ROOT = Path(args.root).resolve()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"工作台已启动：{url}（仅本机可访问，数据不出机器）。Ctrl+C 退出。")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
