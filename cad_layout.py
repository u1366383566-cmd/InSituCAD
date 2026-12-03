# -*- coding: utf-8 -*-
"""CAD 图纸安全区排版引擎（障碍探测 / 结构合块 / 同侪组字号统一 / 三级自适应排版）。

对应「可交付级」升级方案 Component 2，把“不突兀、像原图一样齐整”固化为算法约束：
1. extract_page_obstacles —— 全量障碍探测：闭合矩形（含无填充描边框）、共线拼接的
   水平/垂直结构线、图形包围盒、8~36pt 符号圆圈、静态数字/代号保护框；
   过滤落入可译文本框内部的 SHX 自有笔画防止自锁；矢量稀少时用去旋转二值图
   形态学直线检测兜底。
2. group_cad_units —— 智能结构化合块与符号隔离：断行续写按方向/字高/行距/对齐
   合并；列表编号、BOM 数量条目、冒号标签、短句尾收行设语义断点不误合并；
   圆圈内编号绝不横向合并。
3. solve_safe_zones —— 分区安全框与对齐/朝向求解：全页钳制在 cropbox 内缩 2.5pt；
   闭合单元格锁死内边距、同列多段垂直预算下延至下一兄弟块；开放标注向四向探测
   至最近墙并限幅延伸；反推 left/center/right 对齐与 90°/270° 局部旋转。
4. fit_text_plan —— 三级自适应排版：原字号安全框内排布 → 微收字距/按词折行 →
   等比缩字至可读下限 max(natural*0.50, 3.5pt)；圆圈内单字居中对齐圆心。
5. harmonize_peer_groups —— 同侪视觉组字号/行距统一：同格同列兄弟项与对称重复
   标注聚成 Peer Group，组内取稳健字号下界回写全部成员，消除大小跳跃突兀感。

本模块不依赖 cad_pdf_translator（单向依赖），仅用 fitz/numpy/cv2。
"""

import re
import fitz

try:
    import numpy as np
    import cv2
except Exception:  # pragma: no cover - 栅格兜底不可用时矢量通道仍可用
    np = None
    cv2 = None

LINE_GAP = 1.2          # 多行行距（×字号）
MIN_FONT_FLOOR = 3.5    # 可读下限（pt）
CELL_PAD_X = 2.5        # 闭合单元格水平内边距（pt）
CELL_PAD_Y = 1.5        # 闭合单元格垂直内边距（pt）
PAGE_PAD = 2.5          # 页面安全边距（pt）

# ---------- 语义断点守卫用正则 ----------
_LIST_MARKER_RE = re.compile(
    r"^\s*(\d{1,2}[.、)）]|[(（]\d{1,2}[)）]|[•·▪●○◦‣]|[①-⑳⑴-⑼]"
    r"|[A-Za-z][.、)）]\s|[一二三四五六七八九十]+[、.])")
_QTY_TAIL_RE = re.compile(r"[*×xX]\s*\d+\s*$|[（(]\s*\d+\s*[)）]\s*$")
_LABEL_TAIL_RE = re.compile(r"[:：]\s*$")
_SENT_TAIL_RE = re.compile(r"[。．.!?！？…]{1,3}\s*$")

# 判定为静态不译（尺寸数字/代号/型号）的短串：字母前缀+数字（M5/825/R1.5 等）
_STATIC_CODE_RE = re.compile(r"^[A-Za-z]{0,3}[\d.\-/:*×]*\d[\d.\-/:*×]*$")


def looks_static(text):
    """纯数字/尺寸/代号判定（61 / 14 / 825 / M5 / R1.5 / 1:2 等），不参与翻译，
    但必须作为不可侵犯障碍物参与排版。"""
    t = str(text).strip()
    if not t:
        return False
    if _STATIC_CODE_RE.fullmatch(t):
        return True
    return False


# ==================== 1. 障碍探测 ====================
def _merge_colinear(segs, is_h, gap_tol=3.0):
    """共线段拼接：同 y（或 x）±0.6pt 内、间隙 <= gap_tol 的段合并为长段"""
    if not segs:
        return []
    if is_h:
        segs = sorted(segs, key=lambda s: (round(s[1], 1), s[0]))
    else:
        segs = sorted(segs, key=lambda s: (round(s[0], 1), s[1]))
    out = []
    for s in segs:
        if out:
            last = out[-1]
            if is_h:
                if abs(s[1] - last[1]) <= 0.6 and s[0] - last[2] <= gap_tol:
                    out[-1] = (last[0], last[1], max(last[2], s[2]))
                    continue
            else:
                if abs(s[0] - last[0]) <= 0.6 and s[1] - last[2] <= gap_tol:
                    out[-1] = (last[0], last[1], max(last[2], s[2]))
                    continue
        out.append(list(s) if isinstance(s, tuple) else list(s))
    return [tuple(v) for v in out]


def _inside_any(rect, boxes, pad=1.0):
    """rect（图元框）是否整体落入任一文本框内（SHX 自有笔画判定）"""
    return any((b + (-pad, -pad, pad, pad)).contains(rect) for b in boxes)


def extract_page_obstacles(page, text_boxes=(), static_boxes=(), zoom=2.0, img=None):
    """提取整页障碍物。text_boxes/static_boxes: fitz.Rect 列表（可译框用于过滤
    SHX 自有笔画；静态框注入障碍集合防译文压尺寸数字）。
    返回 dict: closed_rects / h_lines / v_lines / graphic_obstacles /
    symbol_circles / static_boxes / page_rect。
    h_lines: (x0, y, x1)；v_lines: (x, y0, y1)；symbol_circles: (cx, cy, r)。"""
    page_rect = fitz.Rect(page.rect)
    out = {
        "closed_rects": [], "h_lines": [], "v_lines": [],
        "graphic_obstacles": [], "symbol_circles": [],
        "static_boxes": [fitz.Rect(b) for b in static_boxes],
        "page_rect": page_rect,
    }
    drawings = []
    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []

    tboxes = [fitz.Rect(b) for b in text_boxes]
    seg_h, seg_v = [], []
    for d in drawings:
        try:
            items = d.get("items", [])
            if not items:
                continue
            drect = fitz.Rect(d["rect"])
            curve_items = [it for it in items if it[0] == "c"]
            line_items = [it for it in items if it[0] == "l"]
            re_items = [it for it in items if it[0] == "re"]
            # 过滤纯白无描边遮罩矩形（AutoCAD wipeout），避免假冒表格单元格
            d_type = d.get("type")
            d_fill = d.get("fill")
            if d_type == "f" and d_fill:
                if (len(d_fill) >= 3 and all(c >= 0.96 for c in d_fill[:3])) or (
                        len(d_fill) == 1 and d_fill[0] >= 0.96):
                    continue
            # --- 矩形：描边框（含无填充黑线框）与填充底纹都算闭合格 ---
            for it in re_items:
                r = it[1]
                if not (r.is_valid and not r.is_empty):
                    continue
                if _inside_any(r, tboxes):
                    continue  # 文字框内部自有的 SHX 矩形笔画
                out["closed_rects"].append(fitz.Rect(r))
                seg_h.extend(((r.x0, r.y0, r.x1), (r.x0, r.y1, r.x1)))
                seg_v.extend(((r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)))
            # --- 线段：水平/垂直结构线 ---
            for it in line_items:
                p1, p2 = it[1], it[2]
                if abs(p1.y - p2.y) <= 0.6 and abs(p1.x - p2.x) >= 2.0:
                    seg = (min(p1.x, p2.x), p1.y, max(p1.x, p2.x))
                    if not _inside_any(fitz.Rect(seg[0], seg[1] - 1, seg[2], seg[1] + 1), tboxes):
                        seg_h.append(seg)
                elif abs(p1.x - p2.x) <= 0.6 and abs(p1.y - p2.y) >= 2.0:
                    seg = (p1.x, min(p1.y, p2.y), max(p1.y, p2.y))
                    if not _inside_any(fitz.Rect(seg[0] - 1, seg[1], seg[0] + 1, seg[2]), tboxes):
                        seg_v.append(seg)
            # --- 曲线/圆：符号圆圈与图形包围盒 ---
            if curve_items:
                bb = drect
                w, h = bb.width, bb.height
                square = min(w, h) > 0 and 0.75 <= w / h <= 1.33
                if _inside_any(bb, tboxes):
                    continue
                if square and 8.0 <= min(w, h) <= 36.0:
                    cx, cy = (bb.x0 + bb.x1) / 2.0, (bb.y0 + bb.y1) / 2.0
                    out["symbol_circles"].append((cx, cy, min(w, h) / 2.0))
                elif not _inside_any(bb, tboxes):
                    out["graphic_obstacles"].append(fitz.Rect(bb))
            elif len(line_items) > 6:
                # 多段折线（图形轮廓）：剔除直线引出线（整体近直线）
                w, h = drect.width, drect.height
                if min(w, h) > 3.0 and not _inside_any(drect, tboxes):
                    diag = (w * w + h * h) ** 0.5
                    if diag > 0 and abs(w - h) / diag > 0.05:
                        out["graphic_obstacles"].append(fitz.Rect(drect))
        except Exception:
            continue

    out["h_lines"] = _merge_colinear(seg_h, True)
    out["v_lines"] = _merge_colinear(seg_v, False)

    # 矢量通道几乎无产出时启用栅格兜底（纯扫描件）
    if (len(out["closed_rects"]) + len(out["h_lines"]) + len(out["v_lines"])
            + len(out["graphic_obstacles"])) < 3 and img is not None:
        _raster_obstacles(img, zoom, out, tboxes)
    return out


def _raster_obstacles(img, zoom, out, tboxes):
    """去旋转二值图形态学直线 + 非文字像素障碍兜底（cv2 可用时）"""
    if cv2 is None or np is None:
        return
    try:
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        binary = (gray < 190).astype(np.uint8)
        h_px, w_px = binary.shape
        min_len = max(30, int(24 * zoom))  # 24pt 以上才算结构线
        hk = cv2.getStructuringElement(cv2.MORPH_RECT, (min_len, 1))
        vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, min_len))
        hl = cv2.morphologyEx(binary, cv2.MORPH_OPEN, hk)
        vl = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vk)
        for mask, is_h in ((hl, True), (vl, False)):
            n, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
            for i in range(1, n):
                x, y, w, h = stats[i][:4]
                if is_h and w >= min_len:
                    seg = (x / zoom, (y + h / 2.0) / zoom, (x + w) / zoom)
                    if not _inside_any(fitz.Rect(seg[0], seg[1] - 1, seg[2], seg[1] + 1), tboxes):
                        out["h_lines"].append(seg)
                elif (not is_h) and h >= min_len:
                    seg = ((x + w / 2.0) / zoom, y / zoom, (y + h) / zoom)
                    if not _inside_any(fitz.Rect(seg[0] - 1, seg[1], seg[0] + 1, seg[2]), tboxes):
                        out["v_lines"].append(seg)
        out["h_lines"] = _merge_colinear(out["h_lines"], True)
        out["v_lines"] = _merge_colinear(out["v_lines"], False)
        # 剩余墨迹（去掉已识别的线）作为图形障碍
        rest = cv2.subtract(cv2.subtract(binary, hl), vl)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(rest)
        for i in range(1, n):
            x, y, w, h = stats[i][:4]
            if w * h < 9 or w > w_px * 0.98 and h > h_px * 0.98:
                continue
            r = fitz.Rect(x / zoom, y / zoom, (x + w) / zoom, (y + h) / zoom)
            if not _inside_any(r, tboxes):
                out["graphic_obstacles"].append(r)
        if len(out["graphic_obstacles"]) > 400:
            out["graphic_obstacles"] = out["graphic_obstacles"][:400]
    except Exception:
        pass


def reading_obstacles(raw, matrix):
    """Map raw PDF walls and boxes to the upright reading frame (quarter turns only)."""
    out = {key: [r * matrix for r in raw[key]]
           for key in ('closed_rects', 'graphic_obstacles', 'static_boxes')}
    out.update(page_rect=raw['page_rect'] * matrix, h_lines=[], v_lines=[], symbol_circles=[])
    for x, y, r in raw['symbol_circles']:
        center = fitz.Point(x, y) * matrix
        out['symbol_circles'].append((center.x, center.y, r))
    edges = [(a, y, b, y) for a, y, b in raw['h_lines']]
    edges.extend((x, a, x, b) for x, a, b in raw['v_lines'])
    for x0, y0, x1, y1 in edges:
        a, b = fitz.Point(x0, y0) * matrix, fitz.Point(x1, y1) * matrix
        if abs(a.y - b.y) < 0.01:
            out['h_lines'].append((min(a.x,b.x), a.y, max(a.x,b.x)))
        else:
            out['v_lines'].append((a.x, min(a.y,b.y), max(a.y,b.y)))
    return out


def reading_unit(unit, matrix):
    r = unit.get('layout_rect', unit['rect']) * matrix
    u: dict = dict(unit, rect=r, raw_rect=fitz.Rect(unit['rect']), line_h=r.height)  # px stays in the OCR image frame
    if u.get('dir') is not None:
        d = fitz.Point(u['dir']) * matrix - fitz.Point(0, 0) * matrix
        u['dir'] = tuple(d)
    return u


# ==================== 2. 结构合块与符号隔离 ====================
def _dir_parallel(d1, d2):
    if not d1 or not d2:
        return True
    dot = d1[0] * d2[0] + d1[1] * d2[1]
    return abs(dot) >= 0.98


def _ocr_vertical(u):
    """OCR 单元是否竖排（宽高比判定）：多字且高宽比 > 2.2 视为竖排标注"""
    if u.get("source") != "ocr":
        return False
    r = u["rect"]
    if r.height <= 0:
        return False
    n = len(u.get("text", ""))
    return n >= 2 and r.height / max(r.width, 0.5) > 2.2


def _center_in_circle(u, circles, grow=2.0):
    cx = (u["rect"].x0 + u["rect"].x1) / 2.0
    cy = (u["rect"].y0 + u["rect"].y1) / 2.0
    for (ccx, ccy, r) in circles:
        if (cx - ccx) ** 2 + (cy - ccy) ** 2 <= (r + grow) ** 2:
            return (ccx, ccy, r)
    return None


def _h_line_between(a, b, h_lines):
    """A、B 两块之间的水平带内是否存在横跨 >=50% 重叠宽度的分隔线"""
    band_top = min(a["rect"].y1, b["rect"].y0)
    band_bot = max(a["rect"].y1, b["rect"].y0)
    if band_bot - band_top < 0.2:
        return False
    ov_l = max(a["rect"].x0, b["rect"].x0)
    ov_r = min(a["rect"].x1, b["rect"].x1)
    if ov_r <= ov_l:
        ov_l, ov_r = a["rect"].x0, b["rect"].x1
    for (x0, y, x1) in h_lines:
        if band_top - 0.8 <= y <= band_bot + 0.8:
            cover = min(x1, ov_r) - max(x0, ov_l)
            if cover >= 0.5 * (ov_r - ov_l):
                return True
    return False


def _v_line_between(a, b, v_lines):
    """A、B 两块之间的垂直带内是否存在横跨公共或联合垂直带 >=50% 的结构竖线"""
    if not v_lines:
        return False
    ra, rb = a["rect"], b["rect"]
    cx_a = (ra.x0 + ra.x1) / 2.0
    cx_b = (rb.x0 + rb.x1) / 2.0
    x_lo, x_hi = min(cx_a, cx_b), max(cx_a, cx_b)
    if x_hi - x_lo < 0.2:
        return False
    ov_t = max(ra.y0, rb.y0)
    ov_b = min(ra.y1, rb.y1)
    un_t = min(ra.y0, rb.y0)
    un_b = max(ra.y1, rb.y1)
    min_len = max(4.0, 0.5 * min(max(ra.height, 1.0), max(rb.height, 1.0)))
    for (x, y0, y1) in v_lines:
        if y1 - y0 < min_len:
            continue
        if x_lo - 0.5 <= x <= x_hi + 0.5:
            if ov_b > ov_t and (min(y1, ov_b) - max(y0, ov_t)) >= 0.5 * (ov_b - ov_t):
                return True
            if un_b > un_t and (min(y1, un_b) - max(y0, un_t)) >= 0.5 * (un_b - un_t):
                return True
    return False


def _smallest_cell(rect, closed_rects, page_area=0.0):
    """返回包含 rect 中心的最小封闭单元格（剔除 >=0.35 页面积的整页外框）"""
    if not closed_rects:
        return None
    cx = (rect.x0 + rect.x1) / 2.0
    cy = (rect.y0 + rect.y1) / 2.0
    pt = fitz.Point(cx, cy)
    best = None
    best_area = None
    for cr in closed_rects:
        area = cr.get_area()
        if page_area > 0 and area >= 0.35 * page_area:
            continue
        if cr.contains(pt):
            if best is None or area < best_area:
                best = cr
                best_area = area
    return best


def _may_merge(a_units, b, h_lines, circles, v_lines=(), closed_rects=(), page_area=0.0):
    """断行续写合块判定：a_units 为已累积块内单元列表（最后一个为锚）"""
    a = a_units[-1]
    if b.get("kind") == "circle" or _center_in_circle(b, circles):
        return False
    if a.get("kind") == "circle":
        return False
    if b.get("source") != a.get("source"):
        return False
    if _ocr_vertical(b) or _ocr_vertical(a):
        return False
    if not _dir_parallel(a.get("dir"), b.get("dir")):
        return False
    ra, rb = a["rect"], b["rect"]
    # 仅向下合并（阅读顺序）
    if rb.y0 < ra.y0 - 0.5:
        return False
    ha = max(ra.height, 1.0)
    hb = max(rb.height, 1.0)
    ratio = min(ha, hb) / max(ha, hb)
    if not (0.75 <= ratio <= 1.33):
        return False
    gap = rb.y0 - ra.y1
    if gap > 0.78 * max(ha, hb) or gap < -0.35 * max(ha, hb):
        return False
    # 水平关系：无横向交叠时必须严格对齐且空隙极小，严禁跨列误合并
    cx_a = (ra.x0 + ra.x1) / 2.0
    cx_b = (rb.x0 + rb.x1) / 2.0
    overlap = min(ra.x1, rb.x1) - max(ra.x0, rb.x0)
    if overlap <= 0.0:
        aligned = (abs(rb.x0 - ra.x0) <= 1.8 or abs(cx_a - cx_b) <= 1.8
                   or abs(rb.x1 - ra.x1) <= 1.8)
        if not aligned or (-overlap) > 0.5 * max(ha, hb):
            return False
    # 语义断点守卫
    ta = (a.get("text") or "").strip()
    tb = (b.get("text") or "").strip()
    if _LIST_MARKER_RE.match(tb):
        return False
    if _QTY_TAIL_RE.search(ta) or _QTY_TAIL_RE.search(tb) or _LABEL_TAIL_RE.search(ta):
        return False
    if _SENT_TAIL_RE.search(ta):
        union_w = max(ra.x1, rb.x1) - min(ra.x0, rb.x0)
        if ra.width < 0.68 * union_w:
            return False
    if _h_line_between(a, b, h_lines):
        return False
    if _v_line_between(a, b, v_lines):
        return False
    if closed_rects:
        ca = _smallest_cell(ra, closed_rects, page_area)
        cb = _smallest_cell(rb, closed_rects, page_area)
        if ca != cb:
            return False
    return True


def _unit_cell(rect, obstacles):
    """单元所属单元格：优先包含中心的最小封闭矩形（剔除 >=0.35 页面积的整页外框），
    否则由表格线栅格合成（与 solve_safe_zones 的单元格判定同源）。
    返回 (cell 或 None, 是否来自封闭矩形)。"""
    if not obstacles:
        return None, False
    page_rect = obstacles.get("page_rect")
    page_area = page_rect.get_area() if page_rect is not None else 0.0
    cell = _smallest_cell(rect, obstacles.get("closed_rects", []), page_area)
    if cell is not None:
        return cell, True
    synth = _synth_cell_from_lines(rect, obstacles.get("h_lines", []),
                                   obstacles.get("v_lines", []))
    return (fitz.Rect(synth), False) if synth is not None else (None, False)


def _may_merge_inline(a, b, v_lines, circles, closed_rects=(), page_area=0.0,
                      cell_of=None):
    """同格/紧密同基线左右相邻片段缝合判定（a 在左，b 在右）。
    cell_of(rect) -> (cell, 来自封闭矩形)：提供时按与安全区同源的方式判定所属格。"""
    if a.get("kind") == "circle" or b.get("kind") == "circle":
        return False
    if _center_in_circle(a, circles) or _center_in_circle(b, circles):
        return False
    if b.get("source") != a.get("source"):
        return False
    if _ocr_vertical(a) or _ocr_vertical(b):
        return False
    if not _dir_parallel(a.get("dir"), b.get("dir")):
        return False
    ra, rb = a["rect"], b["rect"]
    if rb.x0 < ra.x0 - 0.5:
        return False
    ha, hb = max(ra.height, 1.0), max(rb.height, 1.0)
    line_h = max(ha, hb)
    ratio = min(ha, hb) / line_h
    if not (0.75 <= ratio <= 1.33):
        return False
    cy_a = (ra.y0 + ra.y1) / 2.0
    cy_b = (rb.y0 + rb.y1) / 2.0
    if abs(cy_a - cy_b) > 0.35 * line_h:
        return False
    hgap = rb.x0 - ra.x1
    if hgap < -0.35 * line_h:
        return False
    if _v_line_between(a, b, v_lines):
        return False
    ta = (a.get("text") or "").strip()
    tb = (b.get("text") or "").strip()
    if _LIST_MARKER_RE.match(tb):
        return False
    if _QTY_TAIL_RE.search(ta) or _QTY_TAIL_RE.search(tb) or _LABEL_TAIL_RE.search(ta):
        return False
    if _SENT_TAIL_RE.search(ta):
        return False
    if cell_of is not None:
        ca, from_closed = cell_of(ra)
        cb = cell_of(rb)[0]
    else:
        ca = _smallest_cell(ra, closed_rects, page_area) if closed_rects else None
        cb = _smallest_cell(rb, closed_rects, page_area) if closed_rects else None
        from_closed = True
    if ca != cb:
        return False
    if ca is not None and ca.height <= max(5.0 * line_h, 60.0):
        # 同一较紧凑的表格单元格：放宽水平间隙（如 P5 Material 格中拆成两段的片段）
        if hgap > min(ca.width * 0.45, max(4.5 * line_h, 36.0)):
            return False
    elif ca is not None and from_closed:
        # 同一封闭框但并不紧凑（如 Notes 大框）：只缝合适度间隙
        if hgap > max(1.8 * line_h, 14.0):
            return False
    else:
        # 开放区或整片绘图区：仅缝合极近片段，避免误并相邻独立短标签
        if hgap > 0.65 * line_h:
            return False
    return True


def join_unit_texts(units):
    """块内多行原文拼接：CJK 相邻行直接相连，其余以空格连接（供翻译与词库键）"""
    parts = [u.get('text', '').strip() for u in units if u.get('text', '').strip()]
    if not parts:
        return ""
    out = parts[0]
    for p in parts[1:]:
        if re.search(r'[一-鿿]$', out) and re.match(r'^[一-鿿（(]', p):
            out += p
        else:
            out += ' ' + p
    return out


def group_cad_units(raw_units, obstacles):
    """把原始翻译单元按版式聚合成块。
    返回 block 列表：{rect, units, source, dir, color, line_h, kind, circle}。
    断点守卫：列表编号 / BOM 数量条目 / 冒号标签 / 短句尾收行绝不误合并；
    符号圆圈内/旁编号严格隔离。"""
    circles = obstacles.get("symbol_circles", []) if obstacles else []
    h_lines = obstacles.get("h_lines", []) if obstacles else []
    v_lines = obstacles.get("v_lines", []) if obstacles else []
    closed_rects = obstacles.get("closed_rects", []) if obstacles else []
    page_rect = obstacles.get("page_rect") if obstacles else None
    page_area = page_rect.get_area() if page_rect is not None else 0.0
    units = []
    for u in raw_units:
        u = dict(u)
        u.setdefault("source", "vector")
        u.setdefault("dir", None)
        u.setdefault("color", None)
        circ = _center_in_circle(u, circles)
        if circ:
            u["kind"] = "circle"
            u["circle"] = circ
        else:
            u.setdefault("kind", None)
            u["circle"] = None
        units.append(u)

    # 排序：阅读顺序（y 优先、x 次之）；圆圈单元整体前移隔离，防止被合并
    units.sort(key=lambda u: (round(u["rect"].y0, 1), u["rect"].x0))
    cell_cache = {}

    def cell_of(r):
        key = tuple(r)
        if key not in cell_cache:
            cell_cache[key] = _unit_cell(r, obstacles)
        return cell_cache[key]

    blocks = []
    for u in units:
        if u["kind"] == "circle":
            blocks.append({"rect": fitz.Rect(u["rect"]), "units": [u],
                           "source": u["source"], "dir": u.get("dir"),
                           "color": u.get("color"), "line_h": u["rect"].height,
                           "kind": "circle", "circle": u["circle"]})
            continue
        placed = False
        for blk in blocks:
            if blk["kind"] == "circle" or blk["units"][0].get("kind") == "circle":
                continue
            last_u = blk["units"][-1]
            # 优先尝试同基线左右片段缝合（兼容轻微 y 抖动）
            if _may_merge_inline(last_u, u, v_lines, circles, closed_rects, page_area,
                                 cell_of=cell_of):
                blk["units"].append(u)
                blk["rect"] |= fitz.Rect(u["rect"])
                blk["line_h"] = max(blk["line_h"], u["rect"].height)
                if u.get("dir"):
                    blk["dir"] = u["dir"]
                if u.get("color") and blk.get("color") is None:
                    blk["color"] = u["color"]
                placed = True
                break
            if _may_merge_inline(u, last_u, v_lines, circles, closed_rects, page_area,
                                 cell_of=cell_of):
                blk["units"].insert(len(blk["units"]) - 1, u)
                blk["rect"] |= fitz.Rect(u["rect"])
                blk["line_h"] = max(blk["line_h"], u["rect"].height)
                if u.get("dir"):
                    blk["dir"] = u["dir"]
                if u.get("color") and blk.get("color") is None:
                    blk["color"] = u["color"]
                placed = True
                break
            if _may_merge(blk["units"], u, h_lines, circles, v_lines, closed_rects, page_area):
                blk["units"].append(u)
                blk["rect"] |= fitz.Rect(u["rect"])
                blk["line_h"] = max(blk["line_h"], u["rect"].height)
                if u.get("dir"):
                    blk["dir"] = u["dir"]
                if u.get("color") and blk.get("color") is None:
                    blk["color"] = u["color"]
                placed = True
                break
        if not placed:
            blocks.append({"rect": fitz.Rect(u["rect"]), "units": [u],
                           "source": u.get("source", "vector"),
                           "dir": u.get("dir"), "color": u.get("color"),
                           "line_h": u["rect"].height,
                           "kind": u.get("kind"), "circle": None})
    for blk in blocks:
        text = join_unit_texts(blk["units"])
        if not blk["kind"]:
            if len(blk["units"]) >= 2 or len(text) >= 40:
                blk["kind"] = "note_para"
            else:
                blk["kind"] = "label"
        blk["text"] = text
    return blocks


# ==================== 3. 安全区 / 对齐 / 朝向 ====================
def _synth_cell_from_lines(rect, h_lines, v_lines):
    """表格线栅格合成的单元格：找上下左右四条最近的结构线"""
    top = bot = None
    for (x0, y, x1) in h_lines:
        cover = min(x1, rect.x1) - max(x0, rect.x0)
        if cover < 0.55 * rect.width:
            continue
        if y <= rect.y0 + 1.0 and (top is None or y > top):
            top = y
        if y >= rect.y1 - 1.0 and (bot is None or y < bot):
            bot = y
    left = right = None
    for (x, y0, y1) in v_lines:
        cover = min(y1, rect.y1) - max(y0, rect.y0)
        if cover < 0.55 * rect.height:
            continue
        if x <= rect.x0 + 1.0 and (left is None or x > left):
            left = x
        if x >= rect.x1 - 1.0 and (right is None or x < right):
            right = x
    if top is None or bot is None or left is None or right is None:
        return None
    if bot - top < 2 or right - left < 2:
        return None
    # Four projections alone can form a phantom cell between unrelated lines.
    for y in (top, bot):
        if not any(abs(v-y) <= 1 and a <= left+2 and b >= right-2 for a, v, b in h_lines):
            return None
    for x in (left, right):
        if not any(abs(v-x) <= 1 and a <= top+2 and b >= bot-2 for v, a, b in v_lines):
            return None
    return fitz.Rect(left, top, right, bot)


def _text_cell(cell, rect, clip, obstacles):
    if cell.get_area() > 0.35 * clip.get_area():
        return False
    inside = cell + (1, 1, -1, -1)
    if any(inside.intersects(r) for r in obstacles.get('graphic_obstacles', [])):
        return False
    if any(inside.intersects(fitz.Rect(x-r, y-r, x+r, y+r))
           for x, y, r in obstacles.get('symbol_circles', [])):
        return False
    if any(inside.y0 < y < inside.y1 and min(b, inside.x1) > max(a, inside.x0)
           for a, y, b in obstacles.get('h_lines', [])):
        return False
    if any(inside.x0 < x < inside.x1 and min(b, inside.y1) > max(a, inside.y0)
           for x, a, b in obstacles.get('v_lines', [])):
        return False
    return (cell.height <= max(4.5 * rect.height, 36) or cell.width <= 0.6 * clip.width
            or cell.width <= 2 * rect.width)


def _infer_align(units, cell):
    """由行 x0/cx/x1 分布与格内贴边距离反推对齐方式"""
    if not units:
        return "center"
    if len(units) >= 2:
        x0s = [u["rect"].x0 for u in units]
        cxs = [(u["rect"].x0 + u["rect"].x1) / 2 for u in units]
        x1s = [u["rect"].x1 for u in units]

        def spread(vals):
            return max(vals) - min(vals)
        tol = 2.5
        if spread(x0s) <= tol:
            return "left"
        if spread(cxs) <= tol:
            return "center"
        if spread(x1s) <= tol:
            return "right"
        if spread(x0s) < spread(cxs):
            return "left"
        return "center"
    u = units[0]
    r = u["rect"]
    if cell is None:
        return "center"
    lg = r.x0 - cell.x0
    rg = cell.x1 - r.x1
    if abs(lg - rg) <= 0.18 * max(cell.width, 1.0):
        return "center"
    return "left" if lg < rg else "right"


def clip_rect_at_walls(rect, obstacles, max_frac=0.25, protect=0.5, long_only=False):
    """主块落在某侧、仅少数毛刺（<=max_frac 宽/高）越过长结构线（v_lines/h_lines）时，
    将越界边缘裁回长墙线保护距内，防止跨越墙线导致探测跳过或擦除咬断边框。
    long_only=True 用于矢量块：仅针对长表格/外框结构线（>=max(40, 3*h)）裁边。"""
    r = fitz.Rect(rect)
    if r.is_empty or not obstacles:
        return r
    for (x, y0, y1) in obstacles.get("v_lines", []):
        min_v = max(40.0, r.height * 3.0) if long_only else max(20.0, r.height * 0.8)
        if (y1 - y0) < min_v:
            continue
        if min(y1, r.y1) - max(y0, r.y0) < 0.5 * max(r.height, 1.0):
            continue
        if r.x0 < x < r.x1:
            left_part = x - r.x0
            right_part = r.x1 - x
            if right_part <= max_frac * r.width and left_part > right_part:
                r.x1 = max(r.x0 + 1.0, x - protect)
            elif left_part <= max_frac * r.width and right_part > left_part:
                r.x0 = min(r.x1 - 1.0, x + protect)
    for (x0, y, x1) in obstacles.get("h_lines", []):
        min_h = max(40.0, r.width * 3.0) if long_only else max(20.0, r.width * 0.8)
        if (x1 - x0) < min_h:
            continue
        if min(x1, r.x1) - max(x0, r.x0) < 0.5 * max(r.width, 1.0):
            continue
        if r.y0 < y < r.y1:
            top_part = y - r.y0
            bot_part = r.y1 - y
            if bot_part <= max_frac * r.height and top_part > bot_part:
                r.y1 = max(r.y0 + 1.0, y - protect)
            elif top_part <= max_frac * r.height and bot_part > top_part:
                r.y0 = min(r.y1 - 1.0, y + protect)
    return r


def _nearest_wall_span(rect, obstacles, page_rect, blocks_rects, side):
    """rect 向 side 方向探测到最近墙的距离（墙=结构线/闭合框/图形/静态框/邻块/页边）"""
    walls = []
    for (x0, y, x1) in obstacles.get("h_lines", []):
        walls.append(fitz.Rect(x0, y - 0.5, x1, y + 0.5))
    for (x, y0, y1) in obstacles.get("v_lines", []):
        walls.append(fitz.Rect(x - 0.5, y0, x + 0.5, y1))
    walls.extend(obstacles.get("closed_rects", []))
    walls.extend(obstacles.get("graphic_obstacles", []))
    walls.extend(obstacles.get("static_boxes", []))
    for (cx, cy, r) in obstacles.get("symbol_circles", []):
        walls.append(fitz.Rect(cx - r, cy - r, cx + r, cy + r))
    walls.extend(blocks_rects)
    walls.append(page_rect)
    span = None
    for w in walls:
        if side in ("left", "right"):
            ov = min(w.y1, rect.y1) - max(w.y0, rect.y0)
            if ov <= max(2.0, 0.25 * min(rect.height, w.height)):
                continue
            if side == "left" and w.x1 <= rect.x0 + 0.5:
                d = rect.x0 - w.x1
                span = d if span is None else min(span, d)
            if side == "right" and w.x0 >= rect.x1 - 0.5:
                d = w.x0 - rect.x1
                span = d if span is None else min(span, d)
        else:
            ov = min(w.x1, rect.x1) - max(w.x0, rect.x0)
            if ov <= max(2.0, 0.25 * min(rect.width, w.width)):
                continue
            if side == "top" and w.y1 <= rect.y0 + 0.5:
                d = rect.y0 - w.y1
                span = d if span is None else min(span, d)
            if side == "bottom" and w.y0 >= rect.y1 - 0.5:
                d = w.y0 - rect.y1
                span = d if span is None else min(span, d)
    if span is None:
        span = {"left": rect.x0 - page_rect.x0, "right": page_rect.x1 - rect.x1,
                "top": rect.y0 - page_rect.y0, "bottom": page_rect.y1 - rect.y1}[side]
    return max(span, 0.0)


def solve_safe_zones(blocks, obstacles, page_rect=None):
    """为每个块求解安全排版框。返回 plan 列表（与 blocks 同序）：
    {safe, base, align, rot, cell, circle, kind}。"""
    if page_rect is None:
        page_rect = obstacles.get("page_rect")
    clip = fitz.Rect(page_rect.x0 + PAGE_PAD, page_rect.y0 + PAGE_PAD,
                     page_rect.x1 - PAGE_PAD, page_rect.y1 - PAGE_PAD)
    closed = [fitz.Rect(r) for r in obstacles.get("closed_rects", [])]
    blocks_rects = [
        clip_rect_at_walls(fitz.Rect(b["rect"]), obstacles,
                           long_only=(b.get("source") != "ocr"))
        for b in blocks
    ]
    plans = []
    for i, blk in enumerate(blocks):
        rect = fitz.Rect(blocks_rects[i])
        rect.intersect(clip)
        plan = {"safe": fitz.Rect(rect), "base": fitz.Rect(rect),
                "align": "center", "rot": 0, "cell": None,
                "circle": blk.get("circle"), "kind": blk.get("kind") or "label"}
        direction = blk.get('dir')
        if direction is not None:
            dx, dy = direction
            plan['rot'] = ((90 if dy < 0 else 270) if abs(dy) > abs(dx)
                           else (180 if dx < 0 else 0))
        if blk.get("kind") == "circle":
            ccx, ccy, r = blk["circle"]
            plan["safe"] = fitz.Rect(ccx - r, ccy - r, ccx + r, ccy + r)
            plan["align"] = "center"
            plans.append(plan)
            continue
        # --- 单元格匹配：闭合矩形优先，线栅格合成兜底 ---
        cell = None
        for cr in closed:
            grown = fitz.Rect(rect.x0 - 1.2, rect.y0 - 1.2, rect.x1 + 1.2, rect.y1 + 1.2)
            if cr.contains(grown) and cr.get_area() < clip.get_area() * 0.9:
                if cell is None or cr.get_area() < cell.get_area():
                    cell = fitz.Rect(cr)
        synth = _synth_cell_from_lines(rect, obstacles.get("h_lines", []),
                                       obstacles.get("v_lines", []))
        if synth is not None and (cell is None or synth.get_area() < cell.get_area()):
            cell = synth
        # A drawing region is not a text cell, even if densely annotated.
        if cell is not None and _text_cell(cell, rect, clip, obstacles):
            plan["cell"] = fitz.Rect(cell)
            plan["safe"] = fitz.Rect(cell.x0 + CELL_PAD_X, cell.y0 + CELL_PAD_Y,
                                     cell.x1 - CELL_PAD_X, cell.y1 - CELL_PAD_Y)
            plan["safe"].intersect(clip)
            plan["align"] = _infer_align(blk["units"], cell)
        else:
            # --- 开放/引线标注：四向探测，锚定近图元端仅向开阔侧延伸 ---
            others = [r for j, r in enumerate(blocks_rects) if j != i]
            spans = {s: _nearest_wall_span(rect, obstacles, clip, others, s)
                     for s in ("left", "right", "top", "bottom")}
            caps = {s: min(spans[s] - 1.0,
                           max(rect.width * 2.8, rect.width + 140.0))
                    if s in ("left", "right") else
                    min(spans[s] - 1.0, max(rect.height * 2.8, rect.height + 60.0))
                    for s in spans}
            full_safe = fitz.Rect(
                max(rect.x0 - max(caps["left"], 0.0), clip.x0),
                max(rect.y0 - max(caps["top"], 0.0), clip.y0),
                min(rect.x1 + max(caps["right"], 0.0), clip.x1),
                min(rect.y1 + max(caps["bottom"], 0.0), clip.y1))
            # 开放区多行段落或右侧受限且下方留白充足时：优先控制宽度并利用下方空白多行折行
            # （仅限水平书写的块：旋转标注的书写方向不是页面的"下方"，保持对称安全框）
            is_multi = len(blk.get("units") or []) >= 2 or blk.get("kind") == "note_para"
            right_tight = spans["right"] < max(rect.width * 0.6, 40.0)
            bottom_ample = spans["bottom"] >= max(rect.height * 1.5, 20.0)
            rotated = plan["rot"] in (90, 180, 270)
            if not rotated and (is_multi or right_tight) and bottom_ample:
                c_left = min(max(spans["left"] - 1.0, 0.0), max(rect.width * 0.15, 10.0))
                c_right = min(max(spans["right"] - 1.0, 0.0), max(rect.width * 0.25, 16.0))
                # 首行锚定原块顶边：译文只向下生长，不向上侵占原块上方的区域
                c_top = 0.0
                c_bot = min(max(spans["bottom"] - 1.0, 0.0),
                            max(rect.height * 4.0, rect.height + 120.0))
                plan["safe"] = fitz.Rect(
                    max(rect.x0 - c_left, clip.x0),
                    max(rect.y0 - c_top, clip.y0),
                    min(rect.x1 + c_right, clip.x1),
                    min(rect.y1 + c_bot, clip.y1))
                plan["open_full_safe"] = full_safe
                if is_multi:
                    plan["align"] = _infer_align(blk.get("units") or [], None)
            else:
                plan["safe"] = full_safe
            left, right = spans['left'], spans['right']
            if min(left, right) < 30 and abs(left-right) >= 2:
                if left < right:
                    plan['align'], plan['safe'].x0 = 'left', rect.x0
                else:
                    plan['align'], plan['safe'].x1 = 'right', rect.x1
        if plan['rot'] in (90, 270):
            plan['align'] = 'center'
        plans.append(plan)
    return plans


# ==================== 文本测量与折行 ====================
_FONT_CACHE = {}


def _measure_font(fontfile=None):
    key = fontfile or "__helv__"
    f = _FONT_CACHE.get(key)
    if f is None:
        try:
            f = fitz.Font(fontfile=fontfile) if fontfile else fitz.Font("helv")
        except Exception:
            f = False
        _FONT_CACHE[key] = f
    return f or None


def text_width(text, size, fontfile=None):
    f = _measure_font(fontfile)
    if f is not None:
        try:
            return f.text_length(text, fontsize=size)
        except Exception:
            pass
    return 0.6 * len(text) * size


def _char_breakable(ch):
    o = ord(ch)
    return (0x2E80 <= o <= 0x9FFF or 0xAC00 <= o <= 0xD7FF
            or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFF60
            or 0x20000 <= o <= 0x2FA1F or ch in "·/-")


def _wrap_text(text, max_w, size, fontfile=None):
    """按词折行；CJK 字符可断；超宽单词兜底硬切。返回行列表。"""
    lines, cur = [], ""
    cur_w = 0.0
    for word in text.split():
        ww = text_width(word, size, fontfile) + (text_width(" ", size, fontfile) if cur else 0)
        if cur and cur_w + ww > max_w:
            lines.append(cur)
            cur, cur_w = "", 0.0
        if text_width(word, size, fontfile) <= max_w:
            sep = " " if cur else ""
            cur = cur + sep + word
            cur_w = text_width(cur, size, fontfile)
            continue
        # 超宽单词：优先按可断字符切，拉丁单词最后硬切
        segs, s_cur = [], ""
        for ch in word:
            cand = s_cur + ch
            if s_cur and text_width(cand, size, fontfile) > max_w and (
                    _char_breakable(ch) or _char_breakable(s_cur[-1])):
                segs.append(s_cur)
                s_cur = ch
            else:
                s_cur = cand
        if s_cur:
            segs.append(s_cur)
        for seg in segs:
            cand = (cur + " " + seg) if cur else seg
            if cur and text_width(cand, size, fontfile) > max_w:
                lines.append(cur)
                cur = seg
            else:
                cur = cand
            cur_w = text_width(cur, size, fontfile)
    if cur:
        lines.append(cur)
    return lines or [text]


def fit_text_plan(dst, safe, natural, fontfile=None, align="center",
                  base_cx=None, base_cy=None, rot=0, circle=None,
                  floor_size=None, line_gap=LINE_GAP, anchor=None):
    """三级自适应排版求解。返回 plan dict：
    lines / size / ls(是否启用紧凑字距) / content_w / content_h / render_rect /
    overflow / floor_hit。
    1) 原字号安全框内排布；2) 微收字距 -0.02em（等效约 3% 宽度）；
    3) 等比缩字至下限 max(natural*0.50, 3.5pt)。仍放不下 → overflow=True。
    anchor：原文字块矩形（左/右对齐锚定原排版位置，不随安全区扩展漂移）。"""
    dst = (dst or "").strip() or " "
    natural = max(float(natural or 6.0), 4.0)
    floor = floor_size or max(natural * 0.50, MIN_FONT_FLOOR)
    base = fitz.Rect(safe)
    if circle is not None:
        ccx, ccy, r = circle
        inner = 1.35 * r
        base = fitz.Rect(ccx - inner / 2, ccy - inner / 2, ccx + inner / 2, ccy + inner / 2)
    # 旋转块：长度轴预算 = 安全框高，厚度轴预算 = 安全框宽
    if rot in (90, 270):
        max_w = max(base.height, 2.0)
        max_h = max(base.width, 2.0)
    else:
        max_w = max(base.width, 2.0)
        max_h = max(base.height, 2.0)
    plan = None

    def try_size(size, ls=False):
        width_budget = max_w * (0.97 if ls else 1.0)
        lines = _wrap_text(dst, width_budget, size, fontfile)
        cw = max(text_width(ln, size, fontfile) for ln in lines)
        ch = len(lines) * size * line_gap
        return lines, cw, ch

    # 逐级：原字号 → 紧凑字距 → 缩字
    for size, ls in ((natural, False), (natural, True)):
        lines, cw, ch = try_size(size, ls)
        if ch <= max_h + 0.35 and cw <= max_w + 0.35:
            plan = {"lines": lines, "size": size, "ls": ls, "content_w": cw,
                    "content_h": ch, "overflow": False, "floor_hit": False}
            break
    if plan is None:
        size = natural
        while True:
            size *= 0.95
            if size <= floor:
                size = floor
            lines, cw, ch = try_size(size)
            if ch <= max_h + 0.35 and cw <= max_w + 0.35:
                plan = {"lines": lines, "size": size, "ls": False,
                        "content_w": cw, "content_h": ch,
                        "overflow": False, "floor_hit": size <= floor + 0.01}
                break
            if size <= floor:
                plan = {"lines": lines, "size": size, "ls": False,
                        "content_w": cw, "content_h": ch, "overflow": True,
                        "floor_hit": True}
                break
    return _place_fit(plan, base, align, base_cx, base_cy, rot, anchor)


def _place_fit(plan, base, align, base_cx, base_cy, rot, anchor):
    # --- 落位：锚定原排版位置；渲染框按内容尺寸外加少量余量，
    #     防 MuPDF htmlbox 内建边距把精确贴边的框误触发非预期缩字 ---
    size = plan["size"]
    cw, ch = plan["content_w"], plan["content_h"]
    plan["text_align"] = "center" if rot in (90, 270) else align
    wslack = max(3.0, cw * 0.05)
    hslack = max(1.5, size * 0.45)
    anchor = fitz.Rect(anchor) if anchor is not None else None
    if base_cx is None:
        base_cx = ((anchor.x0 + anchor.x1) / 2.0 if anchor is not None
                   else (base.x0 + base.x1) / 2.0)
    if base_cy is None:
        base_cy = ((anchor.y0 + anchor.y1) / 2.0 if anchor is not None
                   else (base.y0 + base.y1) / 2.0)
    if rot in (90, 270):
        # 旋转渲染：厚度轴（行高方向）横向、长度轴（行宽方向）纵向。
        # MuPDF rotate=90 时内容自 (rect.x0, rect.y1) 起向右上排（首字符在底），
        # rotate=270 时自 (rect.x1, rect.y0) 起向左下排；两轴对称留量配合
        # text-align:center 等效双向居中（竖排标注一律居中锚定）。
        th = ch          # 厚度 = 多行行高方向
        ln = cw          # 长度 = 最长行宽
        pad_t = 0.8 + hslack        # 厚度方向留量，防贴边触发缩字
        pad_l = 2.0 + wslack / 2.0  # 长度方向留量
        plan["render_rect"] = fitz.Rect(
            base_cx - th / 2.0 - pad_t,
            base_cy - ln / 2.0 - pad_l,
            base_cx + th / 2.0 + pad_t,
            base_cy + ln / 2.0 + pad_l)
    else:
        if align == "left":
            x0 = anchor.x0 if anchor is not None else base.x0
        elif align == "right":
            x1a = anchor.x1 if anchor is not None else base.x1
            x0 = x1a - cw - wslack
        else:
            x0 = base_cx - (cw + wslack) / 2.0
        y0 = base_cy - (ch + hslack) / 2.0
        plan["render_rect"] = fitz.Rect(x0, y0, x0 + cw + wslack, y0 + ch + hslack)
    # 墨迹框：纯内容尺寸（无余量），供碰撞/避让审计用；
    # 锚定落位后若墨迹越出安全框（远锚侧过长），在安全框内平移回位
    if rot in (90, 270):
        th_i, ln_i = ch, cw
        ink = fitz.Rect(base_cx - th_i / 2.0, base_cy - ln_i / 2.0,
                        base_cx + th_i / 2.0, base_cy + ln_i / 2.0)
    else:
        if align == "left":
            ix0 = anchor.x0 if anchor is not None else base.x0
        elif align == "right":
            ix0 = (anchor.x1 if anchor is not None else base.x1) - cw
        else:
            ix0 = base_cx - cw / 2.0
        ink = fitz.Rect(ix0, base_cy - ch / 2.0, ix0 + cw, base_cy + ch / 2.0)
    dx = dy = 0.0
    if ink.x0 < base.x0 - 0.2:
        dx = base.x0 - ink.x0
    elif ink.x1 > base.x1 + 0.2:
        dx = base.x1 - ink.x1
    if ink.y0 < base.y0 - 0.2:
        dy = base.y0 - ink.y0
    elif ink.y1 > base.y1 + 0.2:
        dy = base.y1 - ink.y1
    if abs(dx) > 0.01 or abs(dy) > 0.01:
        ink = fitz.Rect(ink.x0 + dx, ink.y0 + dy, ink.x1 + dx, ink.y1 + dy)
        plan["render_rect"] = fitz.Rect(
            plan["render_rect"].x0 + dx, plan["render_rect"].y0 + dy,
            plan["render_rect"].x1 + dx, plan["render_rect"].y1 + dy)
    plan["ink_rect"] = ink
    return plan


# force_size 版本：同侪组统一字号后重排
def fit_text_at_size(dst, safe, size, fontfile=None, align="center",
                     base_cx=None, base_cy=None, rot=0, circle=None,
                     line_gap=LINE_GAP, anchor=None):
    dst = (dst or "").strip() or " "
    base = fitz.Rect(safe)
    if circle is not None:
        ccx, ccy, r = circle
        inner = 1.35 * r
        base = fitz.Rect(ccx - inner / 2, ccy - inner / 2, ccx + inner / 2, ccy + inner / 2)
    if rot in (90, 270):
        max_w = max(base.height, 2.0)
        max_h = max(base.width, 2.0)
    else:
        max_w = max(base.width, 2.0)
        max_h = max(base.height, 2.0)
    lines = _wrap_text(dst, max_w, size, fontfile)
    cw = max(text_width(ln, size, fontfile) for ln in lines)
    ch = len(lines) * size * line_gap
    overflow = ch > max_h + 0.35 or cw > max_w + 0.35
    plan = {"lines": lines, "size": size, "ls": False, "content_w": cw,
            "content_h": ch, "overflow": overflow, "floor_hit": False}
    return _place_fit(plan, base, align, base_cx, base_cy, rot, anchor)


def fit_text_strict_in_safe(dst, safe, start_size, fontfile=None, align="center",
                            base_cx=None, base_cy=None, rot=0, circle=None,
                            line_gap=LINE_GAP, anchor=None):
    """二阶段保框折行缩字兜底：在 condense 之后或大字号按 0.50*natural 仍溢框时，
    允许继续自动折行与等比缩字直至 MIN_FONT_FLOOR，确保 ink_rect 严格被 safe 包容。"""
    return fit_text_plan(
        dst, safe, max(float(start_size or MIN_FONT_FLOOR), MIN_FONT_FLOOR),
        fontfile=fontfile, align=align, base_cx=base_cx, base_cy=base_cy,
        rot=rot, circle=circle, floor_size=MIN_FONT_FLOOR,
        line_gap=line_gap, anchor=anchor)


def reflow_cell_vertical_stack(plans, fontfile=None):
    """Allocate a single column's height by translated line count, not source y slots.
    若同格内存在非单列但相互碰撞/即将碰撞的多块，按阅读序顺排至互不侵入子槽位。"""
    cells = {}
    for p in plans:
        if p.get('cell') is not None:
            cells.setdefault(tuple(p['cell']), []).append(p)
    for members in cells.values():
        if len(members) < 2 or any(p.get('rot') or p.get('clipped') or not p.get('fit')
                                  for p in members):
            continue
        members.sort(key=lambda p: p['base'].y0)
        is_single_col = not any(b['base'].y0 < a['base'].y1 - 1.5
                                for a, b in zip(members, members[1:]))
        if not is_single_col:
            # 非单列：仅在格内两块 ink_rect 实际碰撞或贴近碰撞时触发阅读序子槽位重排
            has_overlap = False
            for idx_a in range(len(members)):
                ia = fitz.Rect(members[idx_a]['fit'].get('ink_rect') or members[idx_a]['base'])
                for idx_b in range(idx_a + 1, len(members)):
                    ib = fitz.Rect(members[idx_b]['fit'].get('ink_rect') or members[idx_b]['base'])
                    min_a = min(ia.get_area(), ib.get_area())
                    if min_a > 0 and rects_overlap_area(ia, ib) > 0.05 * min_a:
                        has_overlap = True
                        break
                if has_overlap:
                    break
            if not has_overlap:
                continue
            members.sort(key=lambda p: (round(p['base'].y0 / max(p['base'].height, 4.0)),
                                        p['base'].x0))
        xs = [p['base'].x0 for p in members]
        same_left = (is_single_col and max(xs) - min(xs) <= 2
                     and all(p['align'] != 'right' for p in members))
        size = min(p['fit']['size'] for p in members)
        floor = min(size, max(MIN_FONT_FLOOR, max(p.get('natural', size) for p in members) / 2))
        if not is_single_col:
            floor = MIN_FONT_FLOOR
        cell = members[0]['cell']
        top = max(cell.y0 + CELL_PAD_Y, members[0]['cell_safe'].y0)
        bottom = min(cell.y1 - CELL_PAD_Y, members[0]['cell_safe'].y1)
        while True:
            gap = max(1.5, size * .38)
            heights = []
            for p in members:
                safe = fitz.Rect(p['cell_safe'])
                if same_left:
                    safe.x0 = max(safe.x0, min(xs))
                lines = _wrap_text(p['dst'], safe.width, size, fontfile)
                heights.append(len(lines) * size * LINE_GAP)
            usable = max(0, bottom - top - gap * (len(members)-1))
            if sum(heights) <= usable or size <= floor:
                break
            size = max(floor, .95 * size)
        scale = min(1, usable / max(sum(heights), 1e-6))
        y = max(top, min(members[0]['base'].y0, bottom - sum(heights)*scale - gap*(len(members)-1)))
        for p, height in zip(members, heights):
            safe = fitz.Rect(p['cell_safe'])
            if same_left:
                safe.x0 = max(safe.x0, min(xs))
                p['align'] = 'left'
            safe.y0, safe.y1 = y, y + height * scale
            p['safe'], p['base_cy'] = safe, (safe.y0 + safe.y1) / 2
            p['fit'] = fit_text_at_size(p['dst'], safe, size, fontfile, align=p['align'],
                                        base_cy=p['base_cy'], anchor=safe if same_left else p['base'])
            y = safe.y1 + gap


# ==================== 4. 同侪视觉组字号统一 ====================
def build_peer_groups(blocks, plans):
    """聚类同侪组：
    A. 同一闭合单元格（含线栅格合成格）内的兄弟条目；
    B. 同列簇（格 x 重叠 >= 70% 且宽度接近）；
    C. 对称重复标注（原文相同且出现 >= 2 次）。"""
    n = len(blocks)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    orig_texts = {}
    for i, blk in enumerate(blocks):
        t = join_unit_texts(blk["units"])
        if t:
            orig_texts.setdefault(t, []).append(i)
    for idxs in orig_texts.values():
        if len(idxs) >= 2:
            for k in idxs[1:]:
                union(idxs[0], k)
    for i in range(n):
        ci = plans[i].get("cell")
        if ci is None:
            continue
        for j in range(i + 1, n):
            cj = plans[j].get("cell")
            if cj is None:
                continue
            same = abs(ci.x0 - cj.x0) < 2 and abs(ci.x1 - cj.x1) < 2 and abs(ci.y0 - cj.y0) < 2 and abs(ci.y1 - cj.y1) < 2
            col = (min(ci.x1, cj.x1) - max(ci.x0, cj.x0) >= 0.7 * min(ci.width, cj.width)
                   and max(ci.width, cj.width) <= 1.5 * min(ci.width, cj.width)
                   and 0 < abs(cj.y0 - ci.y0) < 40 * max(ci.height, cj.height))
            if same or col:
                union(i, j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [g for g in groups.values() if len(g) >= 2]


def harmonize_peer_groups(blocks, plans, fontfile=None, fit_func=None):
    """组内统一基准字号与行距：取各成员独立求解字号的稳健下界回写全组。
    单条极端偏长不拖垮全组（该条走更深折行/凝练）。返回被统一的成员下标数。"""
    _fit = fit_func or fit_text_at_size
    groups = build_peer_groups(blocks, plans)
    changed = 0
    for g in groups:
        members = [plans[i] for i in g]
        if any(m.get("fit") is None for m in members):
            continue
        sizes = sorted(m["fit"]["size"] for m in members)
        med = sizes[len(sizes) // 2]
        # A pair has no outlier majority: use the smaller member's tested fit.
        base = sizes[0] if len(sizes) == 2 else min(s for s in sizes if s >= 0.75 * med)
        for i in g:
            m = plans[i]
            if abs(m["fit"]["size"] - base) <= 0.01 and not m["fit"].get("overflow"):
                continue
            new_fit = _fit(m.get("dst") or "", m["safe"], base, fontfile=fontfile,
                           align=m.get("align", "center"),
                           base_cx=m.get("base_cx"), base_cy=m.get("base_cy"),
                           rot=m.get("rot", 0), circle=m.get("circle"),
                           anchor=m.get("base"))
            old = m['fit']
            if new_fit['overflow'] and (not old['overflow'] or base > old['size']):
                continue  # an already safe (or smaller) outlier must not be made worse
            m["fit"] = new_fit
            changed += 1
    return changed, len(groups)


# ==================== 碰撞检测辅助 ====================
def rects_overlap_area(a, b):
    r = fitz.Rect(a) & fitz.Rect(b)
    if r.is_empty:
        return 0.0
    return r.get_area()
