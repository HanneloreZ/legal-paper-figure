"""Render verified table data as a publication figure and a statistical summary."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
import shutil
from statistics import median
import sys
from tempfile import mkdtemp
import unicodedata
import warnings

sys.dont_write_bytecode = True
from validate_and_mask import UserError, local_path, read_data, run_logged

TEMPLATES = ("trend_line", "stacked_bar", "grouped_bar", "box_plot", "sankey_flow", "heatmap", "pie", "table")
GRAYS = ("#2B2B2B", "#666666", "#D2D2D2", "#E6E6E6", "#F5F5F5")
GRAYS_DEFAULT = GRAYS
# v12 规格1：折线专用深灰阶色板，与柱面填充解耦，杜绝浅灰折线印刷发虚
LINE_GRAYS = ("#1F1F1F", "#4D4D4D", "#767676", "#333333", "#636363")
# 命名色阶预设：C 刊黑白灰（默认）与低饱和冷墨蓝（彩色投稿可用，灰度仍可辨）
PALETTE_PRESETS = {
    "cprint": GRAYS,
    "coolink": ("#162D45", "#2F5267", "#5B8299", "#94B9BA", "#D6E4E5"),
}
COLORS = ("#263d47", "#58757b", "#a08a72", "#b4c6c8", "#e6dad0")
HATCHES = ("", "//", "\\\\", "--", "xx")
STYLES = ("-", "--", "-.", ":", (0, (5, 2, 1, 2, 1, 2)))
MARKERS = ("o", "s", "^", "D", "v")
# 中文风格预设。Linux 上 Noto CJK 的 TTC 常被 matplotlib 注册为
# “…CJK JP”而非 “…CJK SC”，故候选链须含各区域注册名，否则字体已装
# 也会误报 E_FONT；实际绑定名与是否降级写入摘要（cjk_fallback）。
_NOTO_SERIF = tuple(f"Noto Serif CJK {r}" for r in ("SC", "TC", "HK", "JP", "KR"))
_NOTO_SANS = tuple(f"Noto Sans CJK {r}" for r in ("SC", "TC", "HK", "JP", "KR"))
_CJK_LAST_RESORT = ("WenQuanYi Zen Hei", "WenQuanYi Micro Hei")
CJK_STYLE_PRESETS = {
    "auto": ("SimSun", "NSimSun", "STSong") + _NOTO_SERIF + ("Songti SC", "PingFang SC", "Microsoft YaHei") + _NOTO_SANS + _CJK_LAST_RESORT,
    "songti": ("SimSun", "NSimSun", "STSong") + _NOTO_SERIF + ("Songti SC",) + _NOTO_SANS + _CJK_LAST_RESORT,
    "fangsong": ("STFangsong", "FangSong", "FangSong_GB2312") + _NOTO_SERIF + _NOTO_SANS + _CJK_LAST_RESORT,
    "kaiti": ("Kaiti SC", "STKaiti", "KaiTi", "楷体", "AR PL UKai CN") + _NOTO_SERIF + _NOTO_SANS + _CJK_LAST_RESORT,
}
# 拉丁/数字：Times New Roman 优先；缺失时自动降级到度量兼容的衬线字体
# 并在摘要记录 latin_fallback，与 setup_environment.py 的合法字体口径一致。
LATIN_FONTS = ("Times New Roman", "Liberation Serif", "Nimbus Roman", "Times", "DejaVu Serif")
CJK_FONTS = CJK_STYLE_PRESETS["auto"]
INK = "#1f1f1f"
FLAGS = {"show_totals": False}


def number(value, count):
    try:
        text = str(value).strip()
        if len(text) > 30:
            raise InvalidOperation
        result = Decimal(text)
        if not result.is_finite() or result < 0 or result > 10**12:
            raise InvalidOperation
        if result == 0:
            return Decimal(0)
        if len(result.as_tuple().digits) > 16 or result.normalize().as_tuple().exponent < -8:
            raise InvalidOperation
        if count and result != result.to_integral_value():
            raise InvalidOperation
        return result.normalize()
    except (InvalidOperation, ValueError):
        raise UserError("E_NUMBER", "频数须为非负整数，箱线图须为有限非负数，请检查空值、单位和数量级。") from None


def label(value, max_length=30):
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise UserError("E_LABEL", "标签须是经脱敏的短文本或整数。")
    value = str(value).strip()
    # CSSCI 三校一读：含中文的标签，句末半角标点自动归一为全角（? ! ; : 均不会出现在数字内，安全）。
    if any("\u4e00" <= ch <= "\u9fff" for ch in value):
        value = (value.replace("?", "？").replace("!", "！")
                      .replace(";", "；").replace(":", "："))
    if not value or len(value) > max_length or any(
        unicodedata.category(char) in {"Cc", "Cf"} for char in value
    ) or "【已遮盖】" in value:
        raise UserError("E_LABEL", f"标签须非空、单行、至多 {max_length} 字，且不能含遮盖占位。")
    return value


def display(value, digits=2):
    with localcontext() as context:
        context.prec = 40
        rounded = value.quantize(Decimal(10) ** -digits, rounding=ROUND_HALF_UP)
        return format(rounded.normalize(), "f")


def exact(value):
    return format(value.normalize(), "f")


def _ensure_regular_songti_ttf():
    """macOS 的 Songti.ttc 在 matplotlib 下永远只读 index 0（Songti SC Black），
    使“表头粗／正文细”的字重阶梯塌成一片黑。这里用 fontTools 把该 .ttc 里的
    Regular / Bold 子字体解包成独立 .ttf 并重新注册，绕开 .ttc index 限制。
    非 macOS 或未命中该粗体 .ttc 时零副作用直接返回；缓存目录复用 MPLCONFIGDIR
    （即每次渲染前清空重建的 .legal_figure_mpl）。见 overnight loop v9 规格1。"""
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font
    try:
        ttc = font_manager.findfont(font_manager.FontProperties(family="Songti SC"),
                                    fallback_to_default=False)
    except Exception:
        return
    if not (ttc and ttc.endswith(".ttc") and os.path.exists(ttc)):
        return
    try:
        if not any(tag in (getattr(FT2Font(ttc), "style_name", "") or "").lower()
                   for tag in ("black", "heavy", "extrabold")):
            return
    except Exception:
        return
    base = os.environ.get("MPLCONFIGDIR") or str(local_path(".legal_figure_mpl"))
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:
        return
    reg = os.path.join(base, "SongtiSC-Regular.ttf")
    bold = os.path.join(base, "SongtiSC-Bold.ttf")

    def _sub_names(f):
        n = f["name"]
        fam = (n.getDebugName(16) or n.getDebugName(1) or "")
        sub = (n.getDebugName(17) or n.getDebugName(2) or "")
        return fam, sub

    if not (os.path.exists(reg) and os.path.exists(bold)):
        try:
            from fontTools.ttLib import TTCollection
        except Exception:
            return
        try:
            tc = TTCollection(ttc)
        except Exception:
            return
        got_r = got_b = False
        for f in tc.fonts:
            fam, sub = _sub_names(f)
            if "Songti SC" not in fam:
                continue
            key = (sub or "").strip().lower()
            if key == "regular" and not got_r:
                try:
                    f.save(reg); got_r = True
                except Exception:
                    pass
            elif key == "bold" and not got_b:
                try:
                    f.save(bold); got_b = True
                except Exception:
                    pass
        if not got_r:
            return
    ttc_real = os.path.realpath(ttc)
    font_manager.fontManager.ttflist = [
        e for e in font_manager.fontManager.ttflist
        if not (os.path.realpath(e.fname) == ttc_real and e.name == "Songti SC")]
    for p in (reg, bold):
        if os.path.exists(p):
            try:
                font_manager.fontManager.addfont(p)
            except Exception:
                pass


def fonts(fig, plt, fallback, cjk_style="auto"):
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font
    from matplotlib.text import Text
    try:
        _ensure_regular_songti_ttf()
    except Exception:
        pass

    # macOS 的 Songti.ttc 在 FT2Font 下默认命中的是 Black 粗体面，会让
    # "表头粗、正文细" 的字重阶梯塌掉。两遍探测：先跳过 style_name 含
    # heavy/black/extrabold/bold 的粗体面，优先取真常规体；仅当极简环境
    # 里候选链全是粗体或无其它中文字体时，才回退到原始顺序首个可用字体。
    _HEAVY_TAGS = ("black", "heavy", "extrabold", "bold")

    def find(names):
        available = []
        for name in names:
            try:
                path = font_manager.findfont(name, fallback_to_default=False)
            except ValueError:
                continue
            available.append((name, path))
        for name, path in available:
            try:
                ft = FT2Font(path)
            except Exception:
                continue
            if any(tag in (getattr(ft, "style_name", "") or "").lower() for tag in _HEAVY_TAGS):
                continue
            return name, ft
        if available:
            name, path = available[0]
            return name, FT2Font(path)
        return None, None

    # fallback 参数保留兼容旧命令（--allow-latin-fallback）；现默认即自动
    # 降级并披露，不再因缺 Times New Roman 在 Linux 上硬失败。
    latin_name, latin = find(LATIN_FONTS)
    style = cjk_style if cjk_style in CJK_STYLE_PRESETS else "auto"
    chinese_name, chinese = find(CJK_STYLE_PRESETS[style])
    style_fell_back = False
    if chinese is None and style != "auto":
        # 指定风格缺失时退回 auto 链并在摘要中记录，而不是硬报错
        chinese_name, chinese = find(CJK_STYLE_PRESETS["auto"])
        style_fell_back = True
    texts = fig.findobj(Text)
    all_chars = {char for item in texts for char in item.get_text() if not char.isspace()}
    if latin is None:
        raise UserError("E_FONT", "未找到衬线西文字体（Times New Roman / Liberation Serif / Nimbus Roman 任一）。")
    missing = {char for char in all_chars if not latin.get_char_index(ord(char))}
    if missing and (chinese is None or any(not chinese.get_char_index(ord(char)) for char in missing)):
        raise UserError("E_FONT", "字体无法覆盖图中文字。安装仿宋、宋体或 Noto Serif/Sans CJK 后重试。")
    families = [name for name in (latin_name, chinese_name) if name]
    for item in texts:
        item.set_fontfamily(families)
        item.set_parse_math(False)
        item.set_usetex(False)
    plt.rcParams["font.family"] = families
    cjk_fallback = bool(chinese_name) and (
        "Sans" in chinese_name or "WenQuanYi" in chinese_name
        or chinese_name.rsplit(" ", 1)[-1] in {"TC", "HK", "JP", "KR"})
    return {"latin": latin_name, "chinese": chinese_name, "latin_fallback": latin_name != "Times New Roman",
            "cjk_style_fell_back": style_fell_back, "cjk_fallback": cjk_fallback,
            "chinese_style_name": (getattr(chinese, "style_name", "") if chinese is not None else "") or ""}


def plotting(svg_text_mode="none"):
    # svg_text_mode: none=SVG 保留真 <text> 元素（Word/Illustrator 可直接改字，默认）；
    #                path=字形转轮廓（目标机缺字体也不跑位，适合终稿归档）
    os.environ["MPLCONFIGDIR"] = str(local_path(".legal_figure_mpl"))
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        raise UserError("E_DEP", "缺少 Matplotlib。请先在当前环境安装兼容版本。") from None
    matplotlib.rcdefaults()
    plt.rcParams.update({
        "axes.spines.right": False, "axes.spines.top": False,
        "font.size": 10, "text.parse_math": False, "axes.unicode_minus": False,
        "axes.formatter.useoffset": False, "hatch.linewidth": 0.35,
        "axes.linewidth": 0.75, "xtick.major.width": 0.65, "ytick.major.width": 0.65,
        "axes.edgecolor": INK, "text.color": INK, "xtick.color": INK,
        "ytick.color": INK, "svg.fonttype": svg_text_mode, "svg.hashsalt": "legal-paper-figure",
    })
    return plt


def apply_font_scale(fig, scale):
    """字号整体放大：只改文字，不改画布，溢出版面时由后续字形/边界检查报 E_LAYOUT。"""
    if not scale or abs(scale - 1.0) < 1e-6:
        return False
    from matplotlib.text import Text

    for node in fig.findobj(Text):
        node.set_fontsize(round(node.get_fontsize() * scale, 2))
    return True


def fit_to_print_width(fig, target_mm):
    """把画布缩放到目标印刷版宽（保持长宽比）。

    这样图内字号就是印在论文里的实际字号，避免出现"图上 10pt、
    按 150mm 版芯排版后只剩 6pt"的情况。
    """
    if not target_mm or target_mm <= 0:
        return None
    width_in, height_in = fig.get_size_inches()
    current_mm = width_in * 25.4
    ratio = target_mm / current_mm
    fig.set_size_inches(width_in * ratio, height_in * ratio, forward=True)
    return ratio


def _text_nodes(fig):
    """图内全部文字对象，按 matplotlib 遍历的固定顺序返回。"""
    from matplotlib.text import Text
    return [n for n in fig.findobj(Text)]


NUMERIC_TEXT = re.compile(r"[-+]?[\d,.]+\s*%?")   # 纯数字/带百分号读数


def _editable_text_nodes(fig):
    """允许单击改字的文字：标签类文字（图题、轴标题、图例、注释）。

    排除两类，否则违背"零数值幻觉"且会被 matplotlib 在 draw 时重新生成覆盖：
    1) 坐标轴刻度标签（locator/formatter 每次 draw 重算，set_text 不持久）；
    2) 纯数字/百分比读数（柱顶值、热力格、饼图占比等，属数据而非措辞）。
    """
    from matplotlib.text import Text
    ticks = set()
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            for lbl in list(axis.get_ticklabels()) + list(axis.get_minorticklabels()):
                ticks.add(id(lbl))
    out = []
    for node in fig.findobj(Text):
        if id(node) in ticks:
            continue
        raw = (node.get_text() or "").strip()
        if not raw or NUMERIC_TEXT.fullmatch(raw):
            continue
        out.append(node)
    return out


def tag_text_ids(fig):
    """给可编辑文字打稳定 id（t0、t1…），由 SVG 后端写成包裹 <g id>。

    id 取自 _editable_text_nodes 的固定顺序；改字只改标签措辞、不增删该序列，
    故同一图型/数据/模板复渲染时序号不变，可被工作台精准定位。刻度与数字不打 id，
    因而工作台不会把它们做成可点击，从源头杜绝数值被手改。返回打了多少个。
    """
    nodes = _editable_text_nodes(fig)
    for i, node in enumerate(nodes):
        node.set_gid(f"t{i}")
    return len(nodes)


def apply_text_overrides(fig, path):
    """改字，支持两种键：

    - "tN"（工作台单击改字）：按可编辑文字序号精准替换被点击的那一处，不动同名项；
      刻度与数字不在可编辑集合内，无法被改（保护数值真实性）。
    - 其它字符串（旧行为，向后兼容）：按整段文本精确匹配，替换所有同名项。

    全部替换记录进摘要，保证可审计、可复现——这是对"前端即兴改字"的替代方案。
    """
    if not path or not Path(path).exists():
        return []
    overrides = json.loads(Path(path).read_text(encoding="utf-8"))
    nodes = _editable_text_nodes(fig)
    applied = []
    for key, new in overrides.items():
        key = str(key)
        if re.fullmatch(r"t\d+", key):  # 精准键：只改这一处
            idx = int(key[1:])
            if 0 <= idx < len(nodes):
                before = "".join(c.strip() for c in nodes[idx].get_text().split("\n"))
                nodes[idx].set_text(str(new))
                applied.append({"id": key, "原文": before, "改为": str(new)})
        else:  # 兼容键：按文字内容全局替换（仅作用在可编辑文字上）
            for node in nodes:
                raw = node.get_text()
                if not raw or not raw.strip():
                    continue
                merged = "".join(chunk.strip() for chunk in raw.split("\n"))
                if merged == key:
                    node.set_text(str(new))
                    applied.append({"原文": key, "改为": str(new)})
    return applied


def enforce_min_font(fig, floor_pt):
    """把图内所有低于下限的文字抬到下限。

    版芯确定后，印刷有效字号等于图内字号，因此小字问题的真正来源往往是
    脚本自身写死的 8pt 注记（分档图例、柱顶读数等），而不是版面物理限制。
    """
    if not floor_pt or floor_pt <= 0:
        return 0
    from matplotlib.text import Text

    bumped = 0
    for node in fig.findobj(Text):
        if not node.get_text().strip():
            continue
        if node.get_fontsize() < floor_pt:
            node.set_fontsize(floor_pt)
            bumped += 1
    return bumped


def print_size_report(fig, target_mm=150.0):
    """按目标印刷版宽换算有效字号，避免“图上 10pt、印出来 6pt”。"""
    from matplotlib.text import Text

    width_in = fig.get_size_inches()[0]
    figure_mm = width_in * 25.4
    ratio = target_mm / figure_mm if figure_mm else 1.0
    sizes = [node.get_fontsize() for node in fig.findobj(Text) if node.get_text().strip()]
    smallest = min(sizes) if sizes else 0.0
    effective = smallest * ratio
    return {
        "figure_width_mm": round(figure_mm, 1),
        "target_width_mm": round(target_mm, 1),
        "min_font_pt": round(smallest, 2),
        "min_font_pt_at_target": round(effective, 2),
        "meets_9pt_at_target": bool(effective >= 9.0 - 1e-6),
    }


def text_audit(fig, destination, stem, svg_text_mode="none"):
    """导出图内全部文字清单，供逐条校对防错字。

    取实际渲染且落在版面内的文字对象：
    - 合并自动换行（"平台是否说明限流\n理由" → 原始标签），保证与数据一致；
    - 保留重复出现的每一项及其位置，便于逐格定位（如热力图）；
    - 过滤未显示的刻度候选，避免清单里出现图面上看不到的数字。
    """
    from matplotlib.text import Text

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    svg_path = destination / (stem + ".svg")
    fragments = []
    if svg_text_mode == "none" and svg_path.exists():
        for match in re.finditer(r"<text[^>]*>(.*?)</text>", svg_path.read_text(encoding="utf-8"), re.S):
            piece = re.sub(r"<[^>]+>", "", match.group(1)).replace("&amp;", "&").strip()
            if piece:
                fragments.append(piece)
    pool = list(fragments)

    def consume(lines):
        """在图面片段中逐行匹配该文字对象，命中即消费，避免重复与漏项。"""
        positions, found = [], True
        for line in lines:
            if line in pool:
                index = pool.index(line)
                pool.pop(index)
                found = True
            else:
                found = False
                break
        return found

    items = []
    for node in fig.findobj(Text):
        raw = node.get_text()
        if not raw or not raw.strip() or not node.get_visible():
            continue
        try:
            extent = node.get_window_extent(renderer)
        except Exception:
            continue
        if extent.width <= 0 or extent.height <= 0:
            continue
        lines = [chunk.strip() for chunk in raw.split("\n") if chunk.strip()]
        if not lines:
            continue
        if pool:
            if not consume(lines):
                continue  # 图面上没有这些片段（未画出的候选刻度、被裁剪文字）
        joined = "".join(lines)
        items.append({"text": joined,
                      "x": round(float(extent.x0) / max(1, fig.bbox.width), 3),
                      "y": round(float(extent.y0) / max(1, fig.bbox.height), 3)})
    tally, ordered = {}, []
    for it in items:
        if it["text"] not in tally:
            tally[it["text"]] = {"text": it["text"], "occurrences": 0, "positions": []}
            ordered.append(tally[it["text"]])
        tally[it["text"]]["occurrences"] += 1
        tally[it["text"]]["positions"].append([it["x"], it["y"]])
    leftovers = pool
    (destination / "text_audit.json").write_text(
        json.dumps({"all_text": [i["text"] for i in items],
                    "labels": ordered,
                    "svg_fragments": fragments,
                    "fragments_not_matched": leftovers,
                    "count": len(items), "distinct": len(ordered),
                    "source": "rendered_svg_matched",
                    "note": "all_text 为按图面片段回溯合并的原始文字（含重复与位置）；"
                            "svg_fragments 为 SVG 逐行片段，供与图面逐字比对"},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return [i["text"] for i in items]


@contextmanager
def output_directory(raw, checked):
    target = local_path(raw)
    checked([target.relative_to(Path.cwd().resolve()).as_posix()])
    target.mkdir(parents=True, exist_ok=False)
    temporary = None
    try:
        temporary = Path(mkdtemp(prefix=".render-", dir=target))
        yield temporary
        for item in temporary.iterdir():
            item.replace(target / item.name)
    except BaseException:
        shutil.rmtree(target)
        raise
    finally:
        if temporary is not None and temporary.is_dir():
            temporary.rmdir()


def self_check_preview(fig, destination, width_mm, dpi=300):
    """按指定版芯宽另存一张实寸预览图，供在 Word 中 1:1 插入后目检。"""
    sizes = fig.get_size_inches()
    target = width_mm / 25.4
    ratio = target / sizes[0]
    fig.set_size_inches(sizes[0] * ratio, sizes[1] * ratio, forward=True)
    path = destination / "self_check.png"
    fig.savefig(path, dpi=dpi, facecolor="white", bbox_inches="tight")
    fig.set_size_inches(sizes[0], sizes[1], forward=True)
    return {"file": path.name, "width_mm": round(width_mm, 1), "dpi": dpi,
            "pixel_width": round(width_mm / 25.4 * dpi)}


def is_draft(*fields):
    """标题或来源仍为占位符即视为草稿态。"""
    for value in fields:
        v = str(value or "").strip()
        if (not v or len(v) <= 2 or "待补" in v or "待填" in v or "〔" in v or "示例" in v
                or "合成样本" in v or v.lower() in {"t", "test", "图"}):
            return True
    return False


def export(fig, destination, stem, png=True, dpi=300, watermark=None):
    """导出 SVG（永不带水印，保持可编辑与审计一致）与 PNG。

    watermark 仅在写入 PNG 前临时叠加，写完即移除，因此不会污染 SVG 文字节点、
    text_audit 清单或 tN 改字 id。用于草稿/合成样本，防止误当成成品贴入论文。
    """
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("error", message=r"Glyph .* missing from font")
            warnings.filterwarnings("error", message=r"constrained_layout not applied.*")
            fig.canvas.draw()
            fig.savefig(destination / (stem + ".svg"), facecolor="white",
                        metadata={"Date": None, "Creator": "legal-paper-figure"})
            stamped = None
            if png and watermark:
                stamped = fig.text(0.5, 0.5, watermark, transform=fig.transFigure,
                                   rotation=30, ha="center", va="center", fontsize=21,
                                   color="#9a9a9a", alpha=0.085, zorder=1000)
                fig.canvas.draw()
            if png:
                fig.savefig(destination / (stem + ".png"), dpi=dpi, facecolor="white",
                            metadata={"Software": "legal-paper-figure"})
            if stamped is not None:
                stamped.remove()
                fig.canvas.draw()
    except UserWarning:
        raise UserError("E_LAYOUT", "图中文字超出字体覆盖或可用版面，请缩短标签或增大版面。") from None


def ordered(list_of_labels, order):
    values = list(dict.fromkeys(list_of_labels))
    if order == "numeric":
        try:
            if any(not re.fullmatch(r"[1-9][0-9]{3}", value) for value in values):
                raise ValueError
            return sorted(values, key=int)
        except ValueError:
            raise UserError("E_ORDER", "趋势图的横轴须为不重复语义的整数年份。") from None
    return values


def summarize(rows, args):
    chart = args.chart_type
    group_col = args.group_col
    required = [args.x_col]
    if args.y_col:
        required.append(args.y_col)
    if chart in {"stacked_bar", "sankey_flow", "heatmap", "table"} and not group_col:
        raise UserError("E_FIELDS", "此图需要 --group-col，桑基图的该列为终点类别。"
                        "若只有单一类别与数值（如问卷构成），请改用 pie 或 grouped_bar 单系列。")
    if group_col:
        required.append(group_col)
    if chart == "box_plot" and (group_col or args.count_rows):
        raise UserError("E_FIELDS", "箱线图用 --x-col 指定分组，--y-col 指定每行的观测值。")
    if len(set(required)) != len(required):
        raise UserError("E_FIELDS", "横轴、数值和分组须使用不同字段。")
    if not isinstance(rows, list) or not rows:
        raise UserError("E_FORMAT", "统计图输入须为非空表格或 JSON 对象数组。")
    values = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict) or any(key not in row for key in required):
            raise UserError("E_FIELDS", "部分行缺少所选字段，请按口径提供完整数据。")
        if chart == "pie" and group_col:
            # 饼图只有一维构成：按轴标签合并求和，避免同名类别相互覆盖
            key = (label(row[args.x_col], 18), "样本")
        else:
            key = (label(row[args.x_col], 18), label(row[group_col], 18) if group_col else "样本")
        value = Decimal(1) if args.count_rows else number(row[args.y_col], count=chart != "box_plot")
        values[key].append(value)
    x_labels = ordered((name for name, _ in values), "numeric" if chart == "trend_line" else "input")
    groups = ordered((group for _, group in values), "input")
    table_cap = 12 if chart == "table" else (15 if chart == "trend_line" else 8)
    if len(x_labels) > table_cap or len(groups) > (8 if chart == "table" else 5):
        raise UserError("E_LAYOUT", "标签或系列过多，请拆图或按有依据的口径合并。")
    if args.horizontal and chart not in {"grouped_bar", "stacked_bar"}:
        raise UserError("E_OPTION", "--horizontal 仅用于分组柱与堆叠柱。")
    if args.sort != "none" and not args.horizontal:
        raise UserError("E_OPTION", "--sort 仅配合 --horizontal 生效；纵向柱请改用 --small-multiples 或先排序数据。")
    if chart == "table" and (args.percent or args.count_rows):
        raise UserError("E_OPTION", "对照表用频数呈现，不支持 --percent 与 --count-rows。")
    if args.percent and chart != "stacked_bar":
        raise UserError("E_OPTION", "--percent 仅用于计算每个堆叠柱内部占比。")
    if chart == "trend_line" and len(x_labels) < 2:
        raise UserError("E_SAMPLE", "趋势图至少需要两个时间点。")
    if chart == "pie" and len(x_labels) > 6:
        raise UserError("E_LAYOUT", "饼图类别不宜超过 6 个，请合并为“其他”或改用横向条形图。")
    if chart == "trend_line" and any((name, group) not in values for name in x_labels for group in groups):
        raise UserError("E_SAMPLE", "趋势图须显式提供各系列每个时间点的数值，缺失值请勿用零代替。")
    if chart in {"stacked_bar", "grouped_bar", "heatmap", "table"} and any(
        (name, group) not in values for name in x_labels for group in groups
    ):
        raise UserError("E_SAMPLE", "组合不完整。经确认的零值须显式填 0，未知组合请重新选择比较范围。")
    if chart == "box_plot":
        if any(len(sample) < 5 for sample in values.values()):
            raise UserError("E_SAMPLE", "箱线图每组至少需要 5 条观测，样本不足可改用个体点表。")
        cells = []
        box_data = []
        for name in x_labels:
            sample = sorted(values[(name, "样本")])
            q1, mid, q3 = (quantile(sample, numerator) for numerator in (1, 2, 3))
            reach = (q3 - q1) * Decimal("1.5")
            low = next(value for value in sample if value >= q1 - reach)
            high = next(value for value in reversed(sample) if value <= q3 + reach)
            fliers = [value for value in sample if value < low or value > high]
            stats = {
                "label": name, "n": len(sample), "mean": display(sum(sample) / len(sample)),
                "median": exact(mid), "q1": exact(q1), "q3": exact(q3),
                "min": exact(sample[0]), "max": exact(sample[-1]),
                "whisker_low": exact(low), "whisker_high": exact(high),
                "fliers": [exact(value) for value in fliers],
            }
            cells.append(stats)
            box_data.append({
                "label": name, "med": float(mid), "q1": float(q1), "q3": float(q3),
                "whislo": float(low), "whishi": float(high), "fliers": list(map(float, fliers)),
            })
        return {"n": len(rows), "input_rows": len(rows), "cells": cells}, x_labels, groups, box_data

    totals = {key: sum(sample) for key, sample in values.items()}
    n = sum(totals.values())
    if n == 0:
        raise UserError("E_SAMPLE", "总频数为零，无法生成有效统计图。")
    if chart == "sankey_flow" and sum(count > 0 for count in totals.values()) < 2:
        raise UserError("E_SAMPLE", "桑基图至少需要两条非零流。单条流请直接文字说明。")
    subtotals = {name: sum(totals.get((name, group), 0) for group in groups) for name in x_labels}
    if args.percent and any(total == 0 for total in subtotals.values()):
        raise UserError("E_SAMPLE", "占比图中存在分母为零的类别，请使用频数图。")
    cells = [
        {"x": name, "group": group, "count": int(count),
         "overall_pct": display(count * 100 / n),
         "within_x_pct": display(count * 100 / subtotals[name]) if subtotals[name] else None}
        for (name, group), count in totals.items()
    ]
    plotted = {
        key: float(count * 100 / subtotals[key[0]]) if args.percent else float(count)
        for key, count in totals.items()
    }
    result = {
        "n": int(n), "input_rows": len(rows), "cells": cells,
        "cell_mean": display(n / len(cells)), "cell_median": exact(median(totals.values())),
        "cell_min": int(min(totals.values())), "cell_max": int(max(totals.values())),
        "x_totals": {name: int(value) for name, value in subtotals.items()},
    }
    return result, x_labels, groups, plotted


def quantile(sample, numerator):
    index, remainder = divmod((len(sample) - 1) * numerator, 4)
    if not remainder:
        return sample[index]
    return sample[index] + (sample[index + 1] - sample[index]) * Decimal(remainder) / 4


def draw_flow(ax, starts, ends, data, colors, n, source_label, target_label, unit):
    from matplotlib.path import Path as Shape
    from matplotlib.patches import PathPatch, Rectangle

    def allocate(labels, totals):
        cursor = 0.04
        slots = {}
        for name in labels:
            if not totals[name]:
                continue
            size = totals[name] / n * 0.75
            slots[name] = [cursor, size]
            cursor += size + 0.16 / max(1, len(labels) - 1)
        return slots

    src = allocate(starts, {name: sum(data.get((name, end), 0) for end in ends) for name in starts})
    dst = allocate(ends, {name: sum(data.get((start, name), 0) for start in starts) for name in ends})
    src_cursor = {name: start for name, (start, _) in src.items()}
    dst_cursor = {name: start for name, (start, _) in dst.items()}
    for i, start in enumerate(starts):
        for end in ends:
            count = data.get((start, end), 0)
            if not count:
                continue
            size = count / n * 0.75
            left, right = src_cursor[start], dst_cursor[end]
            coords = [(0.23, left), (0.42, left), (0.58, right), (0.77, right),
                      (0.77, right + size), (0.58, right + size), (0.42, left + size),
                      (0.23, left + size), (0.23, left)]
            codes = [Shape.MOVETO, Shape.CURVE4, Shape.CURVE4, Shape.CURVE4,
                     Shape.LINETO, Shape.CURVE4, Shape.CURVE4, Shape.CURVE4, Shape.CLOSEPOLY]
            ax.add_patch(PathPatch(Shape(coords, codes), facecolor=colors[i % 5], alpha=0.78,
                                   edgecolor=INK, linewidth=0.45, hatch=HATCHES[i % 5]))
            src_cursor[start] += size
            dst_cursor[end] += size

    for slots, node_x, text_x, align in ((src, 0.21, 0.197, "right"), (dst, 0.77, 0.802, "left")):
        previous = 0
        for name, (bottom, size) in slots.items():
            ax.add_patch(Rectangle((node_x, bottom), 0.02, size, facecolor=INK))
            total = sum(v for (s, e), v in data.items() if s == name or e == name)
            center = max(previous + 0.078, bottom + size / 2)
            tag = "\n".join(name[index:index + 9] for index in range(0, len(name), 9))
            if FLAGS.get("show_totals") and total:
                tag += f"\n合计 {int(round(total))}"
            anchor = node_x if align == "right" else node_x + 0.02
            ax.annotate(tag, xy=(anchor, bottom + size / 2), xytext=(text_x, center),
                        ha=align, va="center", fontsize=9,
                        arrowprops={"arrowstyle": "-", "color": "#777777",
                                    "shrinkA": 2, "shrinkB": 1, "linewidth": 0.5})
            previous = center
    ax.text(0.20, 0.995, source_label, fontsize=10, ha="right", va="bottom")
    ax.text(0.80, 0.995, target_label, fontsize=10, ha="left", va="bottom")
    ax.text(0.5, 0.995, f"单位：{unit}", fontsize=9, ha="center", va="bottom")
    ax.set(xlim=(0, 1), ylim=(0, 1.08))
    ax.axis("off")


def draw_heatmap(ax, args, summary, x_labels, groups, unit):
    from matplotlib.patches import Rectangle

    values = {(cell["x"], cell["group"]): cell["count"] for cell in summary["cells"]}
    darkest = summary["cell_max"]
    gray_steps = ("#f6f6f6", "#dadada", "#b7b7b7", "#8b8b8b", "#575757", "#242424")
    if len(GRAYS) >= 3 and tuple(GRAYS) != GRAYS_DEFAULT:
        def luminance(h):
            rgb = h.lstrip("#")
            if len(rgb) == 3:
                rgb = "".join(ch * 2 for ch in rgb)
            r, g, b = (int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4))
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        gray_steps = tuple(sorted(GRAYS, key=luminance))[:6]
    for row, group in enumerate(groups):
        for column, category in enumerate(x_labels):
            count = values[category, group]
            level = (count * (len(gray_steps) - 1)) // darkest
            ax.add_patch(Rectangle((column - 0.5, row - 0.5), 1, 1,
                                   facecolor=gray_steps[level], edgecolor="white", linewidth=1.25))
            ax.text(column, row, str(count), ha="center", va="center",
                    color="white" if level >= 4 else INK, fontsize=10)
    ax.set(
        xlim=(-0.5, len(x_labels) - 0.5), ylim=(len(groups) - 0.5, -0.5),
        xlabel=label(args.x_col), ylabel=label(args.group_col),
    )
    ax.set_xticks(range(len(x_labels)), x_labels)
    ax.set_yticks(range(len(groups)), groups)
    ax.tick_params(length=0)
    ax.spines[["left", "bottom"]].set_visible(False)
    ax.set_title(f"单位：{unit}（颜色越深表示频数越高）", loc="left", fontsize=9, pad=12)
    if args.legend_steps:
        from matplotlib.patches import Patch

        step = darkest / (len(gray_steps) - 1) if len(gray_steps) > 1 else darkest
        handles = [Patch(facecolor=color, edgecolor="white",
                         label=f"{round(i * step)}–{round((i + 1) * step)}")
                   for i, color in enumerate(gray_steps)]
        ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(1.01, 1.0),
                  frameon=False, fontsize=8, title=f"{unit}", title_fontsize=8)


def draw_table(ax, args, summary, x_labels, groups, unit):
    """对照表 / 双层分类表：期刊实证部分高频用它承载精确数值。

    行是轴类别，列是分组，格内为原始数值；表头与斑马纹用灰阶，
    数字右对齐便于纵向比较（样例库中 9 例均属此式）。
    """
    from matplotlib.patches import Rectangle

    values = {(cell["x"], cell["group"]): cell["count"] for cell in summary["cells"]}
    row_total = {name: sum(values.get((name, group), 0) for group in groups) for name in x_labels}
    col_total = {group: sum(values.get((name, group), 0) for name in x_labels) for group in groups}
    ncols = len(groups) + 2  # 行名 + 各列 + 合计
    nrows = len(x_labels) + 2  # 表头 + 各行 + 合计行
    # —— 内容感知列宽：行名(stub)列按最长机构名(CJK)给足宽度，数字列按位宽收紧 ——
    def _cu(s):  # 字符度量：CJK≈2、ASCII≈1，近似印刷占宽比例
        return sum(2 if ord(c) > 0x2E80 else 1 for c in str(s))
    hdr0 = label(args.x_col, 14)
    stub_w = max(_cu(hdr0), _cu("合计"), *[_cu(n) for n in x_labels])
    num_w = [max([_cu(g)] + [_cu(f"{values.get((name, g), 0):,}") for name in x_labels]
                 + [_cu(f"{col_total[g]:,}")]) for g in groups]
    tot_w = max(_cu("合计"), _cu(f"{summary['n']:,}"), *[_cu(f"{row_total[n]:,}") for n in x_labels])
    weights = [max(stub_w * 1.18, 6.0)] + [max(2.6, w) for w in num_w] + [max(2.6, tot_w)]
    tw = sum(weights)
    edges = [0.0]
    for w in weights:
        edges.append(edges[-1] + w / tw * ncols)
    pad = 0.09  # 单元格内缩（与旧版 0.08/0.92 观感一致）
    ax.set(xlim=(0, ncols), ylim=(nrows, 0))
    ax.axis("off")
    # —— 标准中文学术期刊三线表：去单元格灰底与竖线，仅主横线 ——
    ax.plot([0, ncols], [0, 0], color="#1F1F1F", linewidth=1.25, clip_on=False, zorder=2)          # 顶线
    ax.plot([0, ncols], [1, 1], color="#1F1F1F", linewidth=0.65, clip_on=False, zorder=2)         # 栏目底线
    ax.plot([0, ncols], [nrows - 1, nrows - 1], color="#8C8C8C", linewidth=0.45, clip_on=False, zorder=2)  # 合计行上细线
    ax.plot([0, ncols], [nrows, nrows], color="#1F1F1F", linewidth=1.25, clip_on=False, zorder=2)  # 底线
    headers = [hdr0] + [str(g) for g in groups] + ["合计"]
    from matplotlib import patheffects as _PEm
    def _fakebold(t):
        # 宋体等 CJK 无独立粗体字面时，fontweight=bold 不生效→用同色描边加厚，与粗体数字对齐字重
        t.set_path_effects([_PEm.withStroke(linewidth=0.5, foreground=t.get_color() or "#1f1f1f")])
        return t
    for col, text in enumerate(headers):
        if col == 0:
            _fakebold(ax.text(edges[0] + pad, 0.5, text, ha="left", va="center", fontsize=9, fontweight="bold"))
        else:
            _fakebold(ax.text(edges[col + 1] - pad, 0.5, text, ha="right", va="center", fontsize=9, fontweight="bold"))
    for row, name in enumerate(x_labels, start=1):
        ax.text(edges[0] + pad, row + 0.5, str(name), ha="left", va="center", fontsize=9)
        for col, group in enumerate(groups, start=1):
            cell = values.get((name, group), 0)
            ax.text(edges[col + 1] - pad, row + 0.5, f"{cell:,}", ha="right", va="center", fontsize=9)
        ax.text(edges[ncols] - pad, row + 0.5, f"{row_total[name]:,}", ha="right", va="center",
                fontsize=9, fontweight="bold")
    last = len(x_labels) + 1
    _fakebold(ax.text(edges[0] + pad, last + 0.5, "合计", ha="left", va="center", fontsize=9, fontweight="bold"))
    for col, group in enumerate(groups, start=1):
        ax.text(edges[col + 1] - pad, last + 0.5, f"{col_total[group]:,}", ha="right", va="center",
                fontsize=9, fontweight="bold")
    ax.text(edges[ncols] - pad, last + 0.5, f"{summary['n']:,}", ha="right", va="center",
            fontsize=9, fontweight="bold")
    ax.set_title(f"单位：{unit}", loc="right", fontsize=9, fontweight="normal", color="#4A4A4A", pad=6)


def draw_small_multiples(plt, args, summary, x_labels, groups, data, title, unit):
    """并列小多图：长时间序列或多系列交叉时拆成同构面板（样例库 8 例）。"""
    columns = 3 if len(groups) > 4 else max(1, min(len(groups), 3))
    rows_n = math.ceil(len(groups) / columns) if hasattr(math, "ceil") else int(
        (len(groups) + columns - 1) // columns)
    fig, axes = plt.subplots(rows_n, columns, figsize=(3.1 * columns, 2.5 * rows_n),
                             squeeze=False, layout="constrained")
    xx = list(map(int, x_labels)) if args.chart_type == "trend_line" else list(range(len(x_labels)))
    ymax = max((value for value in data.values()), default=1)
    for index, group in enumerate(groups):
        ax = axes[index // columns][index % columns]
        series = [float(data.get((name, group), 0)) for name in x_labels]
        if args.chart_type == "trend_line":
            _lc = (LINE_GRAYS if args.theme == "grayscale_print" else GRAYS)[index % len(GRAYS)]
            ax.plot(xx, series, marker=MARKERS[index % len(MARKERS)], markersize=5.0,
                    linewidth=1.5, markeredgewidth=1.15, color=_lc,
                    markerfacecolor=_lc if index % 2 == 0 else "white", markeredgecolor=_lc)
        else:
            ax.bar(xx, series, 0.68, color=GRAYS[index % len(GRAYS)],
                   hatch=HATCHES[index % len(HATCHES)], edgecolor=INK, linewidth=0.5)
        ax.set_title(group, fontsize=9)
        # 共用纵轴范围（同一 ymax/headroom → 各面板snap 结果一致，跨面板仍可比）；
        # 复用主图 _snap_ylim_top 把纵轴上限对齐整数刻度，消除面板顶部悬空短棍（v15 规范统一）
        _snap_ylim_top(ax, ymax, headroom=1.12)
        ax.tick_params(labelsize=8)
        if len(xx) > 4:
            ax.set_xticks(xx[:: max(1, len(xx) // 4)])
    for index in range(len(groups), rows_n * columns):
        axes[index // columns][index % columns].axis("off")
    if args.show_values:
        for index, group in enumerate(groups):
            ax = axes[index // columns][index % columns]
            for container in ax.containers:
                for rect in container:
                    ax.annotate(display(Decimal(str(rect.get_height()))),
                                xy=(rect.get_x() + rect.get_width() / 2, rect.get_height()),
                                xytext=(0, 1.5), textcoords="offset points",
                                ha="center", va="bottom", fontsize=7)
    # 小多图同样标注统计单位，与其它实证模板（r20/r21 已统一 sankey/heatmap/table/纵向图/pie）
    # 一致采用 `单位：{unit}` 冒号式；各面板纵轴数字此前无任何单位口径，读者无从分辨件/占比。
    # 字号 9、常规字重、#4A4A4A 灰，置顶部居中（面板顶部仅 group 标题，留出上边距），避开各面板标题。
    if unit:
        fig.text(0.5, 0.985, f"单位：{unit}", ha="center", va="top",
                 fontsize=9, color="#4A4A4A", fontweight="normal")
    return fig



def draw_horizontal(plt, args, fig, ax, summary, x_labels, groups, data, colors, unit):
    """横向条形：机构名、案由等长标签放在左侧，条末标数值（样例库 17 例）。"""
    totals = {name: sum(data.get((name, group), 0) for group in groups) for name in x_labels}
    if args.sort == "desc":
        x_labels = sorted(x_labels, key=lambda name: totals[name], reverse=True)
    elif args.sort == "asc":
        x_labels = sorted(x_labels, key=lambda name: totals[name])
    positions = list(range(len(x_labels)))
    if chart_kind(args) == "stacked":
        floor = [0.0] * len(x_labels)
        for i, group in enumerate(groups):
            series = [data[(name, group)] for name in x_labels]
            ax.barh(positions, series, 0.62, left=floor, color=colors[i % len(colors)],
                    hatch=HATCHES[i % len(HATCHES)], edgecolor=INK, linewidth=0.55, label=group)
            floor = [base + value for base, value in zip(floor, series)]
    else:
        height = 0.8 / len(groups)
        for i, group in enumerate(groups):
            series = [data[(name, group)] for name in x_labels]
            centers = [pos + (i - (len(groups) - 1) / 2) * height for pos in positions]
            ax.barh(centers, series, height, color=colors[i % len(colors)],
                    hatch=HATCHES[i % len(HATCHES)], edgecolor=INK, linewidth=0.55, label=group)
    ax.set_yticks(positions, x_labels)
    ax.set_xlabel("占比（%）" if args.percent else unit)
    ax.set_ylabel(label(args.x_col))
    ax.grid(axis="x", color="#E5E5E5", linewidth=0.5, linestyle="-")
    if args.percent:
        ax.set_xlim(right=100)
    else:
        _hmax = (max(totals.values(), default=0) if chart_kind(args) == "stacked"
                 else max(data.values(), default=0))
        # r23 规范统一：横向 --show-values 时放宽 x 上限余量，为最长条外侧末值右标让位，
        # 与纵向 show_values 分支（headroom 1.08→1.14，line1132）同源，消除末值标签贴右脊被裁。
        _snap_xlim_right(ax, _hmax, headroom=1.18 if args.show_values else 1.10)
    if args.show_values:
        span = ax.get_xlim()[1] - ax.get_xlim()[0]
        _stacked = chart_kind(args) == "stacked"
        for container in ax.containers:
            for rect in container:
                value = rect.get_width()
                color, bbox = _seg_label_kwargs(rect)
                if _stacked:
                    if value <= span * 0.08:
                        continue
                    ax.annotate(display(Decimal(str(value))) + ("%" if args.percent else ""),
                                xy=(rect.get_x() + value / 2, rect.get_y() + rect.get_height() / 2),
                                xytext=(0, 0), textcoords="offset points",
                                ha="center", va="center", fontsize=8.5, color=color, bbox=bbox)
                else:
                    if value <= span * 0.05:
                        continue
                    ax.annotate(display(Decimal(str(value))) + ("%" if args.percent else ""),
                                xy=(rect.get_x() + value, rect.get_y() + rect.get_height() / 2),
                                xytext=(2, 0), textcoords="offset points",
                                ha="left", va="center", fontsize=8, color=INK)
        if chart_kind(args) == "stacked" and not args.percent:
            # r24 规范统一：横向堆叠条补标每条合计总数（柱尾右标），与纵向 stacked_bar 的
            # v11 规格1（line 1114：合计顶部加粗标）同源，使横/纵堆叠条均显式给出每行总量。
            # _snap_xlim_right 已在 --show-values 时把右余量放宽到 1.18，末值右标落脊内、不被裁。
            for ypos, name in zip(positions, x_labels):
                total_val = totals.get(name, 0)
                if total_val > 0:
                    ax.annotate(display(Decimal(str(total_val))), xy=(total_val, ypos),
                                xytext=(3, 0), textcoords="offset points", ha="left",
                                va="center", fontsize=10, fontweight="bold", color="#262626")
    if args.group_col:
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.015), frameon=False,
                  ncol=min(3, len(groups)), handlelength=2.4, fontsize=9, borderaxespad=0)
    return fig


def chart_kind(args):
    return "stacked" if args.chart_type == "stacked_bar" else "grouped"


def _seg_lum(rgb):
    try:
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    except Exception:
        return 1.0


def _seg_label_kwargs(rect):
    """数值标签配色：暗柱白字、浅/中灰 INK 字（亮度阈值 0.52）。彻底去掉突兀白方块——
    改为与柱段 facecolor 完全同色的“隐形衬垫”，抹空数字背后 1mm 内的斜线/点阵，视觉上零底框感，
    且不新增重复 <text> 节点（不破 text_audit）。"""
    fc = rect.get_facecolor()
    text_color = "white" if _seg_lum(fc) < 0.52 else INK
    has_hatch = bool(rect.get_hatch())
    bbox = ({"boxstyle": "square,pad=0.22", "facecolor": fc, "edgecolor": "none", "alpha": 1.0}
            if has_hatch else None)
    return (text_color, bbox)


def _snap_ylim_top(ax, data_max, headroom=1.12):
    """v11 规格1：纵轴上限精准对齐最顶刻度，消除数据最大值上方的裸露悬空短棍。"""
    if data_max <= 0:
        return
    raw_top = data_max * headroom
    ax.set_ylim(bottom=0, top=raw_top)
    ticks = [t for t in ax.get_yticks() if t >= 0]
    if len(ticks) >= 2:
        step = ticks[1] - ticks[0]
        if step > 0:
            snapped = math.ceil(raw_top / step) * step
            ax.set_ylim(bottom=0, top=snapped)


def _snap_xlim_right(ax, data_max, headroom=1.10):
    """v14 自我迭代：横向条形值轴（x）上限留白并对齐最右整数刻度，
    与纵向 _snap_ylim_top 同源规范——消除最长条紧贴右脊、末值标签悬出被裁。
    仅绝对值口径调用；百分比口径仍固定 right=100。"""
    if data_max <= 0:
        return
    raw_right = data_max * headroom
    ax.set_xlim(left=0, right=raw_right)
    ticks = [t for t in ax.get_xticks() if t >= 0]
    if len(ticks) >= 2:
        step = ticks[1] - ticks[0]
        if step > 0:
            snapped = math.ceil(raw_right / step) * step
            ax.set_xlim(left=0, right=snapped)


def draw_chart(plt, args, summary, x_labels, groups, data, title, unit):
    chart = args.chart_type
    _vertical_unit_title = False
    # 直接按目标印刷版宽初始化画布（消除“先画大图再硬缩 + 暴力抬字号”）
    w_in = (getattr(args, "print_width_mm", 150.0) or 150.0) / 25.4
    if args.horizontal and chart in {"grouped_bar", "stacked_bar"}:
        h_in = max(2.6, 0.38 * len(x_labels) + 1.1)
    elif chart == "heatmap":
        h_in = max(2.5, 0.48 * len(groups) + 1.1)
    else:
        h_in = w_in * (0.60 if args.width == "wide" else 0.70)
    size = (w_in, h_in)
    if chart == "sankey_flow":
        size = (max(8, w_in), max(4.5, h_in))
    fig, ax = plt.subplots(figsize=size, layout="constrained")
    colors = GRAYS if args.theme == "grayscale_print" else COLORS
    if chart == "sankey_flow":
        draw_flow(ax, x_labels, groups, data, colors, summary["n"],
                  label(args.x_col, 18), label(args.group_col, 18), unit)
    elif chart == "heatmap":
        draw_heatmap(ax, args, summary, x_labels, groups, unit)
    elif chart == "pie":
        parts, share = [], []
        cells = {cell["x"]: cell for cell in summary["cells"]}
        for name in x_labels:
            cell = cells.get(name)
            parts.append(float(cell["count"]) if cell else 0.0)
            if cell:
                share.append(f"{name} {cell['count']}{unit} {cell['overall_pct']}%")
            else:
                share.append(name)
        wedges, _ = ax.pie(parts, startangle=90, counterclock=False,
                           colors=[colors[i % len(colors)] for i in range(len(parts))],
                           wedgeprops={"edgecolor": INK, "linewidth": 0.7})
        for wedge, hatch in zip(wedges, HATCHES):
            wedge.set_hatch(hatch)
        ax.legend(wedges, share, loc="center left", bbox_to_anchor=(1.02, 0.5),
                  frameon=False, fontsize=9)
        # 饼图补 in-figure 单位标签，与其它实证模板（r20 已统一 sankey/heatmap/table/纵向图）一致，
        # 采用同样的 `单位：{unit}` 冒号式；字号 9、常规字重、#4A4A4A 灰，置顶部避开右侧图例。
        ax.set_title(f"单位：{unit}", loc="center", fontsize=9,
                     fontweight="normal", color="#4A4A4A", pad=10)
    else:
        xx = list(map(int, x_labels)) if chart == "trend_line" else list(range(len(x_labels)))
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#E5E5E5", linewidth=0.5, linestyle="-")
        _vertical_unit_title = False
        if (not args.horizontal) and chart in {"trend_line", "stacked_bar", "grouped_bar", "box_plot"}:
            _u = "%" if args.percent else unit
            if len(str(_u)) <= 6:
                # 短纵轴单位改水平顶置左对齐，消除单字 90° 躺倒
                ax.set_ylabel("")
                ax.set_title("单位：%" if args.percent else f"单位：{_u}",
                             loc="left", fontsize=9, fontweight="normal",
                             color="#4A4A4A", pad=8)
                _vertical_unit_title = True
            else:
                ax.set_ylabel("占比（%）" if args.percent else unit)
        else:
            ax.set_ylabel("占比（%）" if args.percent else unit)
        if chart == "box_plot":
            artists = ax.bxp(data, positions=xx, patch_artist=True, widths=0.5,
                             medianprops={"color": INK, "linewidth": 1.4},
                             flierprops={"markersize": 3, "markerfacecolor": "white"})
            for box in artists["boxes"]:
                box.set(facecolor="#EAEAEA", edgecolor=INK, linewidth=0.8)
            if args.show_median:
                for position, item in zip(xx, data):
                    ax.annotate(exact(Decimal(str(item["med"]))), xy=(position, item["med"]),
                                xytext=(0, 3), textcoords="offset points", ha="center",
                                va="bottom", fontsize=8, color=INK)
        else:
            if args.horizontal and chart in {"grouped_bar", "stacked_bar"}:
                return draw_horizontal(plt, args, fig, ax, summary, x_labels, groups, data, colors, unit)
            floor = [0.0] * len(xx)
            _trend_series = []  # v12 规格1.3：记录各系列数值供 --show-values 标注
            for i, group in enumerate(groups):
                series = [data[(name, group)] for name in x_labels]
                if chart == "trend_line":
                    # v12 规格1.1：灰度模式改用折线深灰阶；1.2：实心/空心标记双编码
                    _lc = (LINE_GRAYS if args.theme == "grayscale_print" else colors)[i % len(colors)]
                    _mfc = _lc if (i % 2 == 0) else "white"
                    ax.plot(xx, series, color=_lc, marker=MARKERS[i % len(MARKERS)],
                            linestyle=STYLES[i % len(STYLES)], linewidth=1.5, label=group,
                            markersize=5.0, markeredgewidth=1.15,
                            markerfacecolor=_mfc, markeredgecolor=_lc)
                    _trend_series.append(series)
                elif chart == "stacked_bar":
                    ax.bar(xx, series, 0.64, bottom=floor, color=colors[i % len(colors)],
                           hatch=HATCHES[i % len(HATCHES)],
                           edgecolor=INK, linewidth=0.55, label=group)
                    floor = [base + value for base, value in zip(floor, series)]
                else:
                    width = 0.8 / len(groups)
                    centers = [index + (i - (len(groups) - 1) / 2) * width for index in xx]
                    ax.bar(centers, series, width, color=colors[i % len(colors)],
                           hatch=HATCHES[i % len(HATCHES)],
                           edgecolor=INK, linewidth=0.55, label=group)
            ax.set_ylim(bottom=0, top=100 if args.percent else None)
            if args.show_values and chart in {"stacked_bar", "grouped_bar"}:
                _span = ax.get_ylim()[1] - ax.get_ylim()[0]
                for container in ax.containers:
                    for rect in container:
                        value = rect.get_height()
                        color, bbox = _seg_label_kwargs(rect)
                        if chart == "stacked_bar":
                            if value <= _span * 0.08:
                                continue  # 段太矮，标在正中会挤出，跳过
                            ax.annotate(display(Decimal(str(value))) + ("%" if args.percent else ""),
                                        xy=(rect.get_x() + rect.get_width() / 2, rect.get_y() + value / 2),
                                        xytext=(0, 0), textcoords="offset points",
                                        ha="center", va="center", fontsize=8.5, color=color, bbox=bbox)
                        else:  # grouped_bar：柱顶标注
                            if value <= _span * 0.05:
                                continue
                            ax.annotate(display(Decimal(str(value))) + ("%" if args.percent else ""),
                                        xy=(rect.get_x() + rect.get_width() / 2, rect.get_y() + value),
                                        xytext=(0, 2), textcoords="offset points",
                                        ha="center", va="bottom", fontsize=8, color=INK)
            if args.show_values and chart == "stacked_bar" and not args.percent:
                # v11 规格1：非百分比堆叠柱顶补标合计总数（加粗 #262626，与柱内常规分量数区分层级）
                for xpos, total_val in zip(xx, floor):
                    if total_val > 0:
                        ax.annotate(display(Decimal(str(total_val))), xy=(xpos, total_val),
                                    xytext=(0, 3), textcoords="offset points", ha="center",
                                    va="bottom", fontsize=10, fontweight="bold", color="#262626")
            if args.group_col:
                if _vertical_unit_title:
                    ax.legend(loc="lower right", bbox_to_anchor=(1.0, 1.015), frameon=False,
                              ncol=min(3, len(groups)), handlelength=2.2, fontsize=9,
                              borderaxespad=0)
                else:
                    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.015), frameon=False,
                              ncol=min(3, len(groups)), handlelength=2.4, fontsize=9,
                              borderaxespad=0)
        if not args.percent and chart in {"stacked_bar", "grouped_bar", "trend_line", "box_plot"}:
            # v11 规格1：纵轴上限对齐最顶刻度（消除悬空短棍），替代旧的 get_ylim()*1.06
            if chart == "stacked_bar":
                _dmax = max(floor, default=0)
                _hr = 1.14 if args.show_values else 1.08
            elif chart == "grouped_bar":
                _dmax = max((v for v in data.values()), default=0)
                _hr = 1.14 if args.show_values else 1.08
            elif chart == "box_plot":
                # r19 规范统一：箱线图同样复用 _snap_ylim_top，消除最高须/离群点上方的自动悬空余量，
                # 与趋势/堆叠/分组柱及 small_multiples 同源。取每箱 max(whishi, 高离群点) 的最大值。
                _dmax = max(
                    (max([item["whishi"]] + list(item.get("fliers") or [])) for item in data),
                    default=0,
                )
                _hr = 1.08
            else:  # trend_line
                _dmax = max((v for v in data.values()), default=0)
                _hr = 1.18 if args.show_values else 1.10
            _snap_ylim_top(ax, _dmax, headroom=_hr)
        if args.show_values and chart == "trend_line":
            # v12 规格1.3：点上标注数值；同横坐标两值差<纵跨7%时较低点下移防叠字
            _y0, _y1 = ax.get_ylim()
            _span = _y1 - _y0
            _suffix = "%" if args.percent else ""
            _byx = {}
            for _si, _ser in enumerate(_trend_series):
                for _xi, _xv in enumerate(xx):
                    _byx.setdefault(_xv, []).append(_ser[_xi])
            for _xv, _ys in _byx.items():
                # v13 规格1：按 x 对各系列取值降序，最高始终上标；最低/中间系列在与上方邻居
                # 过近时下移，利用基线下方留白防贴脸（阈值 0.12/0.10 替代旧的单一 0.07）
                _vs = sorted(_ys, reverse=True)
                _n = len(_vs)
                for _i, _yv in enumerate(_vs):
                    if _i == 0 or _n == 1:
                        _off, _va = (0, 6), "bottom"
                    elif _i == _n - 1:
                        if (_vs[_i - 1] - _yv) < _span * 0.12 and _yv > _span * 0.12:
                            _off, _va = (0, -8), "top"
                        else:
                            _off, _va = (0, 6), "bottom"
                    else:
                        # v14 规格1：中间系列下移前增加下方空间校验——仅当与上方邻居过近、
                        # 且与下方邻居的间隙足够大（>上方差×1.15）且下方留白充足（≥0.09×纵跨）
                        # 时才把标签压到下方，否则一律留在点上方，避免压住下方点标记（如 2026 年 20 压 15）。
                        _above_gap = _vs[_i - 1] - _yv
                        _below_gap = _yv - _vs[_i + 1]
                        if (_above_gap < _span * 0.10
                                and _below_gap > _above_gap * 1.15
                                and _below_gap >= _span * 0.09):
                            _off, _va = (0, -8), "top"
                        else:
                            _off, _va = (0, 6), "bottom"
                    ax.annotate(display(Decimal(str(_yv))) + _suffix, xy=(_xv, _yv),
                                xytext=_off, textcoords="offset points", ha="center", va=_va,
                                fontsize=8.5, color=INK,
                                bbox={"boxstyle": "square,pad=0.06", "facecolor": "white",
                                      "edgecolor": "none", "alpha": 0.75})
        # 消除 30° 斜排：非年份轴且标签偏长时，按每行 5 字折行，保持 rotation=0, ha=center
        _is_year = args.x_col in {"年份", "年度"} or (
            x_labels and all(re.fullmatch(r"\d{2,4}", str(x)) for x in x_labels))
        def _wrap5(x):
            s = str(x)
            if _is_year or len(s) <= 5:
                return s
            return "\n".join(s[i:i + 5] for i in range(0, len(s), 5))
        ax.set_xticks(xx, [_wrap5(x) for x in x_labels], rotation=0, ha="center")
        ax.set_xlabel(label(args.x_col))
    if args.in_figure_title:
        fig.suptitle(title, fontsize=11.5 if _vertical_unit_title else 12)
    return fig


def caption(args, title, unit, summary):
    source = label(args.source, 120) if args.source else "【待补数据出处】"
    period = label(args.period, 60) if args.period else "【待补样本区间】"
    scope = label(args.scope, 160) if args.scope else "【待补清洗与纳入规则】"
    chart = args.chart_type
    n = summary["n"]
    if chart == "box_plot":
        cells = summary["cells"]
        cell = cells[0]
        body = (
            f"图中纳入{n}条有效观测，按{args.x_col}分别展示样本内分布。"
            f"其中，{cell['label']}组有{cell['n']}条观测，中位数为{cell['median']}，"
            f"第一和第三四分位数分别为{cell['q1']}和{cell['q3']}，计量单位为{unit}。"
            "图中箱体对应中间一半观测的分布区间，箱内横线表示中位数，须外观测单独标出。"
        )
    elif chart == "trend_line":
        pairs = sorted(summary["x_totals"].items(), key=lambda item: int(item[0]))
        first, last = pairs[0], pairs[-1]
        body = (
            f"图中各时间点的合计频数为{n}。按图示分组加总，"
            f"{first[0]}年的频数为{first[1]}，{last[0]}年为{last[1]}。"
            "折线依次连接各观测年份，仅用于描述设定口径下的样本分布。"
            "比较不同年份时应结合资料覆盖区间和纳入规则，尤其应区分完整观察年度与截尾年度。"
        )
    else:
        def compare_value(item):
            if args.percent:
                return Fraction(item["count"], summary["x_totals"][item["x"]])
            return item["count"]

        focus_group = getattr(args, "focus", None)
        focus_x = getattr(args, "focus_x", None)
        single_dim = not args.group_col or chart == "pie"
        if single_dim and focus_group is not None:
            focus_x, focus_group = focus_group, None  # 单维图里关注点即类别本身
        candidates = [item for item in summary["cells"]
                      if (focus_group is None or item["group"] == focus_group)
                      and (focus_x is None or item["x"] == focus_x)]
        if not candidates:
            known = "、".join(sorted({(item["group"] if focus_group is not None else item["x"])
                                     for item in summary["cells"]}))
            raise UserError("E_OPTION",
                            f"指定的关注类别在数据中不存在，可选值：{known}。")
        cell = (max(candidates, key=compare_value) if focus_group is None and focus_x is None
                else candidates[0])
        auto_max = focus_group is None and focus_x is None
        ties = sum(compare_value(item) == compare_value(cell) for item in candidates)
        if chart == "sankey_flow":
            focus = f"从“{cell['x']}”流向“{cell['group']}”"
        elif not args.group_col or cell["group"] == "样本":
            focus = (f"{cell['x']}年" if args.x_col in {"年份", "年度"} else f"“{cell['x']}”")
        else:
            axis_label = f"{cell['x']}年" if args.x_col in {"年份", "年度"} else f"“{cell['x']}”"
            focus = f"{axis_label}的“{cell['group']}”"
        measurement = "组内占比" if args.percent else "频数"
        pct = (f"在横轴所属类别内部占{cell['within_x_pct']}%"
               if args.percent else f"占全图有效频数的{cell['overall_pct']}%")
        if not auto_max:
            body = (
                f"按图注所列纳入规则，图中合计频数为{n}。就指定关注的{focus}而言，"
                f"频数为{cell['count']}，{pct}。该数值按图示同一分母口径计算，"
                "比较其他组合时应沿用该口径与样本范围。"
                "各组所覆盖的观察条件应结合来源注和样本说明一并核对。"
            )
        else:
            leader = measurement + ("并列最高的组合之一为" if ties > 1 else "最高的组合为")
            body = (
                f"按图注所列纳入规则，图中合计频数为{n}。{leader}{focus}，"
                f"频数为{cell['count']}，{pct}。比较各组合时应沿用同一计数单位和分母口径，"
                "以图示样本构成为解释范围。各组所覆盖的观察条件应结合来源注和样本说明一并核对。"
            )
    prefix = f"图{args.figure_number}" if args.figure_number else "图〔待编号〕"
    ready = bool(args.source and args.period and args.scope)
    summary.update({"source": source, "period": period, "scope": scope,
                    "text_status": "待人工复核" if ready else "待补来源口径",
                    "description": body, "unit": unit, "chart_type": chart,
                    "percent_denominator": "x_total" if args.percent else None,
                    "rounding": "显示值四舍五入至多两位小数"})
    return f"{prefix}　{title.rstrip('。')}\n\n资料来源　{source.rstrip('。')}。样本区间为{period}，有效 N = {n}。{scope.rstrip('。')}。\n\n{body}\n"


def main():
    global GRAYS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("--auto", action="store_true",
                        help="全自动：按列类型与数据形态推断图型与列位，标题/来源用占位符，用户事后替换")
    parser.add_argument("--chart-type", choices=TEMPLATES)
    parser.add_argument("--title", help="图题；--auto 时可用占位符，事后替换")
    parser.add_argument("--x-col", help="横轴列；--auto 时自动推断")
    measure = parser.add_mutually_exclusive_group(required=False)
    measure.add_argument("--y-col")
    measure.add_argument("--count-rows", action="store_true", help="每行计为一个已去重的观察单位")
    parser.add_argument("--group-col")
    parser.add_argument("--unit", help="纵轴标签，注明统计单位；缺省为“件”")
    parser.add_argument("--percent", action="store_true")
    parser.add_argument("--theme", choices=("grayscale_print", "academic_color"), default="grayscale_print")
    parser.add_argument("--grayscale-print", dest="theme", action="store_const", const="grayscale_print")
    parser.add_argument("--width", choices=("wide", "single"), default="wide")
    parser.add_argument("--figure-number", type=int)
    parser.add_argument("--show-values", dest="show_values", action="store_true",
                        help="柱顶标注件数或占比（堆叠/分组柱），窄区块自动省略")
    parser.add_argument("--show-median", dest="show_median", action="store_true",
                        help="箱线图标注各组中位数数值")
    parser.add_argument("--legend-steps", dest="legend_steps", action="store_true",
                        help="热力图增加分档图例，说明每档灰度对应的频数区间")
    parser.add_argument("--show-totals", dest="show_totals", action="store_true",
                        help="桑基图在节点旁标注合计件数")
    parser.add_argument("--horizontal", action="store_true",
                        help="横向条形（分组/堆叠柱）：长机构名与案由放左侧，数值标在条末")
    parser.add_argument("--sort", choices=("none", "asc", "desc"), default="none",
                        help="横向条形的排列顺序，按行合计升序或降序")
    parser.add_argument("--small-multiples", dest="small_multiples", action="store_true",
                        help="按分组拆成同构小多图面板（趋势/分组柱），共用纵轴范围以便跨图比较")
    parser.add_argument("--in-figure-title", action="store_true")
    parser.add_argument("--source")
    parser.add_argument("--focus", help="图注关注类别（系列名），不填则描述最高组合")
    parser.add_argument("--focus-x", dest="focus_x", help="图注关注的横轴取值，如 2024")
    parser.add_argument("--period")
    parser.add_argument("--scope")
    parser.add_argument("--out-dir", default="out/自动配图", help="输出目录，默认 out/自动配图")
    parser.add_argument("--allow-latin-fallback", action="store_true")
    parser.add_argument("--cjk-style", choices=tuple(CJK_STYLE_PRESETS), default="auto",
                        help="中文风格：songti 宋体 / fangsong 仿宋 / kaiti 楷体 / auto；数字西文固定 Times New Roman")
    parser.add_argument("--palette", help="逗号分隔十六进制色板，覆盖默认灰度/学术配色")
    parser.add_argument("--font-scale", type=float, default=1.0, help="整幅等比缩放系数（画布与字号同步）")
    parser.add_argument("--print-width-mm", dest="print_width_mm", type=float, default=150.0,
                        help="目标印刷版宽，用于换算有效字号，默认 150mm")
    parser.add_argument("--dpi", type=int, default=300, choices=(200, 300, 600),
                        help="位图导出分辨率，默认 300；投稿需高清可选 600")
    parser.add_argument("--self-check-mm", dest="self_check_mm", type=float, default=0,
                        help="额外输出一张按该版宽实寸排版的 self_check.png，供 Word 1:1 目检")
    parser.add_argument("--min-font-pt", dest="min_font_pt", type=float, default=9.0,
                        help="印刷有效字号下限，低于该值的图内文字自动抬升，默认 9pt；填 0 关闭")
    parser.add_argument("--text-overrides", dest="text_overrides", default=None,
                        help="文字替换映射 JSON（键=图内现有文字，值=替换文字）；应用情况记录进摘要")
    parser.add_argument("--palette-preset", dest="palette_preset",
                        choices=tuple(PALETTE_PRESETS), default=None,
                        help="命名色阶：cprint 纯正黑白灰（C 刊印刷）/ coolink 低饱和冷墨蓝")
    parser.add_argument("--style-file", help="样式 JSON（palette/font_scale/cjk_style/svg_text_mode）")
    parser.add_argument("--svg-text-mode", choices=("none", "path"), default="none",
                        help="none=SVG 文字可编辑（默认）；path=字形转轮廓归档")
    args = parser.parse_args()
    try:
        if args.style_file:
            style = json.loads(Path(args.style_file).read_text(encoding="utf-8"))
            args.palette = style.get("palette", args.palette)
            args.font_scale = style.get("font_scale", args.font_scale)
            args.cjk_style = style.get("cjk_style", args.cjk_style)
            args.svg_text_mode = style.get("svg_text_mode", args.svg_text_mode)
            args.print_width_mm = style.get("print_width_mm", args.print_width_mm)
        if not 0.5 <= args.font_scale <= 3:
            raise UserError("E_OPTION", "font-scale 取 0.5 至 3。")
        if args.print_width_mm <= 0:
            raise UserError("E_OPTION", "print-width-mm 须为正数（版芯宽度，如 150）。")
        if args.palette_preset:
            GRAYS = PALETTE_PRESETS[args.palette_preset]
        if args.palette:
            raw = args.palette
            if isinstance(raw, (list, tuple)):
                custom = tuple(str(c).strip() for c in raw if str(c).strip())
            else:
                raw = str(raw).strip()
                if raw.startswith("["):
                    try:
                        custom = tuple(str(c).strip() for c in json.loads(raw) if str(c).strip())
                    except ValueError:
                        raise UserError("E_OPTION", "palette 数组格式有误，应为字符串数组。")
                else:
                    custom = tuple(c.strip() for c in raw.split(",") if c.strip())
            if len(custom) < 2:
                raise UserError("E_OPTION", "palette 至少需要 2 个颜色，请用逗号分隔十六进制色值。")
            bad = [c for c in custom if not re.fullmatch(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})", c)]
            if bad:
                raise UserError("E_OPTION", f"颜色须为 #RGB 或 #RRGGBB，问题值：{bad[0]}")
            GRAYS = custom
    except UserError as exc:
        print(f"{exc.code}  {exc}", file=sys.stderr)
        return 2

    def action(checked):
        FLAGS["show_totals"] = bool(args.show_totals)
        _, headers, rows = read_data(args.input)

        if not args.auto:
            missing = [name for name, value in
                       (("--chart-type", args.chart_type), ("--title", args.title),
                        ("--x-col", args.x_col), ("--unit", args.unit))
                       if not value]
            if not args.y_col and not args.count_rows:
                missing.append("--y-col 或 --count-rows")
            if missing:
                raise UserError("E_FIELDS",
                                "非自动模式需要：" + "、".join(missing) + "。"
                                "想省去这些参数请加 --auto。")

        if args.auto and not args.chart_type:
            # 自动配图：按样例值分类列，并探测年份是否重复出现（多系列长表）
            def is_num(value):
                try:
                    float(str(value).replace(",", ""))
                    return True
                except ValueError:
                    return False
            numeric_cols, category_cols = [], []
            for name in headers:
                column = [row.get(name, "") for row in rows]
                hits = sum(is_num(v) for v in column)
                (numeric_cols if column and hits >= max(1, len(column) * 0.8)
                 else category_cols).append(name)
            year_col = next((c for c in numeric_cols + category_cols
                             if c in {"年份", "年度", "日期"}), None)
            distinct = len({row.get(category_cols[0], "") for row in rows}) if category_cols else 0
            if year_col:
                values = [row.get(year_col, "") for row in rows]
                repeated = len(values) != len(set(values))
                if repeated:
                    args.chart_type = "stacked_bar" if len(category_cols) == 1 else "grouped_bar"
                else:
                    args.chart_type = "trend_line"
            elif len(category_cols) >= 2:
                args.chart_type = "stacked_bar"
            elif category_cols and distinct <= 5:
                args.chart_type = "pie"          # 问卷、构成类单维数据
            elif category_cols:
                args.chart_type = "grouped_bar"  # 单系列条形图
            else:
                args.chart_type = "table"
            args.x_col = args.x_col or year_col or (category_cols[0] if category_cols
                                                    else (numeric_cols[0] if numeric_cols else headers[0]))
            args.y_col = args.y_col or next((c for c in numeric_cols if c != args.x_col),
                                            headers[-1] if len(headers) > 1 else headers[0])
            if not args.group_col and category_cols:
                args.group_col = next((c for c in category_cols if c != args.x_col), "")
            if not args.title:
                args.title = "自动配图（请替换图题）"
            if not args.source:
                args.source = "【待补数据出处】"
            if not args.unit:
                args.unit = "件"
        checked([dict.fromkeys(headers or ()), rows, args.title, args.unit,
                 args.source, args.period, args.scope, args.x_col, args.y_col, args.group_col])
        if not args.unit:
            args.unit = "件"
        title, unit = label(args.title, 64), label(args.unit, 30)
        if args.figure_number is not None and args.figure_number < 1:
            raise UserError("E_OPTION", "图号须为正整数。")
        summary, labels, groups, values = summarize(rows, args)
        copy = caption(args, title, unit, summary)
        plt = plotting(args.svg_text_mode)
        if args.chart_type == "table":
            _w = (args.print_width_mm or 150.0) / 25.4
            size = (_w, max(1.15, 0.255 * (len(labels) + 2) + 0.32))
            fig, ax = plt.subplots(figsize=size, layout="constrained")
            draw_table(ax, args, summary, labels, groups, unit)
        elif args.small_multiples and args.chart_type in {"trend_line", "grouped_bar"}:
            fig = draw_small_multiples(plt, args, summary, labels, groups, values, title, unit)
        else:
            fig = draw_chart(plt, args, summary, labels, groups, values, title, unit)
        apply_font_scale(fig, args.font_scale)
        fit_to_print_width(fig, args.print_width_mm)
        summary["font_floor_bumped"] = enforce_min_font(fig, args.min_font_pt)
        summary["text_overrides_applied"] = apply_text_overrides(fig, args.text_overrides)
        tag_text_ids(fig)  # 打稳定 id，供工作台"单击只改这一处"精准定位
        try:
            summary["title"] = title
            summary["figure_number"] = args.figure_number
            summary["data_file"] = Path(args.input).name
            summary["columns"] = {"x_col": args.x_col, "y_col": args.y_col or "（每行计数）",
                                  "group_col": args.group_col or ""}
            summary["fonts"] = fonts(fig, plt, args.allow_latin_fallback, args.cjk_style)
            summary["print_size"] = print_size_report(fig, args.print_width_mm)
            summary["theme"] = args.theme
            summary["cjk_style"] = args.cjk_style
            summary["palette"] = list(GRAYS)
            summary["font_scale"] = args.font_scale
            summary["svg_text_mode"] = args.svg_text_mode
            summary["input_measure"] = "row_count" if args.count_rows else "value_column"
            with output_directory(args.out_dir, checked) as destination:
                export(fig, destination, "chart", dpi=args.dpi,
                       watermark="草稿 · 未定稿" if is_draft(title, summary.get("source")) else None)
                text_audit(fig, destination, "chart", args.svg_text_mode)
                if args.self_check_mm:
                    summary["self_check"] = self_check_preview(
                        fig, destination, args.self_check_mm, max(args.dpi, 300))
                (destination / "caption.md").write_text(copy, encoding="utf-8")
                (destination / "stats_summary.json").write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
                files = sorted(item.name for item in destination.iterdir())
        finally:
            plt.close(fig)
        relative = local_path(args.out_dir).relative_to(Path.cwd().resolve())
        return [(relative / item).as_posix() for item in files]

    return run_logged("empirical", args.chart_type, action)


if __name__ == "__main__":
    raise SystemExit(main())
