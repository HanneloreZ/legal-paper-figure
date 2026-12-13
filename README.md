# legal-paper-figure

法学论文合规配图 Skill —— 为法学实证论文与教义/治理类论文生成可发表的统计图、审查路径图、治理架构图与泳道流程图。

**核心原则**：大模型只做意图解析、内容分类与参数映射，**统计计算与图形渲染 100% 由本地 Python 脚本确定性完成**，从机制上杜绝数值幻觉。

## 它解决什么

| 常见痛点 | 本项目的处理 |
| --- | --- |
| Excel 截图分辨率低、中英字体混排混乱 | 自动绑定宋体/仿宋/楷体 + Times New Roman，输出 300 DPI PNG |
| 通用 AI 绘图工具数值幻觉、中文乱码 | 数值只来自你的数据表与脚本统计输出，正文描述逐数绑定 |
| 法学核心期刊纸质版黑白印刷，彩色图糊成一片 | 5 级灰度阶梯 + 斜线/点阵纹理（Hatching）+ 虚实线型 |
| 图题、来源注不符合《法学引注手册》体例 | 自动产出图题 + 来源注（含 N、样本区间、清洗口径）+ 100–150 字客观统计描述 |
| 生成后难以微调，只能反复改 prompt | 分层 SVG 源（真 `<text>` 元素）+ 调色板/字体风格/字号一键复渲染 |

## 能力

**实证统计图**（`scripts/render_empirical_chart.py`）：`trend_line` 趋势折线、`stacked_bar` 堆叠柱、`grouped_bar` 分组柱、`box_plot` 箱线、`sankey_flow` 桑基流转、`heatmap` 灰度热力、`pie` 饼图（单维构成，≤6 类）、`table` 对照表（自动补行/列/总计）。

**框架与流程图**（`scripts/render_framework_svg.py`）：`layered` 分层审查路径、`governance` 多主体治理架构、`swimlane` 角色×阶段泳道图、`quadrant` 四象限类型矩阵。

**输入端接口**：接受论文草稿/段落、脱敏 CSV/TSV、结构 JSON，也接受自然语言、bullet points 或一张成熟样图作样板（仅提取样式特征，不读取样图数据）。

**输出端**：可编辑分层 SVG + 300 DPI PNG 终稿 + `caption.md`（图题/来源注/正文描述）+ `stats_summary.json` / `framework_summary.json`（数值、字体绑定与印刷有效字号审计）+ `text_audit.json`（图内文字逐条校对清单，含出现次数与位置）+ `delivery_check.json` / `核对清单.md`（交付核对）。

## 快速开始

```bash
# 1. 环境自检（探测 OS / Python / matplotlib / 中文字体）
python skills/legal-paper-figure/scripts/setup_environment.py

# 2. 脱敏预检（命中案号/身份证/手机号即阻断，退出码 3）
python skills/legal-paper-figure/scripts/validate_and_mask.py examples/sample_empirical_cases.csv --mode check

# 3. 渲染实证图
python skills/legal-paper-figure/scripts/render_empirical_chart.py \
  examples/sample_empirical_cases.csv \
  --chart-type stacked_bar --title "样本裁判结果构成" \
  --x-col 年份 --y-col 频数 --group-col 裁判结果 --unit 件 --percent \
  --out-dir out/stacked

# 4. 渲染框架图
python skills/legal-paper-figure/scripts/render_framework_svg.py \
  examples/sample_review_framework.json --out-dir out/layer

# 5. 交付核对（输出 delivery_check.json 与 核对清单.md，退出码 0 = 自动项全通过）
python skills/legal-paper-figure/scripts/delivery_check.py out/layer

# 6. 整篇批量：一张清单出全套图，统一风格并汇总核对表
python skills/legal-paper-figure/scripts/render_batch.py 配图清单.csv --style style.json --out-dir out/全篇
```

清单每行描述一张图：图号、图型、标题、数据/结构文件、列名、占比与横向排序开关、来源三要素，以及**建议插入位置（章节锚点）**和**该图回答什么问题**。脚本逐图渲染、逐图核对，最后汇总 `全篇核对表.md`。

## 后期编辑（无需重写 prompt）

```bash
--horizontal --sort desc            # 长机构名/案由改横向条形并按大小排序
--small-multiples                   # 多序列时序拆同构面板，共用纵轴便于跨图比较
--cjk-style songti|fangsong|kaiti|auto   # 中文风格；数字西文优先 Times New Roman，缺失自动降级并披露
--palette "#1f1f1f,#595959,#999999"      # 整体换色，SVG/PNG 同步（也支持 style.json 里写数组）
--print-width-mm 150                     # 先定目标版芯宽，再让字号适配它（默认 150mm）
--font-scale 1.15                        # 图内文字相对放大（0.5–3）
--focus 全部支持 --focus-x 2024           # 让图注回答你关心的问题，而不是默认取最大值
--show-values / --show-median            # 柱顶读数、箱线中位数
--legend-steps / --show-totals           # 热力图分档图例、桑基节点合计
--style-file style.json                  # 同一论文多图统一风格（可含以上全部键）
--svg-text-mode none|path                # 真文字可编辑 / 字形轮廓归档
```

--palette-preset cprint|coolink       # 命名色阶：C 刊黑白灰 / 低饱和冷墨蓝
--dpi 600                             # 高清位图（默认 300）
--self-check-mm 155                   # 另存实寸预览 self_check.png，Word 1:1 目检字号
--min-font-pt 9                       # 小字自动抬升下限（分档图例、柱顶读数等）
--emit-preset triad-dual-track        # 先生成构型骨架 JSON（三极双轨 / 顶冠双列·外环）
```

结构 JSON 中给分区加 `"boundary": true`，可把域外主体渲染成虚线框，与域内实线框形成双编码。

### 一键工作台（推荐入口）

```bash
python scripts/workbench_serve.py --root .   # 仅监听 127.0.0.1，数据不出机器
```

浏览器打开后只需三步：填数据文件 → 选图型（或留空自动推荐）→ 填图题，点「生成」即出预览图与核对结论。其余参数（列名、占比/横向、字体、色阶、版芯宽、字号、DPI、图号、来源三要素）收在折叠的"高级设置"里，且全部有默认值。

**渲染仍由本地 Python 完成**：页面不含任何绘图代码（可用 `grep -E "getContext|drawImage|appendChild|<canvas"` 验证命中为 0），服务端只是把请求转发给本技能的渲染脚本，并回贴产物与核对结论。

### 参数页（离线备用）

无法起服务时，运行：

```bash
python scripts/build_workbench.py --out workbench.html --data 你的表.csv --preview out/图1/chart.png
```

页面提供 14 种图型/构型、CSV 列名下拉、读数标注（占比/横向排序/柱顶数值/中位数/热力分档/桑基合计/图注关注类别）、版式与印刷（中文字体、字号档、色阶、版芯宽、DPI、实寸自检）与来源口径设置，一键导出 `chart.json` / `style.json` 并复制渲染命令。框架图骨架随控件**实时改写**；一旦手动编辑过 JSON 文本框，切换控件不再覆盖你的修改。

**工作台只生成参数，不绘图**——页面内不含任何绘图代码（无 `getContext`/`drawImage`/动态 SVG 拼接），图形始终由 Python 脚本确定性渲染；`--preview` 展示的也是 Python 的产物。

单元素微调：直接在 Word（2016+ 可插入 SVG）、Illustrator 或 Inkscape 中打开 SVG，节点与图层均为独立可编辑对象。数值与口径变更请改数据或参数后复渲染，不要手改图内数字。

## 印刷有效字号（重要）

有效字号 = 图内字号 ×（目标版芯宽 ÷ 画布宽），这是物理约束，**整体放大画布并不会让印出来的字变大**。因此正确顺序是：

1. 先按目标版芯出图：`--print-width-mm 150`（单栏）或 `170`（通栏）；
2. 看输出摘要里的 `print_size.min_font_pt_at_target` 与 `meets_9pt_at_target`；
3. 达不到 9pt 时的有效手段：缩短类别标签 → 减少系列或节点数量 → 拆图。

脚本会在给定版宽下自动逐级收缩文字直到不溢出版面，并把实际生效倍数写入 `font_scale_applied`——**不会假装放大成功**。若仍低于 9pt，会在 `print_size.note` 中给出具体处置建议。

`text_audit.json` 说明：`all_text` 是按图面片段回溯合并后的原始文字（含出现次数与相对位置），`svg_fragments` 是 SVG 中逐行显示的文字，未画出的候选刻度不会混入清单。

## 目录结构

```text
skills/legal-paper-figure/
├── SKILL.md                      # Agent Skills 规范说明书（11 项要素）
├── references/                   # 知识库：图式范式规则库（42 刊 133 条记录）、选型矩阵、
│   └── ...                       # 视觉规范、图注体例、脱敏规则、输入就绪度、样式采集接口
└── scripts/                      # 纯 CLI，本地离线，零网络请求
examples/                         # 脱敏合成示例数据（非真实案件）
```

## 安全与合规

- 全脚本离线运行，不外传任何用户数据；日志仅记录任务类型与相对路径，不落盘敏感原文。
- 示例数据均为合成或脱敏聚合数据，不含真实案号、当事人姓名、证件号或联系方式。
- 本仓库不包含任何期刊原文图片，规避二次分发版权问题。

## 依赖

| 组件 | 用途 | 许可 |
| --- | --- | --- |
| Python ≥ 3.9 | 运行环境 | PSF |
| matplotlib ≥3.8,<3.11 | 确定性渲染 | Matplotlib License（基于 PSF） |
| 系统字体 | 宋体/仿宋/楷体 + Times New Roman | 随安装来源，本仓库不分发字体 |

本仓库不含二进制资源与模型权重，全部为纯文本 Markdown 与 Python 源码。

## License

本项目采用**源码可见许可**（详见 [LICENSE](LICENSE)），并非 OSI 认证的开源许可证。要点：

- ✅ 允许：个人学习、研究，以及本人日常法学论文写作中的非商业使用
- ❌ 禁止：商业使用；用于各类竞赛、征文、评奖、项目申报；未经授权的二次发布、镜像、打包分发；去除署名与许可文本
- ⚠️ 责任：使用者须自行完成数据脱敏、统计口径核对与学术规范审查；本项目不提供法律意见，也不对生成结果作担保

第三方依赖（Python、matplotlib）各自适用其原始许可，本条款不予改变。本仓库不包含任何期刊原文图片、论文全文或字体文件。

如需超出上述范围的授权（商业使用、参赛征文、二次发布或打包分发等），请**先通过本仓库的 [Issues](../../issues) 提出书面申请**，或在双方同意的情况下经 GitHub 私信联系作者；取得书面许可前请勿进行上述行为。申请时请说明用途、范围与期限。
