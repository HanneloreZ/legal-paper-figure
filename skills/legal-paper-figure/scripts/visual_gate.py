"""视觉门禁 · 像素回读（落实 Gemini 方法论批评：别只看几何 overlap==0）。

针对"几何过、像素空"的假绿 bug（如结果列被 setdefault 挡成空白），用 PIL 回读成品 PNG，
对渲染器声明的 ink_cells（应有墨内容的单元格矩形）逐格算墨覆盖率：低于阈值即判 BLANK_CELL。
坐标换算：framework 导出 PNG 宽 = figure_width_mm/25.4*dpi，故 px = mm * (png_px_w / canvas_mm_w)。
"""
from __future__ import annotations
from typing import List, Dict, Any


def audit_png(png_path: str, meta: Dict[str, Any], dpi: int = 300,
              ink_thr: float = 0.012, canvas_mm_w: float = 150.0) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    cells = meta.get("ink_cells")
    if not cells:
        return issues
    try:
        from PIL import Image
    except Exception:
        return [{"rule": "VIS_GATE_SKIPPED", "message": "PIL 不可用，跳过像素回读"}]
    im = Image.open(png_path).convert("L")
    W, H = im.size
    scale = W / max(canvas_mm_w, 1e-6)
    px = im.load()
    blanks: List[str] = []
    for c in cells:
        x, y, w, h = c["rect_mm"]
        x0, y0 = int(x * scale), int(y * scale)
        x1, y1 = int((x + w) * scale), int((y + h) * scale)
        x0, y0 = max(0, x0 + 2), max(0, y0 + 2)
        x1, y1 = min(W, x1 - 2), min(H, y1 - 2)
        if x1 <= x0 or y1 <= y0:
            blanks.append(f"{c.get('id')} 出界")
            continue
        dark = 0
        tot = 0
        for yy in range(y0, y1, 2):            # 2px 步长加速
            for xx in range(x0, x1, 2):
                tot += 1
                if px[xx, yy] < 175:           # 近白视为无墨
                    dark += 1
        frac = dark / max(tot, 1)
        if frac < ink_thr:
            blanks.append(f"{c.get('id')}({c.get('label','')}) 墨覆盖率 {frac*100:.1f}%<{ink_thr*100:.1f}%")
    if blanks:
        issues.append({"rule": "VIS_BLANK_CELL", "severity": "error",
                       "message": "应有内容的单元格在像素层近乎空白（几何门禁漏判）: " + "；".join(blanks[:6]),
                       "count": len(blanks)})
    return issues
