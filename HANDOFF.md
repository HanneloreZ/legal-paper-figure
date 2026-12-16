# HANDOFF: legal-paper-figure 视觉重构执行指令书（v0.9.1 -> v0.9.2）

> **执行纪律（必须严格遵守）**：
> 1. **禁止自由发挥审美**：所有色值、字号、间距、线宽、布局公式均已写死，不得自行更换配色、添加花哨图形或修改版宽逻辑。
> 2. **严格遵守文件白名单**：只能新增/修改白名单内文件，严禁修改白名单以外的任何文件。
> 3. **保持 CLI 与交付契约兼容**：不得删除已有命令行参数、不得改动 `framework_summary.json` / `stats_summary.json` / `text_audit.json` / `caption.md` 的顶层字段名、不得破坏 `t0/t1` 可编辑文字 ID 机制。
> 4. **先验证再交付**：每完成一个 Task，必须执行对应的验收命令并贴出真实终端输出，全部通过后才能进入下一个 Task。

---

## 文件权限范围

### Allowlist（仅允许改动以下文件）
- `[NEW]` `skills/legal-paper-figure/scripts/framework_grid_svg.py`
- `[EDIT]` `skills/legal-paper-figure/scripts/render_framework_svg.py`
- `[EDIT]` `skills/legal-paper-figure/scripts/render_empirical_chart.py`
- `[EDIT]` `skills/legal-paper-figure/references/cssci-visual-spec.md`（仅在 Task 2 完成后同步字号/字体说明，可选）

### Denylist（严禁触碰）
- `skills/legal-paper-figure/scripts/workbench_serve.py`
- `skills/legal-paper-figure/scripts/build_workbench.py`
- `skills/legal-paper-figure/scripts/validate_and_mask.py`
- `skills/legal-paper-figure/scripts/delivery_check.py`
- `skills/legal-paper-figure/scripts/framework_d2.py`
- `skills/legal-paper-figure/scripts/framework_gv.py`
- `tests/*`（只运行，不得通过删改测试来骗过报错）

---

## Task 1：新建确定性 CSSCI 等宽网格框架引擎，并设为默认后端

### 1.1 新建 `skills/legal-paper-figure/scripts/framework_grid_svg.py`

实现核心函数：
```python
def draw_grid_framework(plt, mode, sections, nodes, edges, boundaries=(),
                        print_width_mm=150.0, cjk_style="auto"):
    """返回与 draw_graph 兼容的 5 元组: (fig, ax, node_texts, edge_texts, meta)"""

```

#### A. 坐标与版芯硬规约（全部采用毫米 `mm` 坐标系）

* 画布宽度直接锁定：`W_mm = float(print_width_mm)`（默认 `150.0`），绝不先画大图再缩放。
* 物理尺寸换算：`MM_PER_IN = 25.4`，最终 `fig, ax = plt.subplots(figsize=(W_mm / 25.4, H_mm / 25.4))`，`fig.subplots_adjust(left=0, right=1, top=1, bottom=0)`，`ax.set(xlim=(0, W_mm), ylim=(H_mm, 0))`，`ax.axis("off")`。
* 外边距：`MARGIN_X = 3.0`，`MARGIN_Y = 3.0`。
* 右侧回流轨道宽度：
* 定义分区序 `sec_order = {sid: i for i, sid in enumerate(sections)}`。
* 若存在任意边满足 `sec_order[nodes[s][0]] > sec_order[nodes[d][0]]` 或 `kind == "feedback"`，则预留 `RAIL_W = 11.0`，否则 `RAIL_W = 0.0`。


* **等宽拉通分区带（核心视觉规范）**：
* 所有分区外框共享完全一致的左右边界：
`BAND_X0 = MARGIN_X`
`BAND_X1 = W_mm - MARGIN_X - RAIL_W`
`BAND_W = BAND_X1 - BAND_X0`
* 分区标题放在**左侧固定竖栏**（彻底杜绝垂直箭头穿标题字）：
`TITLE_COL_W = 22.0`
`CONTENT_X0 = BAND_X0 + TITLE_COL_W`
`CONTENT_W = BAND_W - TITLE_COL_W`
* 分区之间垂直间距：`BAND_GAP = 8.5`（mm）。



#### B. 真实字体宽度测量与自动折行

* 从 `render_empirical_chart` 导入 `CJK_STYLE_PRESETS`，用 `matplotlib.font_manager.findfont` 查找首个可用字体并加载 `FT2Font` 测宽：
```python
ft.set_size(font_pt, 72)
ft.set_text(text, 0)
w_mm = (ft.get_width_height()[0] / 64.0) * 25.4 / 72.0

```


* 若 `FT2Font` 不可用，降级估算：全角字符宽 `font_pt * 1.02`，半角宽 `font_pt * 0.56`，再乘 `25.4 / 72.0`（禁止使用 `1.36` 系数）。
* 实现 `wrap_text_mm(text, max_w_mm, font_pt)`：优先在 `、，；/与及` 处断行，超出则按字符精确断行。

#### C. 分区内子行拓扑与节点排布

* 对每个分区 `sid`，取出其包含的节点列表 `sec_nodes`（保持输入顺序）。
* 计算分区内子行号 `sub_rank`（解决同分区上下游关系，如“是否属变通事项 -> 经济特区法规 / 管理措施”）：
* 初始化所有 `nid in sec_nodes` 的 `sub_rank[nid] = 0`。
* 迭代松弛（最多 `len(sec_nodes)` 轮）：对每条两端都在 `sec_nodes` 内且 `kind != "feedback"` 的边 `(s, d)`，若 `s != d`，置 `sub_rank[d] = max(sub_rank[d], sub_rank[s] + 1)`（若成环则在达到 `len(sec_nodes)-1` 时停止）。


* 按 `sub_rank` 升序分组为若干行 `rows = [row0, row1, ...]`。
* 同一子行内节点均匀分布：
* 内边距 `PAD_X = 4.0`，节点横向间距 `NODE_GAP_X = 4.5`。
* 单节点最大可用宽：`slot_w = (CONTENT_W - 2 * PAD_X - NODE_GAP_X * (k - 1)) / k`。
* 节点实际宽：
* 当 `k == 1` 时：`node_w = min(slot_w, max(measure_w + 8.0, CONTENT_W * 0.48))`，居中放置。
* 当 `k >= 2` 时：`node_w = slot_w`（同排节点等宽对齐，视觉最规整）。


* 节点文字字号：主标签 `9.0pt`，子条目（仅 `expand=True` 时显示）`8.0pt`，行高 `line_h_mm = font_pt * 1.32 * 25.4 / 72.0`。
* 节点高度：`node_h = max(9.0, text_total_h_mm + 4.8)`；同一子行所有节点统一取该行最大 `node_h`（同排等高对齐）。
* 子行间距：`SUB_ROW_GAP = 7.0`；分区上下内边距：`BAND_PAD_Y = 4.0`。
* 分区总高度：`band_h = 2 * BAND_PAD_Y + sum(row_heights) + SUB_ROW_GAP * (len(rows) - 1)`，且不小于左侧标题文字所需高度 `+ 6.0`。



#### D. 极简 CSSCI 视觉样式（严格禁止菱形/六边形/旗形/淡蓝紫底色）

* 所有节点统一使用**微圆角矩形**（`FancyBboxPatch`，`boxstyle="round,pad=0,rounding_size=1.2"`），`zorder=3`：
* `actor` / `process`：填充 `#FFFFFF`，边框 `#262626`，线宽 `0.8pt`，实线。
* `norm`：填充 `#F1F0EB`，双边框（外框 `#262626` `0.85pt`，内缩 `0.8mm` 内框 `#4A4A4A` `0.45pt`）。
* `decision`：填充 `#EFECE6`，边框 `#1F1F1F`，线宽 `1.0pt`，实线（**绝不画菱形**）。
* `output`：填充 `#ECEFF2`，边框 `#262626`，线宽 `0.8pt`，实线。
* `mechanism`：填充 `#F4F3EE`，边框 `#262626`，线宽 `0.8pt`，实线。
* `external` 或所属分区在 `boundaries` 中：填充 `#FFFFFF`，边框 `#666666`，线宽 `0.8pt`，虚线 `(0, (3.5, 2.0))`。


* 分区背景带（`zorder=0`）：
* 普通分区：内容区填充 `#F8F7F4`，左侧标题栏填充 `#EFEEE9`，外框 `#D4D2CA` `0.6pt` 实线，标题栏右分隔线 `#D4D2CA` `0.5pt` 实线。
* `sid in boundaries`：内容区填充 `#FCFCFB`，左侧标题栏填充 `#F3F2EE`，外框 `#8C8C8C` `0.8pt` 虚线 `(0, (4, 2.2))`。
* 分区标题文字：居中于左侧 `TITLE_COL_W` 栏内，字号 `8.5pt`，加粗，`#222222`，自动折行宽 `TITLE_COL_W - 4.0`。


* 节点文字（`zorder=4`）：
* 若无展开子条目：居中绘制主标签（`9.0pt`，`#1F1F1F`，`linespacing=1.18`）。
* 若有展开子条目（`expand=True` 且 `lines` 非空）：合并为一个 `ax.text`（主标签 + `\n` + `"· " + item`），保证与 `node_texts` 一一对应。



#### E. 正交总线连线路由（杜绝穿框、杜绝穿标题）

* 线型表（纯灰黑印刷编码）：
* `authorize`: 实线 `1.1pt` `#1F1F1F`
* `flow`: 实线 `0.85pt` `#262626`
* `guide` / `feedback`: 虚线 `(0, (4, 2.2))` `0.8pt` `#4A4A4A`
* `link`: 点划线 `(0, (4, 2, 1, 2))` `0.8pt` `#4A4A4A`
* `file`: 点线 `(0, (1.4, 1.6))` `0.8pt` `#4A4A4A`
* `supervise`: 实线 `0.8pt` `#4A4A4A`（箭头样式 `o-|>` 或 `-|>`）


* 路由规则（按源节点 `s` 与目标节点 `d` 的 `(sec_idx, sub_rank)` 判定）：
1. **逆向/回流边**（`sec_d < sec_s` 或 `(sec_d == sec_s and sub_d < sub_s)` 或 `kind == "feedback"`）：
* 从 `s` 右边中点 `(sx + sw, sy + sh/2)` 出发，水平向右到专属回流轨道 `rx = BAND_X1 + 3.5 + rail_idx * 2.2`（多条回流边错开），竖直向上至 `d` 右边中点高度 `dy + dh/2`，水平向左接入 `(dx + dw, dy + dh/2)`。
* 边标签放在竖直轨道中点，加白色描边（`withStroke(linewidth=2.4, foreground="white")`），字号 `7.8pt`。


2. **同层同行横向边**（`sec_d == sec_s and sub_d == sub_s`）：
* 若 `d` 在 `s` 右侧相邻：直接直线 `(sx + sw, sy + sh/2) -> (dx, dy + dh/2)`；左侧相邻则反向。
* 若不相邻：从顶部中点向上偏移 `2.5mm` 走浅折线再落入目标顶部中点。


3. **正向向下边**（相邻层或相邻子行）：
* 同一源节点的多条出边**共干分叉**；同层不同源节点的水平总线 `bus_y` 在对应间隙（`BAND_GAP` 或 `SUB_ROW_GAP`）内按序错开 `1.6mm`（范围限制在 `[gap_top + 2.0, gap_bottom - 2.0]`）。
* 若目标节点有多条入边，入点在目标顶边中心 `± min(dw * 0.25, 4.0)` 范围内微距错开，避免箭头叠成一团。
* 折线为 4 点正交路径：`[(exit_x, sy + sh), (exit_x, bus_y), (enter_x, bus_y), (enter_x, dy)]`（若 `abs(exit_x - enter_x) < 0.8`，简化为 2 点直线）。


4. **跨分区正向跳层边**（`sec_d - sec_s >= 2`）：
* 绕行内容区右内侧走廊 `x_corridor = BAND_X1 - 2.0`（或若已有回流轨则走 `BAND_X1 + 1.8`），避免直接斜穿中间层节点。



* 边标签统一规则：`7.8pt`，`#333333`，白色描边 `linewidth=2.4`，放置于折线主中段且优先落在间隙通道内；做一次简单碰撞避让（避免压到任何 `node_box` 或已放置的边标签）。
* **底部单行极简图例**（取代原来的右侧大图例框）：
* 仅当图中出现 `>= 2` 种不同 `edge kind` 时，在画布最底部追加 `6.5mm` 高度，居中横排画出用到的线型示例 + 中文名（`7.8pt`），不额外占用右侧宽度。


* 返回 `meta`：
```python
meta = {
    "engine": "grid",
    "canvas_in": [round(W_mm / 25.4, 2), round(H_mm / 25.4, 2)],
    "canvas_mm": [round(W_mm, 1), round(H_mm, 1)],
    "aspect_ratio": round(W_mm / max(H_mm, 1e-6), 2),
    "boxes": {nid: [round(x, 2), round(y, 2), round(w, 2), round(h, 2)] for nid, (x, y, w, h) in pos.items()},
    "box_list": list(pos.values()),
    "edges_drawn": edges_drawn,
    "edge_crossings": edge_crossings,
}

```



### 1.2 修改 `skills/legal-paper-figure/scripts/render_framework_svg.py`

1. CLI 参数 `--renderer` 修改为：`choices=("auto", "grid", "d2", "graphviz", "matplotlib")`，`default="auto"`。
2. 路由逻辑调整：
* 当 `mode in ("layered", "governance")` 且 `args.renderer in ("auto", "grid")` 时，**跳过 `want_vector`（不调用 D2 和 Graphviz）**，直接进入 Matplotlib 管线并调用 `framework_grid_svg.draw_grid_framework(plt, mode, sections, nodes, edges, boundaries, print_width_mm=args.print_width_mm, cjk_style=args.cjk_style)`。
* 仅当用户显式传入 `--renderer d2` 或 `--renderer graphviz` 时，才执行原来的 `want_vector` 分支。
* 当传入 `--renderer matplotlib` 时，保留旧 `draw_graph` 路径以兼容历史回归测试。


3. 清理 `lint_structure` 中逼迫画花哨图形的扣分项：
* 删除“节点类型单一（全是 process/actor）扣 10 分”的逻辑。
* 删除“所有连线同为一种线型（flow）扣 6 分”的逻辑。
* 保留真正有价值的检查（无连线、单分区堆砌过多节点、超长标签、决策节点出边不足）。



### Task 1 验收标准与命令

执行以下命令，必须全部返回 0 且满足数值指标：

```bash
python3 tests/test_framework_layout.py
python3 skills/legal-paper-figure/scripts/render_framework_svg.py examples/sample_governance_complex.json --out-dir out/verify_complex --print-width-mm 150
python3 skills/legal-paper-figure/scripts/render_framework_svg.py examples/sample_governance_clean.json --out-dir out/verify_clean --print-width-mm 150

```

检查 `out/verify_complex/framework_summary.json` 与 `out/verify_clean/framework_summary.json`：

* `layout_engine == "grid"`
* `print_size.figure_width_mm` 等于 `150.0`（允许误差 `±1.0`）
* `print_size.min_font_pt_at_target >= 7.5`（节点正文为 `9.0pt`，边标签为 `7.8pt`）
* `layout_feedback.box_overlaps == 0` 且 `layout_feedback.text_overflow == 0` 且 `layout_feedback.text_overlaps == 0`
* 输出图纵横比 `W / H` 落在 `0.9 ~ 2.2` 之间（绝不允许出现 `< 0.6` 的长面条图）。

---

## Task 2：外科手术式精修实证统计图（`render_empirical_chart.py`）

只做以下 **5 项精确修改**，严禁重写无关逻辑：

1. **直接按目标印刷版宽初始化画布（消除“先画 190mm 再硬缩 150mm 再暴力抬字号”）**
* 在 `draw_chart`、`draw_table` 以及 `main()` 中：
* `w_in = args.print_width_mm / 25.4`
* 默认高度：`h_in = w_in * (0.60 if args.width == "wide" else 0.70)`
* 横向条形图（`args.horizontal`）：`h_in = max(2.6, 0.38 * len(x_labels) + 1.1)`
* 对照表（`chart == "table"`）：`h_in = max(2.0, 0.30 * (len(x_labels) + 2) + 0.7)`
* 热力图（`chart == "heatmap"`）：`h_in = max(2.5, 0.48 * len(groups) + 1.1)`


* 用该 `(w_in, h_in)` 直接创建 `plt.subplots(figsize=(w_in, h_in), layout="constrained")`。


2. **修正默认中文字体顺序（解决仿宋小字发虚）**
* 修改 `CJK_STYLE_PRESETS["auto"]`：将宋体族提前到首位，去掉 `FangSong` 在 `auto` 中的第一优先级：
`("Songti SC", "SimSun", "NSimSun", "STSong") + _NOTO_SERIF + ("PingFang SC", "Microsoft YaHei") + _NOTO_SANS + _CJK_LAST_RESORT`
* 保留 `CJK_STYLE_PRESETS["fangsong"]` 不变，供显式选择。


3. **将 `draw_table` 改为标准中文学术期刊“三线表”**
* 删除所有单元格灰底（`#e6e6e6`、`#f7f7f5`、`#deddd6`）及所有竖线/内网格线。
* 仅绘制 3 条主横线 + 1 条可选细线：
* 顶线（`y = 0`）：`#1F1F1F`，`linewidth = 1.5`
* 栏目底线（`y = 1`）：`#1F1F1F`，`linewidth = 0.75`
* 合计行上方细线（`y = nrows - 1`）：`#999999`，`linewidth = 0.45`
* 底线（`y = nrows`）：`#1F1F1F`，`linewidth = 1.5`


* 表头加粗，首列左对齐（留 `0.08` 左边距），数据列与合计列右对齐，所有字号统一 `9.0pt`。


4. **优化灰阶、纹理密度与参考线**
* `GRAYS = ("#2B2B2B", "#636363", "#969696", "#C4C4C4", "#EBEBEB")`
* `HATCHES = ("", "//", "..", "\\\\", "xx")`
* `plotting()` 中将 `"hatch.linewidth": 0.42`，`"axes.linewidth": 0.75`，`"xtick.major.width": 0.65`，`"ytick.major.width": 0.65`。
* 所有参考线 `ax.grid(...)` 改为 `color="#E5E5E5", linewidth=0.5, linestyle="-"`（极细实线，不再用粗虚线）。
* `box_plot` 去掉强制 `hatch="///"`，改为 `facecolor="#EAEAEA", edgecolor=INK, linewidth=0.8`，中位线 `linewidth=1.4`。


5. **消除横轴 30° 斜排**
* 在 `draw_chart` 中移除 `rotate = 30` 逻辑。
* 当 `max(map(len, x_labels)) > 5` 且非年份轴时，按每行 5 字自动插入 `\n` 折行，保持 `rotation=0, ha="center"`。



### Task 2 验收标准与命令

```bash
python3 skills/legal-paper-figure/scripts/render_empirical_chart.py examples/sample_empirical_cases.csv \
  --chart-type stacked_bar --x-col 年份 --y-col 频数 --group-col 裁判结果 \
  --title 2021—2026年样本案件裁判结果构成 --unit 件 --show-values --print-width-mm 150 \
  --out-dir out/verify_bar
python3 skills/legal-paper-figure/scripts/render_empirical_chart.py examples/sample_empirical_cases.csv \
  --chart-type table --x-col 年份 --y-col 频数 --group-col 裁判结果 \
  --title 2021—2026年样本案件裁判结果分布表 --unit 件 --print-width-mm 150 \
  --out-dir out/verify_table

```

检查 `out/verify_bar/stats_summary.json` 与 `out/verify_table/stats_summary.json`：

* `print_size.figure_width_mm == 150.0`
* `print_size.meets_9pt_at_target == True`
* 无 `UserWarning`、无文字裁切。

---

## Task 3：全量回归测试与清理

1. 运行仓库现有全部测试：

```bash
python3 tests/smoke_test.py
python3 tests/test_framework_layout.py
python3 tests/test_workbench_state.py

```

2. 如有任何测试因默认渲染器变化导致断言不匹配，先向用户汇报失败详情，**严禁私自删除测试断言**。
3. 输出最终改动文件清单（`git status -s`）与 4 张验收图的路径（`out/verify_complex/framework.png`、`out/verify_clean/framework.png`、`out/verify_bar/chart.png`、`out/verify_table/chart.png`）。
