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
from urllib.parse import parse_qs, quote, urlparse

SCRIPTS = Path(__file__).resolve().parent
ROOT = Path.cwd()
LAST = None
import time as _time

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
<title>法学配图 · 当前成品</title><style>
body{margin:0;background:#1b1f24;color:#e8e6e1;font-family:"PingFang SC","Microsoft YaHei",sans-serif;
 font-size:14px;line-height:1.5;display:flex;min-height:100vh;align-items:center;justify-content:center}
.wrap{max-width:960px;width:100%;padding:28px}
h1{font-size:16px;margin:0 0 4px;color:#e8e6e1}
.sub{font-size:12px;color:#7d848d;margin-bottom:18px}
img{width:100%;border-radius:8px;background:#fdfdfc;display:block}
.none{background:#22272e;border-radius:8px;padding:40px;text-align:center;color:#7d848d}
.btns{display:flex;gap:10px;margin-top:16px;flex-wrap:wrap}
a.b{padding:8px 14px;background:#2a3037;color:#e8e6e1;border-radius:7px;text-decoration:none;font-size:13px}
.cap{font-size:13px;background:#22272e;border-radius:8px;padding:14px;margin-top:16px;white-space:pre-wrap;color:#c9d1d9}
.chk{margin-top:14px;font-size:12.5px}
.chk div{padding:4px 0}
.pill{display:inline-block;font-size:10.5px;padding:1px 6px;border-radius:4px;margin-right:8px}
.pok{background:#1f3d2b;color:#57d9a3}.pno{background:#4a2a22;color:#f0883e}
.pend{background:#3d341f;color:#d4a72c}
</style></head><body><div class="wrap">
<h1>当前成品</h1>
<div class="sub">编辑请回到与助手的对话；本页面只展示与下载最近一次渲染结果。</div>
<div id="stage" class="none">尚未渲染。回到对话里描述你的需求即可。</div>
<div class="cap" id="cap" style="display:none"></div>
<div class="chk" id="chk"></div>
<div class="btns" id="btns" style="display:none">
 <a class="b" id="dlPng" download>下载 PNG</a><a class="b" id="dlSvg" download>下载可编辑 SVG</a>
 <a class="b" id="dlCap" download>下载图注</a>
</div>
</div>
<script>
fetch("/api/last").then(r=>r.json()).then(j=>{
 if(!j.ok)return;
 const img=document.getElementById("stage");
 img.className=""; img.innerHTML=`<img src="${j.image}?t=${Date.now()}" alt="成品图">`;
 const cap=document.getElementById("cap");
 cap.textContent=j.caption||""; cap.style.display=j.caption?"block":"none";
 const chk=document.getElementById("chk");
 chk.innerHTML=(j.checks||[]).map(c=>`<div><span class="pill ${c.passed?"pok":"pno"}">${c.passed?"通过":"未过"}</span>${c.item}</div>`).join("")
  +(j.manual||[]).map(m=>`<div><span class="pill pend">人工</span>${m.item}</div>`).join("");
 const b=document.getElementById("btns"); b.style.display="flex";
 document.getElementById("dlPng").href=j.image;
});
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
    out_dir = ROOT / "out" / "工作台" / f"r{int(_time.time() * 1000) % 100000000}"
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
        "image": "/img?p=" + quote(str(image.relative_to(ROOT))),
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
        if parsed.path == "/api/last":
            return self._send(200, jsonable(LAST or {"ok": False}), "application/json")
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
        result = render(payload)
        global LAST
        if result.get("ok"):
            LAST = {"ok": True, "image": result["image"], "caption": result["caption"],
                    "checks": result["checks"], "manual": result["manual"]}
        return self._send(200, jsonable(result), "application/json")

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
