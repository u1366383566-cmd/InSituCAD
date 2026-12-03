# -*- coding: utf-8 -*-
"""CAD 交付质检与高召回识字（自适应切片 OCR / 圆圈补检 / 上下文翻译 /
保线擦除 / 碰撞避让 / qa_report）。

对应「可交付级」升级方案 Component 3：
1. detect_ocr_boxes_adaptive —— 按页面物理尺寸自适应 DPI（250~300，控制像素
   上限）；长边 > 2400px 时带 160px 重叠滑窗切片 OCR 并按 IoU / 中心包含去重；
   对有墨迹但未被常规命中的 8~36pt 符号圆圈裁 400 DPI 局部放大片补读，确保
   (进)/(出) 等圈内单字不漏检；同时收集不译静态框（尺寸数字/代号）。
2. attach_spatial_context —— 为短标/圈字注入 2.8*line_h 邻近文字上下文。
3. extract_fg_color —— OCR 框前景色：最深/最远于底色的像素簇中位色。
4. shrink_erase_rect —— SHX/OCR 擦除框内缩避开相邻框线与圆圈轮廓 0.4pt。
5. resolve_collisions_and_audit —— 译文框及静态框两两碰撞检测与余量内错位。
6. condense_overflow_items —— 触底仍溢框条目的定向凝练重写（走主翻译通道）。
7. build_qa_report / format_qa_summary —— 交付质检报告。

本模块不依赖 cad_pdf_translator（单向依赖），翻译通道以函数参数注入。
"""

import html as _html

import fitz

try:
    import numpy as np
    import cv2
except Exception:  # pragma: no cover
    np = None
    cv2 = None

# 切片 OCR 参数
SLICE_TRIGGER_PX = 2400     # 长边像素超过该值启用滑窗切片
SLICE_WINDOW_PX = 1800      # 窗口边长
SLICE_OVERLAP_PX = 160      # 相邻窗口重叠像素
SUPPLEMENT_DPI = 400        # 圆圈补检局部放大 DPI


def adaptive_dpi(page, base=280, cap_px=3600, max_dpi=300, min_dpi=200):
    """按页面物理尺寸自适应渲染 DPI：常规图纸 250~300，超长边限制像素总量"""
    long_pt = max(page.rect.width, page.rect.height)
    dpi = base
    if long_pt / 72.0 * dpi > cap_px:
        dpi = int(cap_px * 72.0 / max(long_pt, 1.0))
    return max(min_dpi, min(max_dpi, dpi))


# ==================== 内部工具 ====================
def _area(r):
    return max(r[2] - r[0], 0.0) * max(r[3] - r[1], 0.0)


def _iou(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(ix1 - ix0, 0.0) * max(iy1 - iy0, 0.0)
    if inter <= 0:
        return 0.0
    return inter / ( _area(a) + _area(b) - inter + 1e-9)


def _center_in(a, b, pad=2.0):
    cx, cy = (a[0] + a[2]) / 2.0, (a[1] + a[3]) / 2.0
    return (b[0] - pad <= cx <= b[2] + pad) and (b[1] - pad <= cy <= b[3] + pad)


def _overlap_ratio_min(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(ix1 - ix0, 0.0) * max(iy1 - iy0, 0.0)
    if inter <= 0:
        return 0.0
    return inter / (min(_area(a), _area(b)) + 1e-9)


def _dedup_boxes(items):
    """IoU >= 0.35、面积交叉占比 >= 0.45 或中心包含去重（切片窗口重叠区同一文字被读两次）"""
    out = []
    for it in sorted(items, key=lambda t: -_area(t["px"])):
        dup = False
        for kept in out:
            if (_iou(it["px"], kept["px"]) >= 0.35
                    or _overlap_ratio_min(it["px"], kept["px"]) >= 0.45
                    or _center_in(it["px"], kept["px"])):
                dup = True
                break
        if not dup:
            out.append(it)
    return out


def _run_ocr_on_image(png_bytes, img, ocr_func, local_call):
    """远程优先、本地兜底地跑一次 OCR，返回 [(x0,y0,x1,y1,text,conf)]"""
    items = None
    if ocr_func is not None:
        try:
            items = ocr_func(png_bytes)
        except Exception:
            items = None
    if items is None and local_call is not None:
        try:
            items = local_call(img)
        except Exception:
            items = []
    return list(items or [])


def _clip_crop_png(page, clip_rect, dpi):
    pm = page.get_pixmap(matrix=fitz.Matrix(dpi / 72.0, dpi / 72.0),
                         clip=clip_rect, alpha=False)
    return pm.tobytes("png")


# ==================== 1. 自适应 OCR + 圆圈补检 ====================
def detect_ocr_boxes_adaptive(page, img, dpi, ocr_func, local_call=None,
                              existing_rects=(), obstacles=None,
                              static_judge=None):
    """整页高召回 OCR：自适应 DPI + 大图滑窗切片 + 符号圆圈 400DPI 补检。
    返回 (units, statics, meta)：
    units   = [{'rect'(pt), 'text', 'px'(本页 img 像素坐标), 'line_h', 'source':'ocr'}]
    statics = [{'rect'(pt), 'text'}] 不译静态框（尺寸数字/代号）
    meta    = {'dpi', 'sliced', 'supplements'}"""
    scale = 72.0 / float(dpi)
    h_px, w_px = img.shape[:2]
    raw = []          # (px_box, text, conf)
    sliced = False
    if max(h_px, w_px) > SLICE_TRIGGER_PX:
        sliced = True
        step_x = max(SLICE_WINDOW_PX - SLICE_OVERLAP_PX, 400)
        step_y = max(SLICE_WINDOW_PX - SLICE_OVERLAP_PX, 400)
        xs = list(range(0, max(w_px - SLICE_OVERLAP_PX, 1), step_x)) or [0]
        ys = list(range(0, max(h_px - SLICE_OVERLAP_PX, 1), step_y)) or [0]
        for wy in ys:
            for wx in xs:
                x0, y0 = wx, wy
                x1, y1 = min(wx + SLICE_WINDOW_PX, w_px), min(wy + SLICE_WINDOW_PX, h_px)
                if x1 - x0 < 60 or y1 - y0 < 60:
                    continue
                crop = img[y0:y1, x0:x1]
                ok, buf = cv2.imencode('.png', crop) if cv2 is not None else (False, None)
                if not ok:
                    continue
                for (a0, b0, a1, b1, t, c) in _run_ocr_on_image(
                        buf.tobytes(), crop, ocr_func, local_call):
                    t = str(t).strip()
                    if not t:
                        continue
                    px = (a0 + x0, b0 + y0, a1 + x0, b1 + y0)
                    # 落回本切片区域的才保留（_fake OCR 可能返回区域外结果）
                    if px[2] <= x0 + 2 or px[0] >= x1 - 2 or px[3] <= y0 + 2 or px[1] >= y1 - 2:
                        continue
                    raw.append((px, t, float(c)))
    else:
        ok, buf = cv2.imencode('.png', img) if cv2 is not None else (False, None)
        if ok:
            for (a0, b0, a1, b1, t, c) in _run_ocr_on_image(
                    buf.tobytes(), img, ocr_func, local_call):
                t = str(t).strip()
                if t:
                    raw.append(((a0, b0, a1, b1), t, float(c)))

    units, statics = [], []
    for (px, t, conf) in raw:
        entry = {"px": px, "text": t, "conf": conf}
        if static_judge is not None and static_judge(t):
            statics.append(entry)
        else:
            units.append(entry)
    # 与文字层既有单元去重：中心落入既框（外扩2pt）或面积交叉占比 >=0.45 / IoU >=0.35 均丢弃
    kept = []
    for u in units:
        u_pt = (u["px"][0] * scale, u["px"][1] * scale,
                u["px"][2] * scale, u["px"][3] * scale)
        cx = (u_pt[0] + u_pt[2]) / 2.0
        cy = (u_pt[1] + u_pt[3]) / 2.0
        c = fitz.Point(cx, cy)
        dup_existing = False
        for r in existing_rects:
            if fitz.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2).contains(c):
                dup_existing = True
                break
            r_t = (r.x0, r.y0, r.x1, r.y1)
            if _overlap_ratio_min(u_pt, r_t) >= 0.45 or _iou(u_pt, r_t) >= 0.35:
                dup_existing = True
                break
        if dup_existing:
            continue
        kept.append(u)
    units = _dedup_boxes(kept)
    statics = _dedup_boxes(statics)

    # --- 符号圆圈补检：有墨迹但未被任何单元命中的 8~36pt 圈 ---
    supplements = 0
    circles = (obstacles or {}).get("symbol_circles", []) or []
    for (cx, cy, r) in circles[:40]:
        clip = fitz.Rect(cx - r, cy - r, cx + r, cy + r) + (1.5, 1.5, -1.5, -1.5)
        if clip.is_empty or clip.width < 4:
            continue
        # 已有单元命中（中心在圈内）则跳过
        c_pt = fitz.Point(cx, cy)
        covered = any(r.contains(c_pt) for r in existing_rects)
        for u in units:
            px = u["px"]
            bx = (fitz.Rect(px) if isinstance(px, fitz.Rect) else
                  fitz.Rect(px[0] * scale, px[1] * scale, px[2] * scale, px[3] * scale))
            if bx.contains(c_pt):
                covered = True
                break
        if not covered:
            for s in statics:
                px = s["px"]
                bx = (fitz.Rect(px) if isinstance(px, fitz.Rect) else
                      fitz.Rect(px[0] * scale, px[1] * scale, px[2] * scale, px[3] * scale))
                if bx.contains(c_pt):
                    covered = True
                    break
        if covered:
            continue
        if not _circle_has_ink(img, cx / scale, cy / scale, r / scale):
            continue
        try:
            crop_png = _clip_crop_png(page, clip, SUPPLEMENT_DPI)
        except Exception:
            continue
        s = 72.0 / SUPPLEMENT_DPI
        crop_img = None
        try:
            import io as _io
            from PIL import Image as _Image
            crop_img = np.array(_Image.open(_io.BytesIO(crop_png)).convert('RGB'))
        except Exception:
            pass
        pad = 0
        if crop_img is not None and cv2 is not None:
            padded = cv2.copyMakeBorder(crop_img, 16, 16, 16, 16, cv2.BORDER_CONSTANT,
                                        value=(255, 255, 255))
            ok, buf = cv2.imencode('.png', padded)
            if ok:
                pad, crop_img, crop_png = 16, padded, buf.tobytes()
        found = _run_ocr_on_image(crop_png, crop_img, ocr_func, local_call)
        for (a0, b0, a1, b1, t, c) in found:
            t = str(t).strip()
            if not t:
                continue
            # 只保留落在圈裁片内的读数
            a0, b0, a1, b1 = (v - pad for v in (a0, b0, a1, b1))
            if a1 <= 2 or b1 <= 2:
                continue
            pt_box = fitz.Rect(clip.x0 + a0 * s, clip.y0 + b0 * s,
                               clip.x0 + min(a1 * s, clip.width),
                               clip.y0 + min(b1 * s, clip.height))
            if not pt_box.intersects(clip):
                continue
            pt_box &= clip
            entry = {"px": pt_box, "text": t, "conf": float(c),
                     "crop": True}
            if static_judge is not None and static_judge(t):
                statics.append(entry)
            else:
                units.append(entry)
            supplements += 1
    meta = {"dpi": dpi, "sliced": sliced, "supplements": supplements}
    return units, statics, meta


def _circle_has_ink(img, cx_px, cy_px, r_px):
    """圈内有无可观墨迹（防无意义补检调用）"""
    if np is None:
        return True
    h, w = img.shape[:2]
    x0, y0 = int(max(cx_px - r_px, 0)), int(max(cy_px - r_px, 0))
    x1, y1 = int(min(cx_px + r_px, w)), int(min(cy_px + r_px, h))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return False
    patch = img[y0:y1, x0:x1]
    med = np.median(patch.reshape(-1, 3), axis=0)
    diff = np.abs(patch.astype(np.int16) - med.astype(np.int16)).sum(axis=2)
    return bool((diff > 150).mean() > 0.005)


def normalize_ocr_units(units, scale):
    """把 detect 的 px 框转为与文字层同构的单元字典（pt 坐标）"""
    out = []
    for u in units:
        px = u["px"]
        if isinstance(px, fitz.Rect):
            rect = fitz.Rect(px)
            px_t = tuple(v / scale for v in px)
        else:
            rect = fitz.Rect(px[0] * scale, px[1] * scale, px[2] * scale, px[3] * scale)
            px_t = px
        out.append({"rect": rect, "text": u["text"], "px": px_t,
                    "line_h": max(rect.height, 1.0), "source": "ocr",
                    "dir": None, "color": None})
    return out


def normalize_static_boxes(statics, scale):
    out = []
    for s in statics:
        px = s["px"]
        if isinstance(px, fitz.Rect):
            rect = fitz.Rect(px)
        else:
            rect = fitz.Rect(px[0] * scale, px[1] * scale, px[2] * scale, px[3] * scale)
        out.append({"rect": rect, "text": s["text"]})
    return out


# ==================== 2. 邻近上下文与前景色 ====================
def attach_spatial_context(blocks):
    """为短标/圈内单字注入 2.8*line_h 范围内邻近文字上下文（block['context']）"""
    for i, blk in enumerate(blocks):
        line_h = max(blk.get("line_h", 8.0), 4.0)
        reach = 2.8 * line_h
        r = blk["rect"]
        near = []
        for j, other in enumerate(blocks):
            if j == i:
                continue
            ro = other["rect"]
            gap = max(r.x0 - ro.x1, ro.x0 - r.x1, r.y0 - ro.y1, ro.y0 - r.y1, 0.0)
            if gap <= reach:
                near.append((gap, j))
        near.sort()
        ctx = [blocks[j].get("text", "") for _g, j in near[:3] if blocks[j].get("text")]
        blk["context"] = " | ".join(ctx)[:200]
    return blocks


def extract_fg_color(img, rect_pt, zoom, default=(0.0, 0.0, 0.0)):
    """OCR 框前景色：与底色差异最大的像素簇中位色（0-1 RGB，兼顾深底浅字）"""
    if np is None:
        return default
    h, w = img.shape[:2]
    x0 = max(int(rect_pt.x0 * zoom), 0)
    y0 = max(int(rect_pt.y0 * zoom), 0)
    x1 = min(int(rect_pt.x1 * zoom) + 1, w)
    y1 = min(int(rect_pt.y1 * zoom) + 1, h)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return default
    patch = img[y0:y1, x0:x1].reshape(-1, 3).astype(np.int16)
    med = np.median(patch, axis=0)
    dist = np.abs(patch - med).sum(axis=1)
    fg = patch[dist > 150]
    if len(fg) < max(4, len(patch) * 0.01):
        return default
    m = np.median(fg, axis=0)
    return (float(m[0]) / 255.0, float(m[1]) / 255.0, float(m[2]) / 255.0)


# ==================== 3. 擦除避线 ====================
def shrink_erase_rect(rect, obstacles, protect=0.4):
    """SHX/OCR 擦除框内缩：避开 2pt 内相邻的水平/垂直框线与圆圈轮廓，
    并裁回跨过长结构线的少数毛刺边缘（<=25% 宽/高），防止按底色擦除时咬断框线或圆圈。"""
    r = fitz.Rect(rect)
    for (x0, y, x1) in obstacles.get("h_lines", []):
        if min(x1, r.x1) - max(x0, r.x0) > 1.0:
            if 0 <= r.y0 - y <= 2.0:
                r.y0 = max(r.y0, y + protect)
            if 0 <= y - r.y1 <= 2.0:
                r.y1 = min(r.y1, y - protect)
            # 跨过长水平结构线的毛刺边缘裁回保护距内
            if ((x1 - x0) >= max(20.0, r.width * 0.8)
                    and min(x1, r.x1) - max(x0, r.x0) >= 0.5 * max(r.width, 1.0)
                    and r.y0 < y < r.y1):
                top_p, bot_p = y - r.y0, r.y1 - y
                if bot_p <= 0.25 * r.height and top_p > bot_p:
                    r.y1 = max(r.y0 + 0.5, y - protect)
                elif top_p <= 0.25 * r.height and bot_p > top_p:
                    r.y0 = min(r.y1 - 0.5, y + protect)
    for (x, y0, y1) in obstacles.get("v_lines", []):
        if min(y1, r.y1) - max(y0, r.y0) > 1.0:
            if 0 <= r.x0 - x <= 2.0:
                r.x0 = max(r.x0, x + protect)
            if 0 <= x - r.x1 <= 2.0:
                r.x1 = min(r.x1, x - protect)
            # 跨过长垂直结构线的毛刺边缘裁回保护距内
            if ((y1 - y0) >= max(20.0, r.height * 0.8)
                    and min(y1, r.y1) - max(y0, r.y0) >= 0.5 * max(r.height, 1.0)
                    and r.x0 < x < r.x1):
                left_p, right_p = x - r.x0, r.x1 - x
                if right_p <= 0.25 * r.width and left_p > right_p:
                    r.x1 = max(r.x0 + 0.5, x - protect)
                elif left_p <= 0.25 * r.width and right_p > left_p:
                    r.x0 = min(r.x1 - 0.5, x + protect)
    for (cx, cy, rad) in obstacles.get("symbol_circles", []):
        rr = fitz.Rect(cx-rad-protect, cy-rad-protect, cx+rad+protect, cy+rad+protect)
        if not r.intersects(rr):
            continue
        if rr.contains(r):
            # Isolated text inside the circle: stay in its inscribed square.
            inner = (rad-protect) / 2**0.5
            r &= fitz.Rect(cx-inner, cy-inner, cx+inner, cy+inner)
        else:
            outside = [fitz.Rect(r.x0, r.y0, min(r.x1, rr.x0), r.y1),
                       fitz.Rect(max(r.x0, rr.x1), r.y0, r.x1, r.y1),
                       fitz.Rect(r.x0, r.y0, r.x1, min(r.y1, rr.y0)),
                       fitz.Rect(r.x0, max(r.y0, rr.y1), r.x1, r.y1)]
            r = max(outside, key=lambda part: part.get_area())
    return r


def _largest_free_subrect(safe, blockers, pad=1.2):
    """在 safe 内沿各碰撞障碍的四边切分，返回面积最大的无碰撞子矩形"""
    cands = [fitz.Rect(safe)]
    for b in blockers:
        next_cands = []
        for r in cands:
            if not r.intersects(b):
                next_cands.append(r)
                continue
            pieces = [
                fitz.Rect(r.x0, r.y0, min(r.x1, b.x0 - pad), r.y1),
                fitz.Rect(max(r.x0, b.x1 + pad), r.y0, r.x1, r.y1),
                fitz.Rect(r.x0, r.y0, r.x1, min(r.y1, b.y0 - pad)),
                fitz.Rect(r.x0, max(r.y0, b.y1 + pad), r.x1, r.y1),
            ]
            for pc in pieces:
                if pc.is_valid and not pc.is_empty and pc.width >= 6.0 and pc.height >= 4.0:
                    next_cands.append(pc)
        if not next_cands:
            return None
        # 仅保留前 16 个最大候选防止组合爆炸
        next_cands.sort(key=lambda rr: -rr.get_area())
        cands = next_cands[:16]
    return cands[0] if cands else None


# ==================== 4. 碰撞避让 ====================
def resolve_collisions_and_audit(plans, static_boxes, page_rect, fontfile=None):
    """最终排布框及静态框两两碰撞检测（交集 > 10% 小者面积），在 safe 余量内
    依次尝试：1) 小步微移；2) 沿障碍边界与四向大跨度平移；3) 剩余无碰安全子框内
    局部缩字折行重排。返回 (nudged, collisions)。
    审计以墨迹框（fit.ink_rect，纯内容尺寸）为准，渲染框的排版余量不计；
    plans[i]['fit'] 的 ink_rect / render_rect 会被就地同步更新。"""
    render_rects = []
    for p in plans:
        f = p.get("fit") or {}
        render_rects.append(fitz.Rect(f.get("render_rect") or p.get("base")))
    ink_rects = []
    for i, p in enumerate(plans):
        f = p.get("fit") or {}
        ir = f.get("ink_rect")
        ink_rects.append(fitz.Rect(ir) if ir is not None else fitz.Rect(render_rects[i]))
    statics = [fitz.Rect(s if isinstance(s, fitz.Rect) else s["rect"]) + (1, 1, -1, -1)
               for s in (static_boxes or [])]
    nudged = 0
    collisions = []

    def blockers_of(i, rect, skip=None):
        hits = []
        r = fitz.Rect(rect)
        ra = r.get_area()
        for k, other in enumerate(ink_rects):
            if k == i or (skip is not None and k in skip):
                continue
            ov = r & other
            if not ov.is_empty and ov.get_area() > 0.10 * min(ra, other.get_area()):
                hits.append(other)
        for s in statics:
            ov = r & s
            if not ov.is_empty and ov.get_area() > 0.10 * min(ra, s.get_area()):
                hits.append(s)
        return hits

    def hit(i, rect, skip=None):
        return bool(blockers_of(i, rect, skip=skip))

    def _in_safe(cand, safe):
        return (cand.x0 >= safe.x0 - 1 and cand.x1 <= safe.x1 + 1
                and cand.y0 >= safe.y0 - 1 and cand.y1 <= safe.y1 + 1)

    for i, p in enumerate(plans):
        f = p.get("fit") or {}
        rect = fitz.Rect(ink_rects[i])
        if rect.is_empty:
            continue
        obs_hits = blockers_of(i, rect)
        if not obs_hits:
            continue
        safe = fitz.Rect(p.get("safe") or rect)
        base = fitz.Rect(rect)
        best = None
        # Phase 1: 小步微移
        for dy in (0, -1, 1, -2, 2, -3, 3, -5, 5, -8, 8):
            for dx in (0, -1, 1, -2, 2, -4, 4):
                cand = fitz.Rect(base.x0 + dx, base.y0 + dy,
                                 base.x1 + dx, base.y1 + dy)
                if not _in_safe(cand, safe):
                    continue
                if not hit(i, cand, skip={i}):
                    best = cand
                    break
            if best is not None:
                break
        # Phase 2: 沿障碍边界与四向大跨度平移（按距 base 曼哈顿距离升序）
        if best is None:
            w, h = base.width, base.height
            cands = []
            pad = 1.5
            for b in obs_hits:
                # 四向贴障碍外缘
                cands.append(fitz.Rect(base.x0, b.y1 + pad, base.x1, b.y1 + pad + h))
                cands.append(fitz.Rect(base.x0, b.y0 - pad - h, base.x1, b.y0 - pad))
                cands.append(fitz.Rect(b.x1 + pad, base.y0, b.x1 + pad + w, base.y1))
                cands.append(fitz.Rect(b.x0 - pad - w, base.y0, b.x0 - pad, base.y1))
            # 四向大跨度采样
            step_x = max(w * 0.5, 12.0)
            step_y = max(h * 0.6, 8.0)
            for sgn in (1, -1):
                for k in range(1, 8):
                    dy = sgn * k * step_y
                    cands.append(fitz.Rect(base.x0, base.y0 + dy, base.x1, base.y1 + dy))
                    dx = sgn * k * step_x
                    cands.append(fitz.Rect(base.x0 + dx, base.y0, base.x1 + dx, base.y1))
            # 贴 safe 四角/四边
            cands.append(fitz.Rect(safe.x0, base.y0, safe.x0 + w, base.y1))
            cands.append(fitz.Rect(safe.x1 - w, base.y0, safe.x1, base.y1))
            cands.append(fitz.Rect(base.x0, safe.y0, base.x1, safe.y0 + h))
            cands.append(fitz.Rect(base.x0, safe.y1 - h, base.x1, safe.y1))
            valid = [c for c in cands if _in_safe(c, safe)]
            valid.sort(key=lambda c: abs(c.x0 - base.x0) + abs(c.y0 - base.y0))
            for cand in valid:
                if not hit(i, cand, skip={i}):
                    best = cand
                    break
        if best is not None:
            delta_x = best.x0 - base.x0
            delta_y = best.y0 - base.y0
            ink_rects[i] = fitz.Rect(best)  # 审计位置更新为错位后的墨迹框
            render_rects[i] = fitz.Rect(render_rects[i].x0 + delta_x,
                                        render_rects[i].y0 + delta_y,
                                        render_rects[i].x1 + delta_x,
                                        render_rects[i].y1 + delta_y)
            f["ink_rect"] = fitz.Rect(best)
            f["render_rect"] = render_rects[i]
            f["nudged"] = True
            nudged += 1
        else:
            # Phase 3: 平移无解时，将 safe 内所有相交障碍纳入切分，迭代寻找无碰安全子框并局部缩字折行重排
            dst = p.get("dst") or f.get("dst") or ""
            all_blockers = list(obs_hits)
            for k, other in enumerate(ink_rects):
                if k != i and safe.intersects(other) and other not in all_blockers:
                    all_blockers.append(other)
            for s in statics:
                if safe.intersects(s) and s not in all_blockers:
                    all_blockers.append(s)
            refit_ok = False
            if dst:
                try:
                    import cad_layout as _cl
                    for _round in range(3):
                        sub = _largest_free_subrect(safe, all_blockers)
                        if sub is None:
                            break
                        new_fit = _cl.fit_text_strict_in_safe(
                            dst, sub, f.get("size", 8.0), fontfile=fontfile,
                            align=p.get("align", "center"),
                            base_cx=(sub.x0 + sub.x1) / 2.0,
                            base_cy=(sub.y0 + sub.y1) / 2.0,
                            rot=p.get("rot", 0), circle=p.get("circle"),
                            anchor=sub)
                        new_ink = fitz.Rect(new_fit["ink_rect"])
                        new_hits = blockers_of(i, new_ink, skip={i})
                        if not new_hits:
                            new_fit["nudged"] = True
                            p["fit"] = new_fit
                            p["safe"] = sub
                            ink_rects[i] = new_ink
                            render_rects[i] = fitz.Rect(new_fit["render_rect"])
                            nudged += 1
                            refit_ok = True
                            break
                        added = False
                        for nh in new_hits:
                            if nh not in all_blockers:
                                all_blockers.append(nh)
                                added = True
                        if not added:
                            break
                except Exception:
                    pass
            if not refit_ok:
                collisions.append({
                    "text": dst[:24],
                    "rect": [round(v, 1) for v in ink_rects[i]],
                })
    return nudged, collisions


# ==================== 5. 极值定向凝练 ====================
def condense_overflow_items(items, provider, lang_name, translate_func):
    """对触底仍溢框的少数条目按真实可用宽度预算触发一次凝练重写。
    items: [{'idx', 'original', 'budget_w_pt', 'natural', 'kind'}]
    translate_func: cad_pdf_translator.translate_text_blocks（含补丁感知）。
    返回 {idx: condensed_text}。"""
    if not items or translate_func is None or provider is None:
        return {}
    text_map = {}
    meta = {}
    for it in items:
        idx = it["idx"]
        text_map[idx] = it["original"]
        # 可容纳字符预算：宽/(0.52em*字号)，CJK 按 0.95em 折半计
        per_char = 0.52 * max(it.get("natural", 8.0), 3.5)
        budget = max(int(it.get("budget_w_pt", 60.0) / max(per_char, 1.0)), 4)
        meta[idx] = {"kind": it.get("kind") or "table_cell",
                     "max_chars": min(budget, 40)}
    try:
        out_items, _usage = translate_func(text_map, provider, lang_name,
                                           block_meta=meta, prompt_style="condense")
    except Exception:
        return {}
    result = {}
    for it in out_items:
        try:
            iid = int(it.get("id", -1))
        except Exception:
            continue
        trans = str(it.get("translation", "")).strip()
        if iid in text_map and trans and trans != text_map[iid]:
            result[iid] = trans
    return result


# ==================== 6. HTMLBox 渲染 ====================
def build_block_html(dst, plan, color, rtl=False):
    """单块译文 HTML：统一 .cadt 工程样式 + 行 <br> 分隔 + RTL/紧凑字距档"""
    lines = plan.get("lines") or [dst]
    cls = "cadt"
    if rtl:
        cls += " rtl"
    if plan.get("ls"):
        cls += " tight"
    r = min(max(color[0], 0.0), 1.0) * 255
    g = min(max(color[1], 0.0), 1.0) * 255
    b = min(max(color[2], 0.0), 1.0) * 255
    ta = plan.get("text_align", "left")
    style = (f"font-size:{plan['size']:.2f}pt; line-height:{LINE_GAP_VAL};"
             f"text-align:{ta};color:rgb({r:.0f},{g:.0f},{b:.0f});")
    body = "<br>".join(_html.escape(ln) for ln in lines)
    return f'<div class="{cls}" style="{style}">{body}</div>'


LINE_GAP_VAL = 1.2


def render_block_htmlbox(page, bundle, dst, plan, color, rotate=0, rtl=False):
    """用统一字体包把译文写入 render_rect。返回 (spare_h, scale)。
    失败抛异常，由调用方走 insert_text 兜底。scale<1 表示 MuPDF 兜底微缩。"""
    css = bundle["css"] + (
        ".cadt{margin:0;padding:0;text-align:left;}" if ".cadt{" not in bundle["css"] else "")
    return page.insert_htmlbox(
        plan["render_rect"], build_block_html(dst, plan, color, rtl),
        css=css, archive=bundle["archive"], scale_low=0, rotate=rotate)


# ==================== 7. 交付质检报告 ====================
def build_qa_report(total_units, translated_count, overflow_items,
                    collision_count, min_font_items, untranslated_suspects,
                    peer_group_count=0, peer_nonuniform=0, nudged=0,
                    supplements=0):
    total = max(total_units, 0)
    pass_rate = translated_count / total if total else 1.0
    return {
        "total_units": total,
        "translated_count": translated_count,
        "pass_rate": pass_rate,
        "overflow_items": overflow_items,
        "collision_count": collision_count,
        "min_font_items": min_font_items,
        "untranslated_suspects": untranslated_suspects,
        "peer_groups": peer_group_count,
        "peer_nonuniform": peer_nonuniform,
        "nudged": nudged,
        "circle_supplements": supplements,
    }


def format_qa_summary(report):
    """把 qa_report 转成附在 summary 末尾的【交付质检】文本块"""
    if not report:
        return ""
    suspects = report.get("untranslated_suspects") or []
    suspect_txt = "、".join(str(s)[:18] for s in suspects[:5]) if suspects else "无"
    lines = [
        "",
        "【交付质检】",
        f"· 翻译覆盖率:     {report.get('translated_count', 0)}/{report.get('total_units', 0)} 处"
        f" ({report.get('pass_rate', 1.0) * 100:.1f}%)",
        f"· 越界/溢框:      {len(report.get('overflow_items', [])) or 0} 项"
        f" · 碰撞避让: {report.get('nudged', 0)} 处 · 残余碰撞: {report.get('collision_count', 0)} 处",
        f"· 触底小字(<4pt): {report.get('min_font_items', 0)} 项",
        f"· 疑似漏翻:       {len(suspects)} 项" + (f"（{suspect_txt}）" if suspects else ""),
    ]
    if report.get("peer_groups"):
        ok = "全部一致" if not report.get("peer_nonuniform") else f"{report['peer_nonuniform']} 组存在字号差"
        lines.append(f"· 同侪组统一:     {report['peer_groups']} 组，{ok}")
    if report.get("circle_supplements"):
        lines.append(f"· 圆圈补检:       {report['circle_supplements']} 处")
    return "\n".join(lines)
