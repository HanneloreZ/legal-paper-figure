"""本地一键出图工作台（Gemini Canvas 式：吸附工具栏 + 中央图纸 + 底部规格栏）。

用法：
    python scripts/workbench_serve.py --root . --port 8765
浏览器打开 http://127.0.0.1:8765

页面结构与交互范式对齐外部工作台：吸附式工具栏（图型/字号/色阶/虚线域/
155mm 实寸自检/重置 + JSON/导出）+ 中央纯白图纸 + 底部学术规格栏 +
单击图中文字原地改词。

与外部工作台的区别：中央图纸由本技能的 Python 脚本确定性渲染（真文字 SVG
内嵌），页面不含任何绘图代码；单击改词以 JSON 映射落盘并触发 Python 复渲染，
PNG/SVG/审计文件始终一致。

安全边界：仅监听 127.0.0.1；读写限制在 --root 之内；不联网、不上传数据；
校验 Host/Origin，拒绝跨站页面借浏览器调用本机接口（CSRF / DNS rebinding）。
"""
import argparse
import csv
import hashlib
import re
import json
import subprocess
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

SCRIPTS = Path(__file__).resolve().parent
ROOT = Path.cwd()
LAST = None          # 最近一次渲染状态
LAST_CMD = None      # 最近一次渲染命令（改词复渲染用）
LAST_OVERRIDES = None
PARAMS = {}

DATA_TEMPLATES = [
    ("auto", "自动推荐"),
    ("trend_line", "趋势折线"),
    ("stacked_bar", "堆叠柱（构成）"),
    ("grouped_bar", "分组柱（比较）"),
    ("heatmap", "灰度热力（交叉）"),
    ("table", "对照表（读数）"),
    ("pie", "饼图（单维构成）"),
    ("box_plot", "箱线（分布）"),
    ("sankey_flow", "桑基（流转）"),
]
FRAMEWORK_TEMPLATES = [
    ("layered", "分层审查路径"),
    ("governance", "多主体治理架构"),
    ("swimlane", "角色×阶段泳道图"),
    ("quadrant", "四象限类型矩阵"),
]

PAGE = '''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>科研制图精修工作台</title><style>
:root{
 --bg-canvas-surround:#F5F4F0; --bg-header:#FAF9F6;
 --ink-primary:#1C1E21; --ink-muted:#5C626B;
 --border-hairline:rgba(0,0,0,0.06); --border-control:rgba(28,30,33,0.16);
 --font-fangsong:"Times New Roman","FangSong","STFangsong","FangSong_GB2312","仿宋","Songti SC",serif;
 --font-ui:"Times New Roman","FangSong","STFangsong","仿宋",serif;
}
*{box-sizing:border-box}
body{margin:0;background:#F6F5F2;color:var(--ink-primary);
 font-family:var(--font-ui);-webkit-font-smoothing:antialiased;min-height:100vh;
 display:flex;flex-direction:column}
.sci-btn{display:inline-flex;align-items:center;gap:5px;padding:5px 11px;font-size:12.5px;
 font-weight:500;line-height:1.35;color:var(--ink-primary);background:#fff;
 border:1px solid var(--border-control);border-radius:4px;cursor:pointer;white-space:nowrap}
.sci-btn:hover{background:#F4F5F6;border-color:rgba(28,30,33,0.36)}
.sci-btn.is-primary{background:#1B1F24;border-color:#1B1F24;color:#fff}
.sci-btn.is-primary:hover{background:#2D333B}
.sci-btn.is-active{background:#E5E7EB;border-color:#1B1F24;font-weight:600}
.sci-select{padding:5px 25px 5px 9px;font-size:12.5px;font-weight:500;color:var(--ink-primary);
 background:#fff;border:1px solid var(--border-control);border-radius:4px;appearance:none;
 background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%231C1E21' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='6 9 12 15 18 9'%3E%3C/polyline%3E%3C/svg%3E");
 background-repeat:no-repeat;background-position:right 7px center;cursor:pointer}
.sci-btn:focus-visible,.sci-select:focus-visible{outline:2px solid #1B1F24;outline-offset:2px}
header{background:var(--bg-header);border-bottom:1px solid var(--border-hairline);
 position:sticky;top:0;z-index:20;width:100%}
.hbar{max-width:1220px;margin:0 auto;padding:8px 16px;display:flex;flex-wrap:wrap;
 align-items:center;justify-content:space-between;gap:6px}
.hleft,.hright{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.hleft .title{font-size:12px;font-weight:600;color:#1C1E21;margin-right:4px}
main{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;
 padding:20px 16px}
#canvas-stage{width:100%;max-width:1080px}
#canvas-stage.mode-155mm{width:155mm;max-width:100%}
#svg-host svg{display:block;width:100%;height:auto;background:#fff;
 border:1px solid var(--border-hairline)}
#svg-host svg text{cursor:text}
#svg-host svg text:hover{opacity:.6}
#ruler-155mm{display:none}
#ruler-155mm.on{display:flex;width:155mm;max-width:100%;margin-top:10px;
 justify-content:space-between;font-size:12px;color:#5C626B;
 border-top:1px solid rgba(0,0,0,.25);padding-top:4px}
footer{background:var(--bg-header);border-top:1px solid var(--border-hairline);
 padding:8px 16px;font-size:12px;color:#5C626B;width:100%}
.fbar{max-width:1220px;margin:0 auto;display:flex;flex-wrap:wrap;gap:10px;
 justify-content:space-between}
.fbar strong{color:#1C1E21;font-weight:600}
#status{font-size:12.5px;min-height:18px;margin-top:8px}
#status.bad{color:#a33}#status.good{color:#256d34}#status.pending{color:#6b6b6b}
#canvas-stage.rendering #svg-host{opacity:.55;transition:opacity .12s}
.pill{display:inline-block;min-width:44px;text-align:center;font-size:11px;line-height:1.5;
 padding:1px 7px;margin-right:7px;border-radius:9px;border:1px solid transparent;vertical-align:middle}
.pill.pok{background:#E7F3E9;color:#256d34;border-color:#BFE0C6}
.pill.pno{background:#FBE9E7;color:#a33025;border-color:#F0C4BD}
.pill.pend{background:#F1F2F4;color:#5b6167;border-color:#DADCE0}
.pill.pcon{background:#EEEFF1;color:#6b6b6b;border-color:#DADCE0}
#chk>div{padding:2px 0;font-size:12.5px}
#popover{position:fixed;z-index:60;display:none;gap:6px;padding:6px;background:#fff;
 border:1px solid rgba(28,30,33,.22);border-radius:5px;box-shadow:0 10px 26px rgba(0,0,0,.18)}
#popover input{padding:4px 7px;font:inherit;font-size:12.5px;border:1px solid var(--border-control);
 border-radius:4px;width:190px}
.chk{margin-top:10px;font-size:12.5px;max-width:1080px;width:100%}
.chk div{padding:4px 0;display:flex;gap:8px;align-items:flex-start}
.cap{background:#fff;border:1px solid var(--border-hairline);padding:12px;margin-top:10px;
 font-size:12.5px;white-space:pre-wrap;max-width:1080px;width:100%}
.modal{position:fixed;inset:0;background:rgba(28,30,33,.42);display:none;z-index:80;
 align-items:center;justify-content:center}
.modal .box{background:#fff;border-radius:8px;width:min(720px,92vw);max-height:84vh;
 display:flex;flex-direction:column;padding:16px}
.modal textarea{flex:1;min-height:300px;font-family:ui-monospace,Menlo,monospace;font-size:12px;
 border:1px solid var(--border-control);border-radius:6px;padding:10px;white-space:pre}
.adv{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:12px}
.adv .f{margin-bottom:0}
details{margin-top:14px;max-width:1080px;width:100%}
summary{font-size:12.5px;color:#5C626B;cursor:pointer}
label{display:block;font-size:12px;color:#5C626B;margin-bottom:4px}
select,input{width:100%;padding:7px 9px;border:1px solid var(--border-control);
 border-radius:4px;font:inherit;font-size:12.5px;color:#1C1E21;background:#fff}
</style></head><body>

<header><div class="hbar">
 <div class="hleft">
  <span class="title">科研制图精修工作台</span>
  <select id="tpl" class="sci-select" aria-label="切换图型或构型"></select>
   <select id="fs" class="sci-select" aria-label="图内文字大小" title="图内文字整体放大；先定版芯宽再看此项，过大可能溢出版面">
    <option value="1.0">文字大小：标准（推荐）</option>
    <option value="1.15">文字大小：偏大</option>
    <option value="1.3">文字大小：特大（标签多时慎用）</option></select>
   <select id="ramp" class="sci-select" aria-label="图表配色" title="黑白灰适合绝大多数法学期刊的灰度印刷；仅当期刊明确接受彩色插图时选冷色">
    <option value="cprint" selected>配色：黑白灰（期刊印刷通用）</option>
    <option value="coolink">配色：冷色（仅当期刊接受彩图）</option></select>
  <button id="btn-boundary" class="sci-btn is-active" aria-pressed="true"
   title="显示或隐藏制度边界外的虚线域分区">外围系统虚线域：显示</button>
  <button id="btn-155" class="sci-btn" aria-pressed="false"
   title="缩放至 Word 正文 155mm 物理宽度检验字体清晰度">155 mm Word 实寸自检</button>
  <button id="btn-reset" class="sci-btn" style="color:#5C626B" title="恢复默认参数">重置默认</button>
 </div>
 <div class="hright" role="toolbar" aria-label="导出与JSON">
  <input id="file" class="sci-select" style="width:230px;padding-left:9px;background-image:none"
   value="__DEFAULT_DATA__" placeholder="数据文件路径（框架图可留空）">
  <button id="btn-json" class="sci-btn" title="查看、编辑并提交结构或参数 JSON">JSON 文本 / 编辑</button>
  <button id="btn-svg" class="sci-btn" title="下载保留真文字节点的可编辑矢量 SVG">下载可编辑 .svg</button>
  <button id="btn-png" class="sci-btn is-primary" title="以 600 DPI 渲染纯白底 PNG，直接拖入 Word 排版">下载 Word 高清 PNG (600 DPI)</button>
 </div>
</div></header>

<main>
 <div id="canvas-stage"><div id="svg-host"></div></div>
 <div id="ruler-155mm"><span>0 mm（Word 16开正文左缘）</span>
  <span>155 mm 实寸缩印检验：字体、纹理与虚实线均应清晰锐利</span><span>155 mm</span></div>
 <div id="status">正在加载画布…</div>
 <div class="cap" id="cap"></div>
 <div class="chk" id="chk"></div>
</main>

<details><summary>高级设置（都有默认值，一般不用动）</summary>
 <div class="adv">
  <div><label>横轴列</label><select id="x"><option value="">自动</option></select></div>
  <div><label>数值列</label><select id="y"><option value="">自动</option></select></div>
  <div><label>分组列</label><select id="g"><option value="">自动</option></select></div>
  <div><label>单位</label><input id="unit" value="件"></div>
  <div><label>呈现</label><select id="mode"><option value="count">频数</option><option value="pct">占比（仅堆叠柱）</option></select></div>
  <div><label>方向</label><select id="dir"><option value="v">纵向</option><option value="h">横向（长名称）</option></select></div>
  <div><label>排序</label><select id="sortx"><option value="none">不排序</option><option value="desc">由大到小</option><option value="asc">由小到大</option></select></div>
  <div><label>多序列</label><select id="mult"><option value="off">同图多系列</option><option value="on">小多图面板</option></select></div>
  <div><label>读数标注</label><select id="vals"><option value="off">不标注</option><option value="on">柱顶/条末数值</option></select></div>
  <div><label>图注关注类别</label><input id="focus" placeholder="留空=最高组合"></div>
  <div><label>关注取值</label><input id="focusx" placeholder="如 2024"></div>
  <div><label>图题</label><input id="title" placeholder="留空=自动命名"></div>
  <div><label>版芯宽</label><select id="w"><option value="150">150mm</option><option value="155">155mm</option><option value="170">170mm</option></select></div>
  <div><label>位图</label><select id="dpi"><option value="300">300 DPI</option><option value="600">600 DPI</option></select></div>
  <div><label>中文字体</label><select id="cjk"><option value="songti">宋体</option><option value="fangsong">仿宋</option><option value="kaiti">楷体</option><option value="auto">自动</option></select></div>
  <div><label>图号</label><input id="fig" placeholder="留空=排版时编号"></div>
  <div><label>资料来源</label><input id="src" placeholder="作者基于…自制"></div>
  <div><label>样本区间</label><input id="per" placeholder="2021—2025年"></div>
  <div><label>纳入口径</label><input id="scp" placeholder="每件仅计一次"></div>
 </div>
</details>

<footer><div class="fbar">
 <div style="display:flex;flex-wrap:wrap;gap:10px">
  <span>图型：<strong id="mTpl">—</strong></span><span style="opacity:.3">|</span>
  <span>印刷有效字号：<strong id="mPt">—</strong></span><span style="opacity:.3">|</span>
  <span>样本量：<strong id="mN">—</strong></span><span style="opacity:.3">|</span>
  <span>字体：<strong id="mFont">—</strong></span><span style="opacity:.3">|</span>
  <span>产物目录：<strong id="mDir">—</strong></span>
 </div>
 <div id="status-bar" style="color:#1C1E21;font-weight:600"></div>
</div></footer>

<div id="popover"><div id="popHint" style="font-size:11px;color:#666;margin-bottom:2px"></div>
 <input id="popInput"><button class="sci-btn is-primary" id="popSave">改这一处</button>
 <button class="sci-btn" id="popCancel">取消</button></div>

<div class="modal" id="jsonModal"><div class="box">
 <div style="display:flex;justify-content:space-between;align-items:center">
  <b id="jsonTitle">JSON</b><button class="sci-btn" id="jsonClose">关闭</button></div>
 <textarea id="jsonText"></textarea>
 <div style="display:flex;gap:8px;margin-top:10px;justify-content:flex-end">
  <button class="sci-btn" id="jsonCopy">复制</button>
  <button class="sci-btn is-primary" id="jsonApply">应用并重渲染</button></div>
</div></div>

<script>
const DATA=__DATA_T__, FW=__FW_T__;
const el=id=>document.getElementById(id);
el("tpl").innerHTML=DATA.map(t=>`<option value="${t[0]}">${t[1]}</option>`).join("")
 +FW.map(t=>`<option value="fw:${t[0]}">框架图 · ${t[1]}</option>`).join("");
function payload(){return {file:el("file").value,tpl:el("tpl").value,
 title:el("title")?el("title").value:"",x:el("x")?el("x").value:"",y:el("y")?el("y").value:"",
 g:el("g")?el("g").value:"",unit:el("unit")?el("unit").value:"件",
 mode:el("mode")?el("mode").value:"count",dir:el("dir")?el("dir").value:"v",
 sort:el("sortx")?el("sortx").value:"none",
 mult:el("mult")?el("mult").value:"off",vals:el("vals")?el("vals").value:"off",
 focus:el("focus")?el("focus").value:"",focusx:el("focusx")?el("focusx").value:"",
 cjk:el("cjk").value,fs:el("fs").value,ramp:el("ramp").value,w:el("w").value,
 dpi:el("dpi").value,fig:el("fig")?el("fig").value:"",src:el("src")?el("src").value:"",
 per:el("per")?el("per").value:"",scp:el("scp")?el("scp").value:"",
 boundary:el("btn-boundary").classList.contains("is-active")};}
let timer=null,seq=0,busy=false,dirty=false,LAST_PT=null;
function schedule(){clearTimeout(timer);timer=setTimeout(gen,450);}
async function gen(){
 if(busy){dirty=true;return;}        // 渲染飞行中：标记待补渲，不丢最新参数
 busy=true;const mine=++seq;
 const stage=document.getElementById("canvas-stage");if(stage)stage.classList.add("rendering");
 el("status").textContent="渲染中…";el("status").className="";
 try{
   const r=await fetch("/api/render",{method:"POST",
    headers:{"Content-Type":"application/json"},body:JSON.stringify(payload())});
   if(mine!==seq){busy=false;if(dirty){dirty=false;gen();}return;}
   const j=await r.json();
   if(!j.ok){el("status").textContent="失败："+j.error;el("status").className="bad";busy=false;
     if(stage)stage.classList.remove("rendering");return;}
   el("svg-host").innerHTML=j.svg;
   bindTextEditing();
   el("cap").textContent=j.caption||"";el("cap").style.display=j.caption?"block":"none";
   el("chk").innerHTML=renderChecks(j);
   el("mTpl").textContent=el("tpl").selectedOptions[0].text;
   el("mPt").textContent=(j.font_pt??"—")+"pt";el("mN").textContent=j.n??"—";LAST_PT=j.font_pt;
   el("mFont").textContent=j.font||"—";el("mDir").textContent=j.dir||"—";
   el("status-bar").textContent={ok:"已渲染 · 结构合法，可进入人工核对",
     pending:"已渲染 · 结构就绪，内容待补全",fail:"已渲染 · 质量待修复"}[j.verdict_level]||"已渲染";
   el("status").textContent=(j.verdict||"已渲染")+"（印刷有效字号 "+(j.font_pt??"—")+"pt"+(j.cached?" · ⚡缓存复用":"")+"）";
   el("status").className=j.verdict_level==="ok"?"good":(j.verdict_level==="pending"?"pending":"bad");
  }catch(e){if(mine===seq){el("status").textContent="请求失败："+e.message;el("status").className="bad";}}
  if(stage)stage.classList.remove("rendering");
  busy=false;
  if(dirty){dirty=false;gen();}       // 补渲飞行期间的最后一次改动
}
let popNode=null,popId=null;
function renderChecks(j){
 const pill=c=>c.passed?'<span class="pill pok">通过</span>'
   :(c.kind==="content"?'<span class="pill pcon">待补全</span>':'<span class="pill pno">不合格</span>');
 return (j.checks||[]).map(c=>`<div>${pill(c)}${c.item}</div>`).join("")
  +(j.manual||[]).map(m=>`<div title="${(m.how||"").replace(/"/g,"&quot;")}"><span class="pill pend">人工</span>${m.item}`
    +(m.how?`<div style="margin-left:51px;color:#5b6167;font-size:11.5px">${m.how}</div>`:"")+`</div>`).join("");
}
function gidOf(el){while(el){const i=el.getAttribute&&el.getAttribute("id");
 if(i&&/^t\d+$/.test(i))return i;el=el.parentNode;}return null;}
function bindTextEditing(){
 el("svg-host").querySelectorAll("text").forEach(t=>{
  if(!gidOf(t))return;                    // 刻度/数字等数据文字不打 id，不可点击，杜绝改数值
  t.style.cursor="pointer";
  t.addEventListener("click",ev=>{
   ev.stopPropagation();popNode=t;popId=gidOf(t);
   if(!popId){return;}
   const cur=t.textContent;
   const same=[...el("svg-host").querySelectorAll("text")].filter(x=>x.textContent.trim()===cur.trim()).length;
   el("popHint").textContent=`只改你点中的这一处${same>1?`（图内有 ${same} 处同名「${cur.trim()}」，其余不动）`:""}`;
   el("popInput").value=cur;
   const pop=el("popover");pop.style.display="flex";
   const r=t.getBoundingClientRect();
   pop.style.left=Math.max(8,r.left+window.scrollX)+"px";
   pop.style.top=(r.bottom+window.scrollY+6)+"px";
   el("popInput").focus();
  });
 });
}
el("popSave").addEventListener("click",async()=>{
  if(!popNode||!popId)return;
  const nv=el("popInput").value.trim();
  if(!nv||nv===popNode.textContent.trim()){el("popover").style.display="none";return;}
  el("popover").style.display="none";
  const r=await fetch("/api/text-edit",{method:"POST",
   headers:{"Content-Type":"application/json"},body:JSON.stringify({id:popId,new:nv})});
  const j=await r.json();
  if(j.ok){el("svg-host").innerHTML=j.svg;bindTextEditing();
   el("status").textContent=`已精准改字并复渲染（${popId} 一处，PNG/审计同步更新）`;
   el("status").className="good";
   el("chk").innerHTML=renderChecks(j);}
  else{el("status").textContent="改字失败："+(j.error||"未知");el("status").className="bad";}
});
el("popCancel").addEventListener("click",()=>el("popover").style.display="none");
document.addEventListener("click",e=>{
 if(!el("popover").contains(e.target)&&popNode&&!e.target.closest("text"))
  el("popover").style.display="none";});
el("btn-155").addEventListener("click",()=>{
 const on=el("btn-155").classList.toggle("is-active");
 el("ruler-155mm").classList.toggle("on",on);
 el("btn-155").setAttribute("aria-pressed",on);
 el("btn-155").textContent="155 mm Word 实寸自检"+(on?"：开":"");
 if(on){const pt=LAST_PT;
  el("status").textContent=pt==null?"已切到 155mm 实寸视图（先渲染出图才能自检）":
   `155mm 实寸自检：当前最小文字 ${pt}pt ${pt>=9?"✓ 达标（≥9pt）":"✗ 低于 9pt，建议缩短标签或拆图"}`;
  el("status").className=pt!=null&&pt<9?"bad":"good";}
 else el("status").textContent="已关闭 155mm 实寸视图";});
el("btn-boundary").addEventListener("click",()=>{
 const on=el("btn-boundary").classList.toggle("is-active");
 el("btn-boundary").setAttribute("aria-pressed",on);
 el("btn-boundary").textContent="外围系统虚线域："+(on?"显示":"隐藏");schedule();});
el("btn-reset").addEventListener("click",()=>{
 el("fs").value="1.0";el("ramp").value="cprint";el("cjk").value="songti";
 el("w").value="150";el("dpi").value="300";el("mode").value="count";el("dir").value="v";
 el("sortx").value="none";el("mult").value="off";el("vals").value="off";el("fig").value="";schedule();});
el("btn-svg").addEventListener("click",()=>window.open("/api/download?type=svg"));
el("btn-png").addEventListener("click",()=>window.open("/api/download?type=png&dpi=600"));
el("btn-json").addEventListener("click",async()=>{
 const j=await (await fetch("/api/json")).json();
 el("jsonTitle").textContent=j.kind;el("jsonText").value=j.text;
 el("jsonModal").style.display="flex";});
el("jsonClose").addEventListener("click",()=>el("jsonModal").style.display="none");
el("jsonCopy").addEventListener("click",()=>navigator.clipboard.writeText(el("jsonText").value));
el("jsonApply").addEventListener("click",async()=>{
 const r=await fetch("/api/structure",{method:"POST",
  headers:{"Content-Type":"application/json"},body:el("jsonText").value});
 const j=await r.json();
 el("jsonModal").style.display="none";
 el("status").textContent=j.ok?"结构已更新并复渲染":"结构应用失败："+(j.error||"");
 el("status").className=j.ok?"good":"bad";
 if(j.ok){el("svg-host").innerHTML=j.svg;bindTextEditing();
  el("chk").innerHTML=renderChecks(j);}});
["x","y","g","unit","mode","dir","sortx","mult","vals","focus","focusx","cjk","fs","ramp","w","dpi","fig","src","per","scp","file","title"]
 .forEach(id=>{const n=el(id);if(n)n.addEventListener("change",schedule);});
gen();
</script></body></html>
'''

DEFAULT_FRAMEWORK = {
    "layout": "layered", "title": "示例：两级审查路径（请替换）",
    "source": "【待补依据】",
    "layers": [{"id": "l1", "label": "第一层：形式审查"},
               {"id": "l2", "label": "第二层：实质审查"}],
    "nodes": [{"id": "n1", "label": "要件一", "section": "l1"},
              {"id": "n2", "label": "要件二", "section": "l1"},
              {"id": "n3", "label": "权衡与结论", "section": "l2"}],
    "edges": [{"from": "n1", "to": "n2", "label": "并列"},
              {"from": "n2", "to": "n3", "label": "进入"}],
}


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
    year_col = next((c for c in numeric if c in {"年份", "年度", "日期"}), None)
    if not (year_col and categorical):
        if len(categorical) >= 2:
            return "stacked_bar"
        if numeric and categorical:
            return "grouped_bar"
        return "table"
    sep = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=sep)
        header = [c.strip() for c in next(reader, [])]
        col = header.index(year_col) if year_col in header else None
        values = [row[col] for row in reader if col is not None and col < len(row)][:50]
    if len(values) == len(set(values)):
        return "trend_line"
    return "stacked_bar" if len(categorical) == 1 else "grouped_bar"


def build_render(payload):
    """把页面参数映射为渲染命令。返回 (cmd, out_dir, is_framework, error)。"""
    seq = int(time.time() * 1000) % 100000000
    out_dir = ROOT / "out" / "工作台" / f"r{seq}"
    tpl = payload.get("tpl", "auto")
    is_framework = tpl.startswith("fw:")
    kind = tpl[3:] if is_framework else tpl

    data_path = structure_path = None
    if is_framework:
        raw = payload.get("file", "").strip()
        if raw and raw.lower().endswith(".json"):
            structure_path = inside(raw)
            if not structure_path or not structure_path.exists():
                return None, None, is_framework, "结构 JSON 不存在或不在工作目录内"
    else:
        raw = payload.get("file", "").strip()
        if not raw:
            return None, None, is_framework, "数据图需要数据文件（CSV/TSV）；框架图请填结构 JSON 或使用 JSON 模态"
        data_path = inside(raw)
        if not data_path or not data_path.exists():
            return None, None, is_framework, "数据文件不存在或不在工作目录内"

    cmd = [sys.executable, str(SCRIPTS / ("render_framework_svg.py" if is_framework
                                          else "render_empirical_chart.py"))]
    if is_framework:
        cmd += [str(structure_path or "")]
        cmd += ["--out-dir", str(out_dir),
                "--print-width-mm", str(payload.get("w") or 150),
                "--dpi", str(payload.get("dpi") or 300),
                "--font-scale", str(payload.get("fs") or 1.0),
                "--cjk-style", payload.get("cjk") or "songti",
                "--svg-text-mode", "none", "--min-font-pt", "9"]
        if payload.get("fig"):
            cmd += ["--figure-number", str(payload["fig"])]
        return cmd, out_dir, True, None

    header, numeric, categorical = columns_of(data_path)
    if kind == "auto":
        kind = suggest_kind(data_path, numeric, categorical)

    year_like = next((c for c in numeric + categorical
                      if c in {"年份", "年度", "日期"}), None)
    x = payload.get("x") or year_like or (categorical[0] if categorical
                                          else (numeric[0] if numeric else header[0]))
    y = payload.get("y") or next((c for c in numeric if c != x),
                                 header[-1] if len(header) > 1 else header[0])
    g = payload.get("g") or (next((c for c in categorical if c != x), "")
                             if categorical else "")

    cmd += [str(data_path), "--chart-type", kind,
            "--title", payload.get("title") or "自动配图（请替换图题）"]
    if x:
        cmd += ["--x-col", x]
    if y:
        cmd += ["--y-col", y]
    if g and kind in {"stacked_bar", "grouped_bar", "heatmap", "sankey_flow", "table"}:
        cmd += ["--group-col", g]
    if payload.get("mode") == "pct" and kind == "stacked_bar":
        cmd.append("--percent")
    if payload.get("dir") == "h" and kind in {"grouped_bar", "stacked_bar"}:
        cmd += ["--horizontal", "--sort", payload.get("sort") or "desc"]
    elif payload.get("dir") == "h":
        cmd += ["--horizontal"]
    if payload.get("focus"):
        cmd += ["--focus", payload["focus"]]
    if payload.get("focusx"):
        cmd += ["--focus-x", payload["focusx"]]
    if payload.get("mult") == "on" and kind in {"trend_line", "grouped_bar"}:
        cmd.append("--small-multiples")
    if payload.get("vals") == "on" and kind in {"stacked_bar", "grouped_bar"}:
        cmd.append("--show-values")
    cmd += ["--unit", payload.get("unit") or "件"]
    for key, flag in (("src", "--source"), ("per", "--period"), ("scp", "--scope")):
        if payload.get(key):
            cmd += [flag, str(payload[key])]
    if payload.get("fig"):
        cmd += ["--figure-number", str(payload["fig"])]

    cmd += ["--out-dir", str(out_dir), "--print-width-mm", str(payload.get("w") or 150),
            "--dpi", str(payload.get("dpi") or 300),
            "--font-scale", str(payload.get("fs") or 1.0),
            "--cjk-style", payload.get("cjk") or "songti",
            "--palette-preset", payload.get("ramp") or "cprint",
            "--svg-text-mode", "none",
            "--min-font-pt", "9"]
    return cmd, out_dir, False, None


def load(path):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def build_state(target):
    """从渲染目录组装回传状态（SVG 文本、图注、核对、摘要）。"""
    target = Path(target)
    svg_path = next((p for p in [target / "chart.svg", target / "framework.svg"] if p.exists()), None)
    caption_path = target / "caption.md"
    audit = load(target / "text_audit.json") or {}
    delivery = load(target / "delivery_check.json") or {}
    stats = load(target / "stats_summary.json") or load(target / "framework_summary.json") or {}
    return {
        "svg": svg_path.read_text(encoding="utf-8") if svg_path.exists() else "",
        "caption": caption_path.read_text(encoding="utf-8") if caption_path.exists() else "",
        "checks": delivery.get("auto", []),
        "manual": delivery.get("manual_pending", []),
        "stats": stats,
        "audit": audit,
        "n": stats.get("n"),
        "font_pt": (stats.get("print_size") or {}).get("min_font_pt_at_target"),
        "font": (stats.get("fonts") or {}).get("chinese"),
        "meets": bool((stats.get("print_size") or {}).get("meets_9pt_at_target")),
        "verdict": delivery.get("verdict", ""),
        "verdict_level": delivery.get("verdict_level",
                                      "ok" if delivery.get("auto_failed", 0) == 0 else "fail"),
        "dir": str(target.relative_to(ROOT)) if target.is_relative_to(ROOT) else str(target),
        "files": sorted(p.name for p in target.iterdir() if p.is_file()) if target.is_dir() else [],
    }


def apply_overrides_and_rerender():
    """改词复渲染：在最近命令上追加 --text-overrides 后重新执行。"""
    base = ROOT / LAST["dir"]
    ov_path = base / "text_overrides.json"
    cmd = list(LAST_CMD)
    if "--text-overrides" not in cmd:
        cmd += ["--text-overrides", str(ov_path)]
    else:
        index = cmd.index("--text-overrides")
        cmd[index + 1] = str(ov_path)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode:
        tail = (proc.stderr or proc.stdout).strip().splitlines()
        return {"ok": False, "error": tail[-1] if tail else "复渲染失败"}
    state = build_state(base)
    LAST.update({"svg": state["svg"], "caption": state["caption"],
                 "checks": state["checks"], "manual": state["manual"]})
    return {"ok": True, **state}


class Handler(BaseHTTPRequestHandler):
    def _local_only(self):
        """仅接受本机页面发出的请求，挡跨站 CSRF 与 DNS rebinding。"""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host", "") not in hosts:
            return False
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc not in hosts:
            return False
        return True

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra_headers=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (extra_headers or []):
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._local_only():
            return self._send(403, "forbidden", "text/plain")
        parsed = urlparse(self.path)
        if parsed.path == "/":
            page = (PAGE.replace("__DATA_T__", jsonable(DATA_TEMPLATES))
                        .replace("__FW_T__", jsonable(FRAMEWORK_TEMPLATES))
                        .replace("__DEFAULT_DATA__",
                                 "examples/sample_empirical_cases.csv"
                                 if (ROOT / "examples/sample_empirical_cases.csv").exists() else ""))
            return self._send(200, page)
        if parsed.path == "/api/last":
            if LAST and LAST.get("ok"):
                return self._send(200, jsonable({"ok": True, "svg": LAST["svg"],
                                                 "caption": LAST["caption"],
                                                 "checks": LAST["checks"],
                                                 "manual": LAST["manual"],
                                                 "dir": LAST["dir"]}), "application/json")
            return self._send(200, '{"ok":false}', "application/json")
        if parsed.path == "/api/download":
            kind = parse_qs(parsed.query).get("type", ["svg"])[0]
            if not LAST or not LAST.get("dir"):
                return self._send(404, "not found", "text/plain")
            base = ROOT / LAST["dir"]
            svg = base / ("chart.svg" if (base / "chart.svg").exists() else "framework.svg")
            png = base / ("chart.png" if (base / "chart.png").exists() else "framework.png")
            cap = base / "caption.md"
            target = {"svg": svg, "png": png, "cap": cap}.get(kind)
            if not target or not target.exists():
                return self._send(404, "not found", "text/plain")
            # 友好文件名：图号_图型_标题，避免多图下载时全叫 chart.png 互相覆盖
            summary = load(base / "stats_summary.json") or load(base / "framework_summary.json") or {}
            raw = " ".join(x for x in (summary.get("figure_number"), summary.get("chart_type"),
                                       summary.get("title")) if x)
            stem = re.sub(r'[\\/:*?"<>|〔〕（）()\s]+', "_", raw).strip("_")[:60] or target.stem
            dl = "attachment; filename*=UTF-8''" + quote(stem + target.suffix)
            ctype = {"svg": "image/svg+xml", "png": "image/png"}.get(kind,
                                                                     "text/markdown; charset=utf-8")
            return self._send(200, target.read_bytes(), ctype,
                              extra_headers=[("Content-Disposition", dl)])
        if parsed.path == "/api/json":
            if LAST and LAST.get("dir"):
                base = ROOT / LAST["dir"]
                for name, label in (("chart.json", "chart.json（结构 / 参数）"),
                                    ("render_params.json", "render_params.json（渲染参数）")):
                    if (base / name).exists():
                        return self._send(200, jsonable({"ok": True, "kind": label,
                                                         "text": (base / name).read_text(encoding="utf-8")}),
                                          "application/json")
            return self._send(200, jsonable({"ok": True, "kind": "render_params.json",
                                             "text": json.dumps(PARAMS, ensure_ascii=False, indent=2)}),
                              "application/json")
        return self._send(404, "not found", "text/plain")

    def do_POST(self):
        if not self._local_only():
            return self._send(403, "forbidden", "text/plain")
        global LAST, LAST_CMD
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, UnicodeDecodeError):
            return self._send(200, jsonable({"ok": False, "error": "请求格式有误"}),
                              "application/json")

        if path == "/api/render":
            PARAMS.clear()
            PARAMS.update(body if isinstance(body, dict) else {})
            cmd, out_dir, is_framework, error = build_render(PARAMS)
            if error:
                return self._send(200, jsonable({"ok": False, "error": error}),
                                  "application/json")
            state, err = cached_render(cmd, out_dir, PARAMS.get("w") or 150)
            if err:
                return self._send(200, jsonable({"ok": False, "error": err}), "application/json")
            LAST_CMD = list(cmd)
            LAST = {"ok": True, "dir": state["dir"], "svg": state["svg"],
                    "caption": state["caption"], "checks": state["checks"],
                    "manual": state["manual"], "stats": state["stats"]}
            return self._send(200, jsonable({"ok": True, **state}), "application/json")

        if path == "/api/text-edit":
            if not LAST or not LAST.get("dir"):
                return self._send(200, jsonable({"ok": False, "error": "尚无渲染结果"}),
                                  "application/json")
            base = ROOT / LAST["dir"]
            ov_path = base / "text_overrides.json"
            overrides = load(ov_path) or {}
            tid, new = str(body.get("id", "")), str(body.get("new", ""))
            if not re.fullmatch(r"t\d+", tid):
                return self._send(200, jsonable({"ok": False, "error": "缺少有效的文字定位 id"}),
                                  "application/json")
            overrides[tid] = new  # 精准键：复渲染只改这一处，不动同名项
            ov_path.write_text(json.dumps(overrides, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
            cmd = list(LAST_CMD)
            if "--text-overrides" not in cmd:
                cmd += ["--text-overrides", str(ov_path)]
            else:
                cmd[cmd.index("--text-overrides") + 1] = str(ov_path)
            new_out = ROOT / "out" / "工作台" / f"r{int(time.time() * 1000) % 100000000}"
            if "--out-dir" in cmd:
                cmd[cmd.index("--out-dir") + 1] = str(new_out)
            state, err = cached_render(cmd, new_out, PARAMS.get("w") or 150)
            if err:
                return self._send(200, jsonable({"ok": False, "error": err}),
                                  "application/json")
            LAST["dir"] = state["dir"]
            LAST.update({"svg": state["svg"], "caption": state["caption"],
                         "checks": state["checks"], "manual": state["manual"]})
            return self._send(200, jsonable({"ok": True, **state}),
                              "application/json")

        if path == "/api/structure":
            doc = body if isinstance(body, dict) else None
            if doc is None:
                try:
                    doc = json.loads(str(body))
                except ValueError:
                    return self._send(200, jsonable({"ok": False, "error": "结构 JSON 语法有误"}),
                                      "application/json")
            target = ROOT / "chart.json"
            target.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            payload = dict(PARAMS)
            payload["file"] = "chart.json"
            payload["tpl"] = "fw:" + doc.get("layout", "layered")
            result = render_via(payload)
            if not result.get("ok"):
                return self._send(200, jsonable(result), "application/json")
            state = result["state"]
            LAST.update({"svg": state["svg"], "caption": state["caption"],
                         "checks": state["checks"], "manual": state["manual"]})
            return self._send(200, jsonable({"ok": True, **state}), "application/json")

        return self._send(404, "{}", "application/json")

    def log_message(self, *args):
        return


RENDER_CACHE = {}          # key -> (state_dict, out_dir_str)；纯 memoization，绝不前端绘图
CACHE_ORDER = []           # 记录插入顺序，超限淘汰最旧
CACHE_MAX = 32


def render_key(cmd):
    """渲染参数指纹：忽略每次都变的 --out-dir，但绑定输入文件内容，
    改数据 / 改 overrides / 改结构 JSON 会自动失效缓存。"""
    parts = []
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        if tok in ("--out-dir", "--text-overrides"):
            i += 2                       # 路径每次都变；overrides 内容已在下方按文件哈希，故跳过值
            continue
        parts.append(tok)
        i += 1
    h = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]
    digest = hashlib.sha1()
    for tok in cmd:
        p = Path(tok)
        if p.is_file() and p.suffix.lower() in {".json", ".csv", ".tsv", ".txt"}:
            digest.update(str(tok).encode("utf-8"))
            digest.update(p.read_bytes())
    return h + ":" + digest.hexdigest()[:16]


def do_render(cmd, out_dir, target_mm):
    """实际执行一次 Python 渲染 + 交付核对 + 组装状态。返回 (state, error)。"""
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode:
        tail = (proc.stderr or proc.stdout).strip().splitlines()
        return None, (tail[-1] if tail else "渲染失败")
    dc = subprocess.run([sys.executable, str(SCRIPTS / "delivery_check.py"), str(out_dir),
                         "--print-width-mm", str(target_mm)],
                        capture_output=True, text=True)
    if dc.returncode and not jsonable(dc.stdout):
        tail = (dc.stderr or dc.stdout).strip().splitlines()
        return None, "交付核对失败：" + (tail[-1] if tail else "")
    return build_state(out_dir), None


def cached_render(cmd, out_dir, target_mm):
    """带缓存的渲染：参数指纹命中且产物仍在则直接复用，跳过子进程（消除重渲染卡顿）。
    返回 (state, error)；error 为 None 表示成功。"""
    key = render_key(cmd)
    hit = RENDER_CACHE.get(key)
    if hit and Path(hit[1]).is_dir() and (Path(hit[1]) / "delivery_check.json").exists():
        return dict(hit[0], cached=True), None
    state, error = do_render(cmd, out_dir, target_mm)
    if error:
        return None, error
    RENDER_CACHE[key] = (state, str(out_dir))
    CACHE_ORDER.append(key)
    while len(CACHE_ORDER) > CACHE_MAX:          # 简单 FIFO 淘汰，防无界增长
        RENDER_CACHE.pop(CACHE_ORDER.pop(0), None)
    return dict(state, cached=False), None


def render_via(payload):
    """与 /api/render 相同的渲染入口（供结构应用复用），走同一缓存。"""
    cmd, out_dir, is_framework, error = build_render(payload)
    if error:
        return {"ok": False, "error": error}
    state, err = cached_render(cmd, out_dir, payload.get("w") or 150)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "dir": state["dir"], "state": state, "cached": state.get("cached", False)}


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
