---
name: legal-paper-figure
description: 根据法学论文草稿/提纲与已有脱敏数据，为指定段落制作实证统计图（趋势/堆叠/分组/箱线/桑基/热力/饼图/对照表）、分层审查路径图、治理架构图、泳道流程图与四象限矩阵。确定性 Python 渲染（零数值幻觉），输出可编辑分层 SVG 与 300 DPI PNG 终稿，附规范图题、来源注与绑定统计值的正文描述。触发词：法学论文配图、论文插图、实证图表、框架图、泳道图、流程图、灰度印刷、图注、样图模仿。
metadata:
  version: 0.2.5
---

# 法学论文合规配图

## 1. 触发条件

面向法学院本科生、研究生、高校法学研究人员和司法实证研究者。典型任务是"我已有一版草稿和数据，请给实证结果、制度方案或这段适用原则配图"。也处理目标和口径已明确的单图请求，以及"照这张样图的感觉重绘"的样板模仿请求。绘制依据由用户提供。纯插画、因果推断和权责法律核验超出本流程范围。

## 2. 输入材料

接受论文草稿、提纲或要配图的相关段落，以及 UTF-8 CSV、TSV、JSON 对象数组或经确认的框架 JSON（layered / governance / swimlane）。只需提供任务涉及的章节。数据处理需要已有脱敏表；方案与解释图可直接依据草稿。演示可使用明确标注的合成数据。记录图题、计数单位、时间范围、来源、纳入和排除口径。

**样式意图接口**（三种形态均可，见 [样式采集指南](references/intake-style-guide.md)）：
- 自然语言描述想要效果；
- bullet points / 关键词（图型、配色、宋体/仿宋/楷体、图例位置）；
- 一张成熟期刊插图作样板：仅提取构图、配色、纹理、字体风格写入 `style.json`，**绝不提取样图数据**。

**输入就绪度**：按 [输入就绪度标准](references/input-readiness.md) 判定 L0（仅想法，不渲染，先补数据）/ L1（聚合表，可发表）/ L2（编码表，深度统计）。

## 3. 处理步骤

1. **环境自检**（首次或环境变化时）：运行 `scripts/setup_environment.py`，探测 OS / Python / matplotlib / 中文字体，`--install` 补装 Python 包；缺失项给出 macOS / Windows / Linux 各自处理命令，并按 Word / LaTeX / Agent 三种文档工作流给交付建议。
2. **本地预检**：先用 `scripts/validate_and_mask.py <文件> --mode check` 扫描表格、结构 JSON 或 Markdown/TXT 段落，再读取通过预检的内容。Word 草稿可由用户提供匿名节选或本地提取指定章节后预检。通过后仍需核对自由文本与稀有组合。
3. **按正文定位与样式采集**：若给出整篇草稿，先找出确实需要借图理解的段落，为每张图记下章节、原文锚点、该图要回答的问题及依据。询问样式意图（图型偏好、灰度/彩色、中文字体风格、有无样板图；已给信息跳过对应问题）。
4. **路由与参数映射**：数据部分确认观察单位、分组、分母与缺失值口径，再映射到现有列；方案部分提取主体、措施和实施关系并保留"拟议"性质；路径/原则部分提取触发条件、先后顺序、分支、例外或层级。将已确认的节点和箭头转为 JSON。对照 [选图矩阵](references/chart-selection-matrix.md) 与 [期刊图式参考](references/journal-figure-patterns.md)。多条序列交叉时优先统一口径分面或带数值的灰度热力图；多角色多阶段优先泳道图。
4b. **可选：参数工作台（两种呈现）**：
   - 宿主支持对话内交互组件时，直接把同一套参数（图型、列选择、读数标注、版式与印刷、来源口径）渲染成对话内面板，用户点选后由本技能执行渲染并回贴成品图与审计文件；
   - 纯命令行环境或宿主无交互组件时，运行 `python scripts/build_workbench.py --out workbench.html --data 数据表.csv [--preview out/chart.png]` 生成本地页面：`--data` 会读取表头生成列下拉，`--preview` 把上一版 Python 渲染结果嵌入页面供实寸对照（重跑同一命令即刷新）。
   两种呈现都**只产出参数与命令，不绘图**，图形仍由脚本确定性生成，避免浏览器即兴作图造成数值与文字失真。

5. **本地渲染**：统计图 `scripts/render_empirical_chart.py`，框架/流程 `scripts/render_framework_svg.py`（执行 `--help` 查看 CLI）。在用户数据的工作目录内使用新输出目录。编辑迭代使用后期编辑通道（见第 4 节），输出默认 `--svg-text-mode none`（SVG 真文字可编辑）。
6. **灰度核验与文字校对**：按版芯缩放打开图，检查线型、纹理、字号、切边、箭头终点；对照 `text_audit.json` 逐条核对图内文字（防错字）。难以辨读时缩短标签或拆图重渲染。按 [视觉规范](references/cssci-visual-spec.md) 复核。
7. **交付图、注和正文**：用 [图注指南](references/caption-citation-guide.md) 对照 `caption.md` 与摘要 JSON，标明具体插入位置；多图任务附配图清单。用户确认无错字、清晰可读后，交付 300 DPI PNG 终稿 + 分层 SVG 源。

## 4. 规则与工作流

模型负责意图解析、字段映射、样式特征提取、提取经确认的节点关系与校阅文稿。Python 计算数据、占比和分位数，并用同一统计结果确定性渲染和生成正文初稿。所有正文数值绑定 `stats_summary.json`。统计解释限定在给定样本与观察口径。

**后期编辑通道**（改图不重新写 prompt）：
| 需求 | 手段 |
| --- | --- |
| 整体换色 | `--palette "#hex1,#hex2,..."`，或写在 `style.json` 里（支持字符串与数组；须为 `#RGB`/`#RRGGBB`，至少 2 色，系列多于色数时自动循环取色） |
| 中文字体风格 | `--cjk-style songti / fangsong / kaiti / auto`；数字与西文固定 Times New Roman；指定风格缺字自动回退并在摘要记录 `cjk_style_fell_back` |
| 图内文字整体放大 | `--font-scale`（0.5–3，只放大文字；溢出版面时脚本自动逐级回收并在摘要记录 `font_scale_applied`） |
| 印刷后字号够不够 | `--print-width-mm`（默认 150mm）：**先把画布缩到目标版宽再排版**，图内字号即印刷字号。框架图会在该版宽下自动收缩到不溢出，并上报 `min_font_pt_at_target` 与 `meets_9pt_at_target`；低于 9pt 时给出"缩短标签／减少节点／拆图"的具体建议 |
| 图注关注点 | `--focus 类别名`、`--focus-x 2024`，不填时描述最高组合 |
| 读数标注 | `--show-values` 柱顶件数或占比（窄区块自动省略）、`--show-median` 箱线中位数、`--legend-steps` 热力分档图例、`--show-totals` 桑基节点合计；饼图图例默认同时给件数与占比 |
| 命名色阶 | `--palette-preset cprint`（纯正黑白灰，C 刊印刷）/ `coolink`（低饱和冷墨蓝） |
| 域外主体 | 结构 JSON 中给分区加 `"boundary": true`，渲染为虚线框＋浅底，与域内实线框双编码 |
| 构型骨架 | `render_framework_svg.py --emit-preset triad-dual-track\|crown-crescent` 先生成可编辑 JSON，再改节点 |
| 位图分辨率 | `--dpi 300\|600`（默认 300，投稿够用；600 供高清印刷） |
| 实寸自检 | `--self-check-mm 155` 另存 `self_check.png`，在 Word 中按 1:1 插入即可目检真实字号 |
| 多图统一风格 | `--style-file style.json`（含以上各项） |
| 单元素微调 | 直接在 Word/Illustrator 打开 SVG（`--svg-text-mode none` 为真 `<text>` 元素，`path` 为字形轮廓归档版） |
| 数值/口径变更 | 改数据或参数后复渲染，禁止手改图内数字 |

## 5. 输出格式

默认输出：300 DPI PNG 终稿（白底）、可编辑分层 SVG（真文字，`--svg-text-mode path` 可切换为字形轮廓归档版）、`caption.md`（图题+来源注+正文描述）、`stats_summary.json` / `framework_summary.json`（数值、字体绑定与印刷有效字号审计）、`text_audit.json`（图内文字逐条清单，含重复出现的次数）。

门槛口径：趋势图脚本硬门槛为 2 个年度点（`--count-rows`/缺值仍受组合完整性约束），参考文件建议 ≥3 年才能称"趋势"，2 年只宜称"变化"并在正文措辞中体现。饼图类别 ≤6，且只接受单维构成：传入分组列时按轴标签合并求和（不再相互覆盖）。图例默认置于图外，位置由脚本按版面决定，不支持自定义锚点。图号默认留待排版，`--figure-number` 可写入。框架图可 `--svg-only`。终稿位图仅 PNG；实际字体绑定与文字复核状态写入摘要。

清单与字号口径：`text_audit.json` 的 `all_text` 是按图面片段回溯合并后的原始文字（含出现次数与相对位置），`svg_fragments` 为 SVG 逐行片段，未画出的候选刻度不再混入；`print_size.min_font_pt_at_target` 为按 `--print-width-mm` 换算的印刷有效字号。框架图在 150mm 版芯下受节点框宽限制，实测约 6.6–8.0pt，低于 9pt 时脚本写入 `print_size.note` 提示缩短标签、减少节点或拆图——不要直接以小字号成品贴入论文。

## 6. 异常分支

- `E_PRIVACY`（退出 3）阻断流程。给出脱敏指引，要求在本地删除直接标识符或先聚合，之后重新预检。自动遮盖仅用于生成待人工审阅的副本。
- `E_FIELDS`、`E_NUMBER`、`E_SAMPLE`（退出 2）核对字段、计量单位、组别和分母。只有已确认的零值才显式填 0。箱线图每组少于 5 条时改为点表。
- `E_FONT` 补齐具有相应字形的中文字体；指定的 `--cjk-style` 缺失时自动回退并记录 `cjk_style_fell_back`。Times New Roman 缺失时，用户可明确接受 `--allow-latin-fallback`，复核字体披露后再投稿。
- `E_LAYOUT` 缩短标签、减少系列或拆图；`E_DEP` 先完成第 3 节步骤 1 环境准备。错误以稳定代码和中文指引返回。

## 7. 人工复核节点

- **渲染前**：确认图表类型、观察单位、统计口径、期刊体例或框架方向与权责表述；有样板图时确认提取的样式特征清单。
- **贴入论文前**：依据 `text_audit.json` 逐条核对无错字；在预定版宽复核灰度辨识、清晰度（字号等效 ≥9pt）；抽核统计值、分母、图题、来源和字体；框架图逐条核对箭头与原材料的对应关系。

## 8. 权限与日志要求

代码可放在工作目录之外；用户输入、缓存、日志和输出限定在当前工作目录，校验解析后的路径。全部脚本离线运行，禁止联网外传用户数据；模型仅接收用户授权的制图指令与所需脱敏摘要。每次业务调用追加 `.legal_figure_audit.jsonl`，仅记录 UTC 时间、任务类型、图表模板、预检状态和相对输出路径，不落盘敏感原文。使用泛化文件名。

## 9. 数据来源、字段、处理和脱敏规则

遵循 [数据契约与脱敏规则](references/compliance-desensitize.md)。频数表给类别和非负整数计数；逐行编码表经确认每行是独立观察单位后可用 `--count-rows`；分组图另给分组列；箱线图每行一条匿名观测；桑基图需起点、终点及可比频数；框架图需经确认的节点与关系，条件可作为箭头标签。样板图仅允许提取样式特征（见 references/intake-style-guide.md 三条红线）。

## 10. 运行环境

Python 3.9+，命令式运行，无需图形界面。`scripts/setup_environment.py` 自动探测并按平台给安装指引；按环境准备字体与 Matplotlib 后可离线执行。依赖安装示例 `python -m pip install "matplotlib>=3.8,<3.11"`；离线环境可用内部轮子库。兼容 macOS、Windows、Linux；实际验证环境随测试包披露。

## 11. 依赖与组件披露表

| 组件 | 用途 | 许可和本地处理 | 替代或降级 |
| --- | --- | --- | --- |
| 宿主 Agent 模型（可替换） | 意图映射、样式特征提取与文稿复核 | 随宿主许可和设置，脚本不调用模型 API | 手动指定 CLI 参数即可全量运行 |
| Matplotlib >=3.8,<3.11 | PNG 与 SVG（文字可编辑/轮廓两种模式），Agg 无 GUI 后端 | Matplotlib License（基于 PSF），本地离线，无上传 | 可换同等渲染后端，需复核统计映射和字形 |
| pandas | 可用于外部数据准备 | BSD-3-Clause，本实现无依赖 | Python 标准库 csv |
| Python 标准库 | csv、json、re、decimal、statistics、pathlib 等读表与计算 | Python 软件基金会许可，本地离线 | 标准 Python 自带 |
| 系统字体 | 宋体/仿宋/楷体风格 + Times New Roman 数字 | 随安装来源自行核对许可，使用包不分发字体文件 | 中文风格缺失自动回退并记录；拉丁替代需显式启用 |

## 附：知识库与验证材料

- [期刊图式参考](references/journal-figure-patterns.md)：基于 CSSCI 法学刊物样图库（200+ 图件记录、29 刊覆盖）提炼的图式选择与真实用例。
- [样式采集指南](references/intake-style-guide.md) / [输入就绪度标准](references/input-readiness.md)：输入端接口。
- 样图库与全部实测图件见测试包 `legal-paper-figure-testpack/`。
