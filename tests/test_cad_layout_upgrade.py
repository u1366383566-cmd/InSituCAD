# -*- coding: utf-8 -*-
"""CAD 图纸原位翻译「可交付级·高视觉一致性」升级回归测试。

覆盖（对应升级方案 Component 5）：
1. 无填充黑线框识别与画幅钳制（Notes 框零越界）；
2. 静态尺寸数字保护（61/14/825 不被译文遮挡）；
3. 同侪视觉组字号统一（对称重复标注/同列标签无大小跳跃）；
4. 字体统一与原前景色保留（无宋体/无衬线混拼，蓝色原文回填保色）；
5. 结构化合块与断点守卫（Notes 1~4 独立成段、BOM *2 条目独立、(D) 圆圈隔离）；
6. 局部 90° 旋转标注、矢量透明擦除保线、多语种（en/de/ru/ar RTL）渲染与碰撞避让；
7. 极值定向凝练重写；
8. 完整模拟 CAD 图纸端到端 Mock 回归（qa_report 断言）；
9. HTMLBox 字体流去重（garbage=4）：多块回填共用 1 份字体文件，渲染像素/文本零差异；
10. 首页预览图与落盘 PDF 首页渲染逐像素一致（单页不再空白、多页无乱码字形）。

纯排版与合块用例不依赖 rapidocr_onnxruntime（OCR 通道以 Mock 远程 OCR 替身运行）。
"""
import os
import re
import sys
import unicodedata
import tempfile
import unittest
from unittest.mock import patch

import fitz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cad_pdf_translator as translator
import cad_layout
import cad_fonts
import cad_qa

CJK_FONT = cad_fonts.find_font_for_lang('zh') or translator.get_font()

ZH_TRANS = {
    "1. This drawing shall not be modified\nwithout the project manager's approval.":
        "1. 未经项目经理许可，不得修改本图纸",
    "2. For factory production only.": "2. 仅供工厂生产使用。",
    "3. All dimensions are in millimeters.": "3. 所有尺寸均以毫米计。",
    "4. Copyright belongs to the company.": "4. 版权归本公司所有。",
    "Smoke detectors *2": "烟雾探测器 *2",
    "LED strip *4": "LED 灯带 *4",
    "Plywood panel *1": "胶合板 *1",
    "Project: Singapore Pod": "项目：新加坡舱",
    "Drafting Supervisor:": "制图主管：",
    "Reviewed by:": "审核人：",
    "Date:": "日期：",
    "Spring blackout curtain": "遮光弹簧帘",
    "Concealed silicone light strip": "隐藏式硅胶灯带",
    "Air inlet": "进风口",
    "Side panel": "侧板",
    "进": "In",
    "出": "Out",
    "Frame profile": "框架型材",
    "Long label needing condense rewrite here": "需要在宽度预算内凝练重写的超长标签译文示例",
}
CONDENSE_ZH = "凝练译"


def make_translate(extra=None, condense_map=None, long_map=None,
                   residual_map=None, repair_map=None, calls=None):
    def _normal(original, lang_name):
        t = None
        if extra:
            t = extra.get(original)
        if t is None and long_map:
            t = long_map.get(original)
        if t is None and lang_name not in ('简体中文', '繁体中文'):
            t = {'德语': 'Technischer Hinweis', '俄语': 'Примечание',
                 '阿拉伯语': 'ملاحظة'}.get(lang_name, 'Technical note')
        if t is None:
            t = ZH_TRANS.get(original)
        if t is None:
            t = ZH_TRANS.get(original.split('\n')[0], "中文译文")
        return t

    def fake_translate(text_map, provider, lang_name, batch_progress=None,
                       block_meta=None, prompt_style=None):
        if calls is not None:
            calls.append(prompt_style or 'normal')
        if prompt_style == 'condense' and condense_map:
            items = []
            for k, original in text_map.items():
                t = condense_map.get(original, CONDENSE_ZH)
                items.append({"id": k, "original": original, "translation": t,
                              "lang": "en"})
            return items, {"prompt_tokens": 1, "completion_tokens": 1}
        items = []
        for k, original in text_map.items():
            if prompt_style == 'repair':
                # 补译轮：模拟模型修复（可指定 repair_map 强制再次原样返回）
                t = (repair_map or {}).get(original)
                if t is None:
                    t = _normal(original, lang_name)
            else:
                # 首轮：residual_map 模拟模型把单字原样返回、不再翻译
                t = (residual_map or {}).get(original)
                if t is None:
                    t = _normal(original, lang_name)
            items.append({"id": k, "original": original, "translation": t,
                          "lang": "en"})
        return items, {"prompt_tokens": 10, "completion_tokens": 10}
    return fake_translate


def build_mock_drawing(path, tiny_cell=False):
    """与现网问题截图同构的模拟图纸：Notes 黑线框、BOM 表、图签栏、
    尺寸数字 61/14/825、引线标注、圆圈 (进)/(出)/(D)、彩字、竖排标注"""
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)
    page.draw_rect(fitz.Rect(40, 40, 600, 555), color=(0, 0, 0), width=0.8)
    # Notes 无填充黑线框
    page.draw_rect(fitz.Rect(620, 400, 832, 585), color=(0, 0, 0), width=0.8)
    notes = [
        "1. This drawing shall not be modified",
        "without the project manager's approval.",
        "2. For factory production only.",
        "3. All dimensions are in millimeters.",
        "4. Copyright belongs to the company.",
    ]
    for i, t in enumerate(notes):
        page.insert_text((626, 412 + i * 9), t, fontsize=6.5)
    # BOM 表（线栅格）
    for y in (240, 266, 292, 318):
        page.draw_line(fitz.Point(620, y), fitz.Point(832, y), color=(0, 0, 0), width=0.7)
    page.draw_line(fitz.Point(620, 240), fitz.Point(620, 318), color=(0, 0, 0), width=0.7)
    page.draw_line(fitz.Point(832, 240), fitz.Point(832, 318), color=(0, 0, 0), width=0.7)
    for i, t in enumerate(["Smoke detectors *2", "LED strip *4", "Plywood panel *1"]):
        page.insert_text((626, 258 + i * 26), t, fontsize=6.5)
    # 图签栏（每行一格，标签列）
    for y in (60, 86, 112, 138, 164):
        page.draw_line(fitz.Point(620, y), fitz.Point(832, y), color=(0, 0, 0), width=0.7)
    page.draw_line(fitz.Point(620, 60), fitz.Point(620, 164), color=(0, 0, 0), width=0.7)
    page.draw_line(fitz.Point(832, 60), fitz.Point(832, 164), color=(0, 0, 0), width=0.7)
    for i, t in enumerate(["Project: Singapore Pod", "Drafting Supervisor:",
                           "Reviewed by:", "Date:"]):
        page.insert_text((626, 80 + i * 26), t, fontsize=6.5)
    # 静态尺寸数字（不译、不可侵犯）
    page.insert_text((92, 98), "61", fontsize=6)
    page.insert_text((92, 110), "14", fontsize=6)
    page.insert_text((70, 520), "825", fontsize=6)
    # 引线标注（同文两处：一处开阔、一处窄格 → 同侪组统一字号）
    page.insert_text((70, 200), "Spring blackout curtain", fontsize=6.5)
    if tiny_cell:
        page.draw_rect(fitz.Rect(60, 226, 90, 240), color=(0, 0, 0), width=0.6)
    else:
        page.draw_rect(fitz.Rect(60, 226, 140, 240), color=(0, 0, 0), width=0.6)
    page.insert_text((63, 235), "Spring blackout curtain", fontsize=6.5)
    # 紧贴静态数字的标注
    page.insert_text((112, 98), "Concealed silicone light strip", fontsize=6)
    # 蓝色文字（前景色保真）
    page.insert_text((150, 400), "Air inlet", fontsize=7, color=(0.2, 0.4, 0.8))
    # 竖排标注（rotate=90 向上书写）
    page.insert_font(fontname="cjk", fontfile=CJK_FONT)
    page.insert_text((420, 300), "Side panel", fontsize=6.5, rotate=90)
    # 符号圆圈：进 / 出 / D
    page.draw_circle(fitz.Point(200, 500), 11, color=(0, 0, 0), width=0.7)
    page.insert_text((196, 503), "进", fontsize=7, fontname="cjk")
    page.draw_circle(fitz.Point(240, 500), 11, color=(0, 0, 0), width=0.7)
    page.insert_text((236, 503), "出", fontsize=7, fontname="cjk")
    page.draw_circle(fitz.Point(280, 500), 11, color=(0, 0, 0), width=0.7)
    page.insert_text((277, 503), "D", fontsize=7)
    doc.save(path)
    doc.close()


def run_pipeline(source, out, target='zh', extra=None, condense_map=None,
                 long_map=None, residual_map=None, repair_map=None, calls=None):
    with patch.object(translator, 'remote_ocr', return_value=[]), \
         patch.object(translator, 'translate_text_blocks',
                      side_effect=make_translate(extra, condense_map, long_map,
                                                 residual_map, repair_map,
                                                 calls)), \
         patch.object(translator, 'load_cache', return_value={}), \
         patch.object(translator, 'save_cache'), \
         patch.object(translator, 'bump_cache_counts'):
        return translator.process_pdf(source, out, target_lang=target,
                                      provider={'name': 'mock', 'vision_model': 'm'})


def collect_spans(page):
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            for sp in ln.get("spans", []):
                if sp["text"].strip():
                    out.append(sp)
    return out


class FontChainTest(unittest.TestCase):
    """跨平台统一工程字体链"""

    def test_all_languages_have_fonts(self):
        for lang in ["zh", "zh-TW", "en", "es", "fr", "de", "it", "ja", "ko",
                     "ru", "pt", "vi", "th", "ar", "id", "tr"]:
            p = cad_fonts.find_font_for_lang(lang)
            self.assertTrue(p is None or os.path.exists(p), lang)

    def test_arabic_bundle_declares_rtl(self):
        bundle = cad_fonts.build_html_font_bundle("ar")
        self.assertIsNotNone(bundle)
        self.assertIn("direction: rtl", bundle["css"])
        self.assertTrue(bundle["rtl"])

    def test_bundle_contains_font_faces(self):
        bundle = cad_fonts.build_html_font_bundle("zh")
        self.assertIsNotNone(bundle)
        self.assertIn("@font-face", bundle["css"])
        self.assertTrue(os.path.exists(bundle["primary"]))

    def test_looks_static_codes(self):
        for t in ("61", "14", "825", "964", "M5", "R1.5", "1:2"):
            self.assertTrue(cad_layout.looks_static(t), t)
        for t in ("Notes:", "air inlet", "剖面图"):
            self.assertFalse(cad_layout.looks_static(t), t)


class ObstacleExtractionTest(unittest.TestCase):
    """全量障碍探测：无填充黑线框 / 共线拼接 / 符号圆圈 / SHX 自锁过滤"""

    def _page(self):
        doc = fitz.open()
        page = doc.new_page(width=400, height=300)
        page.draw_rect(fitz.Rect(30, 30, 200, 120), color=(0, 0, 0), width=0.8)  # 无填充框
        page.draw_line(fitz.Point(220, 50), fitz.Point(300, 50))
        page.draw_line(fitz.Point(302, 50), fitz.Point(380, 50))  # 共线断线
        page.draw_line(fitz.Point(250, 60), fitz.Point(250, 200))
        page.draw_circle(fitz.Point(100, 200), 12, color=(0, 0, 0), width=0.7)
        # SHX 自有笔画：完全落入可译文本框内部的短横线
        page.draw_line(fitz.Point(40, 60), fitz.Point(70, 60), color=(0, 0, 0), width=0.4)
        return doc, page

    def test_stroked_rect_lines_and_circle_detected(self):
        doc, page = self._page()
        try:
            obs = cad_layout.extract_page_obstacles(page, static_boxes=[fitz.Rect(300, 260, 330, 270)])
            boxes = [r for r in obs["closed_rects"]
                     if abs(r.x0 - 30) < 1 and abs(r.y0 - 30) < 1]
            self.assertTrue(any(abs(r.width - 170) < 1.5 for r in boxes), obs["closed_rects"])
            merged = [s for s in obs["h_lines"] if abs(s[1] - 50) < 0.6]
            self.assertTrue(any(s[2] - s[0] > 150 for s in merged), obs["h_lines"])
            self.assertTrue(any(abs(s[0] - 250) < 0.6 for s in obs["v_lines"]))
            self.assertTrue(any(abs(r - 12) < 1.5 for (_x, _y, r) in obs["symbol_circles"]),
                            obs["symbol_circles"])
            self.assertEqual(len(obs["static_boxes"]), 1)
        finally:
            doc.close()

    def test_rect_outline_completes_mixed_grid(self):
        with fitz.open() as doc:
            p = doc.new_page(width=842, height=595)
            p.draw_rect((620, 60, 832, 164))
            for y in (86, 112, 138):
                p.draw_line((620, y), (832, y))
            obs = cad_layout.extract_page_obstacles(p)
            self.assertIn((832, 60, 164), obs['v_lines'])
            units = [dict(rect=fitz.Rect(626, y, 641.5, y + 9), text=t)
                     for y, t in ((90, 'Drafting Supervisor:'), (115, 'Reviewed by:'), (145, 'Date:'))]
            blocks = cad_layout.group_cad_units(units, obs)
            plans = cad_layout.solve_safe_zones(blocks, obs)
            self.assertEqual(plans[-1]['cell'], fitz.Rect(620, 138, 832, 164))
            self.assertEqual(cad_layout.build_peer_groups(blocks, plans), [[0, 1, 2]])

    def test_circle_graze_keeps_outside_body(self):
        for r in ((109, 97, 151, 103), (48, 97, 91, 103),
                  (97, 109, 103, 150), (97, 50, 103, 91)):
            result = cad_qa.shrink_erase_rect(r, {'symbol_circles': [(100, 100, 10)]})
            self.assertGreater(result.get_area(), .9 * fitz.Rect(r).get_area())
            self.assertFalse(result.intersects(fitz.Rect(90, 90, 110, 110)))

    def test_shx_strokes_inside_text_boxes_filtered(self):
        doc, page = self._page()
        try:
            tb = [fitz.Rect(36, 54, 110, 66)]
            obs = cad_layout.extract_page_obstacles(page, text_boxes=tb)
            for (x0, y, x1) in obs["h_lines"]:
                self.assertFalse(36 <= x0 and x1 <= 112 and abs(y - 60) < 1,
                                 "SHX 短笔画未被过滤: %s" % (obs["h_lines"],))
        finally:
            doc.close()


class GroupingTest(unittest.TestCase):
    """结构化合块与断点守卫"""

    def _unit(self, x0, y0, x1, y1, text, source="vector"):
        return {"rect": fitz.Rect(x0, y0, x1, y1), "text": text,
                "line_h": y1 - y0, "source": source}

    def test_notes_numbered_lines_stay_separate(self):
        units = [
            self._unit(626, 406, 826, 414, "1. This drawing shall not be modified"),
            self._unit(626, 415, 826, 423, "without the project manager's approval."),
            self._unit(626, 432, 826, 440, "2. For factory production only."),
            self._unit(626, 449, 826, 457, "3. All dimensions are in millimeters."),
            self._unit(626, 466, 826, 474, "4. Copyright belongs to the company."),
        ]
        blocks = cad_layout.group_cad_units(units, {"symbol_circles": [], "h_lines": []})
        texts = [b["text"] for b in blocks]
        self.assertEqual(len(blocks), 4, texts)
        self.assertIn("1. This drawing shall not be modified", texts[0])
        self.assertIn("without the project manager", texts[0])  # 续行合并

    def test_bom_qty_entries_stay_separate(self):
        units = [
            self._unit(626, 246, 780, 258, "Smoke detectors *2"),
            self._unit(626, 272, 780, 284, "LED strip *4"),
            self._unit(626, 298, 780, 310, "Plywood panel *1"),
        ]
        blocks = cad_layout.group_cad_units(units, {"symbol_circles": [], "h_lines": []})
        self.assertEqual(len(blocks), 3)

    def test_colon_label_breaks(self):
        units = [
            self._unit(626, 100, 700, 110, "Material:"),
            self._unit(626, 112, 800, 124, "Flame-retardant plywood panel"),
        ]
        blocks = cad_layout.group_cad_units(units, {"symbol_circles": [], "h_lines": []})
        self.assertEqual(len(blocks), 2)

    def test_circle_unit_isolated_from_neighbor(self):
        circles = [(280, 500, 11)]
        units = [
            {"rect": fitz.Rect(275, 496, 285, 506), "text": "D", "line_h": 10,
             "source": "ocr"},
            self._unit(300, 496, 360, 506, "剖面图"),
            self._unit(300, 508, 360, 518, "Section view"),
        ]
        blocks = cad_layout.group_cad_units(units, {"symbol_circles": circles,
                                                    "h_lines": []})
        kinds = [b["kind"] for b in blocks]
        self.assertIn("circle", kinds)
        circle_blocks = [b for b in blocks if b["kind"] == "circle"]
        self.assertEqual(circle_blocks[0]["text"], "D")
        # 邻块不与圈内编号合并
        self.assertTrue(all(b["kind"] != "circle" or len(b["units"]) == 1 for b in blocks))

    def test_continuation_lines_merge(self):
        units = [
            self._unit(70, 200, 220, 208, "75-thick reinforced panel, upper"),
            self._unit(70, 209, 240, 217, "part consists of two 9mm panels"),
        ]
        blocks = cad_layout.group_cad_units(units, {"symbol_circles": [], "h_lines": []})
        self.assertEqual(len(blocks), 1)
        self.assertIn("75-thick", blocks[0]["text"])


class SafeZoneTest(unittest.TestCase):
    """分区安全框：黑线框锁死、静态数字保护、开放标注延伸限幅"""

    def test_notes_block_locked_inside_stroked_box(self):
        blocks = [
            {"rect": fitz.Rect(626, 406, 826, 414), "units": [], "kind": "note_para",
             "line_h": 8},
        ]
        obstacles = {"closed_rects": [fitz.Rect(620, 400, 832, 585)],
                     "h_lines": [], "v_lines": [],
                     "symbol_circles": [], "graphic_obstacles": [],
                     "static_boxes": [], "page_rect": fitz.Rect(0, 0, 842, 595)}
        plans = cad_layout.solve_safe_zones(blocks, obstacles)
        safe = plans[0]["safe"]
        self.assertGreaterEqual(safe.x0, 620)
        self.assertLessEqual(safe.x1, 832)
        self.assertGreaterEqual(safe.y0, 400)
        self.assertLessEqual(safe.y1, 585)

    def test_open_callout_extension_capped(self):
        blocks = [
            {"rect": fitz.Rect(70, 194, 140, 200), "units": [], "kind": "label",
             "line_h": 6},
        ]
        obstacles = {"closed_rects": [], "h_lines": [], "v_lines": [],
                     "symbol_circles": [], "graphic_obstacles": [],
                     "static_boxes": [fitz.Rect(92, 92, 101, 98)],
                     "page_rect": fitz.Rect(0, 0, 842, 595)}
        plans = cad_layout.solve_safe_zones(blocks, obstacles)
        safe = plans[0]["safe"]
        # 每侧延伸均不超过 min(墙距-1, max(2.8w, w+140)) = 210pt 限幅
        cap = max(70.0 * 2.8, 70.0 + 140.0)
        self.assertLessEqual(safe.x1 - 140.0, cap + 1.0, "右侧延伸超限")
        self.assertLessEqual(70.0 - safe.x0, cap + 1.0, "左侧延伸超限")
        self.assertFalse(safe.contains(fitz.Rect(92, 92, 101, 98)),
                         "扩框不应吞掉远处的静态框")

    def test_large_and_obstructed_frames_are_not_cells(self):
        rect = fitz.Rect(22, 35, 50, 44)
        for frame, extra in [(fitz.Rect(10, 10, 390, 290), {}),
                             (fitz.Rect(10, 10, 150, 110), {'symbol_circles': [(100, 80, 6)]}),
                             (fitz.Rect(10, 10, 150, 110), {'graphic_obstacles': [fitz.Rect(70, 60, 95, 80)]}),
                             (fitz.Rect(10, 10, 150, 110), {'h_lines': [(60, 65, 120)]})]:
            obs = dict(closed_rects=[frame], page_rect=fitz.Rect(0, 0, 400, 300), **extra)
            blocks = cad_layout.group_cad_units([dict(text='Note', rect=rect)], obs)
            self.assertIsNone(cad_layout.solve_safe_zones(blocks, obs)[0]['cell'])

    def test_horizontal_anchor_ignores_closer_roof(self):
        obs = dict(h_lines=[(80, 38, 155)], v_lines=[(85, 30, 55)], page_rect=fitz.Rect(0, 0, 400, 300))
        rect = fitz.Rect(90, 40, 140, 49)
        blocks = cad_layout.group_cad_units([dict(text='Note', rect=rect)], obs)
        plan = cad_layout.solve_safe_zones(blocks, obs)[0]
        self.assertEqual(plan['align'], 'left')
        self.assertEqual(plan['safe'].x0, rect.x0)
        self.assertGreater(plan['safe'].x1, rect.x1+30)

    def test_fit_keeps_translation_inside_cell(self):
        safe = fitz.Rect(622.5, 401.5, 829.5, 583.5)
        plan = cad_layout.fit_text_plan(
            "1. 未经项目经理许可，不得修改本图纸", safe, 5.7,
            align="left", anchor=fitz.Rect(626, 406, 826, 423))
        rr = plan["render_rect"]
        self.assertTrue(safe.contains(fitz.Rect(rr.x0 + 0.5, rr.y0 + 0.5,
                                               rr.x1 - 0.5, rr.y1 - 0.5)),
                        rr)
        self.assertAlmostEqual(rr.x0, 626, delta=0.6)  # 左对齐锚定原 x0


class PeerGroupTest(unittest.TestCase):
    """同侪视觉组字号统一：窄格成员把整组拉齐，消除大小跳跃"""

    def test_large_group_preserves_safe_outlier_if_larger_size_overflows(self):
        block = {'units': [{'text': 'Repeated label'}]}
        plans = []
        for width, size in ((35, 4), (140, 8), (140, 8)):
            safe = fitz.Rect(0, 0, width, 10)
            dst = 'Repeated label'
            fit = cad_layout.fit_text_at_size(dst, safe, size)
            self.assertFalse(fit['overflow'])
            plans.append(dict(dst=dst, safe=safe, fit=fit))
        changed, groups = cad_layout.harmonize_peer_groups([block]*3, plans)
        self.assertEqual((changed, groups), (0, 1))
        self.assertEqual([p['fit']['size'] for p in plans], [4, 8, 8])

    def test_symmetric_repeats_get_uniform_size(self):
        base = {"kind": "label", "dir": None, "circle": None}
        units = [{"rect": fitz.Rect(0, 0, 1, 1), "text": "Spring blackout curtain"}]
        blocks = [
            dict(base, rect=fitz.Rect(70, 194, 140, 200),
                 units=[dict(units[0])]),
            dict(base, rect=fitz.Rect(63, 229, 88, 235),  # 窄格内
                 units=[dict(units[0])]),
        ]
        plans = [
            {"safe": fitz.Rect(41, 193, 315, 201), "align": "center", "rot": 0,
             "circle": None, "base": fitz.Rect(70, 194, 140, 200),
             "base_cx": 105.0, "base_cy": 197.0, "dst": "遮光弹簧帘"},
            {"safe": fitz.Rect(63.5, 228.5, 88.5, 237.5), "align": "center", "rot": 0,
             "circle": None, "base": fitz.Rect(63, 229, 88, 235),
             "base_cx": 75.5, "base_cy": 232.0, "dst": "遮光弹簧帘"},
        ]
        for p in plans:
            p["fit"] = cad_layout.fit_text_plan(p["dst"], p["safe"], 5.7,
                                                align=p["align"],
                                                base_cx=p["base_cx"],
                                                base_cy=p["base_cy"])
        # 窄格成员适度缩字（仍在同侪正常带内），开阔成员原字号 → 初始不一致
        self.assertNotEqual(round(plans[0]["fit"]["size"], 2),
                            round(plans[1]["fit"]["size"], 2))
        changed, groups = cad_layout.harmonize_peer_groups(blocks, plans)
        self.assertGreaterEqual(groups, 1)
        sizes = {round(p["fit"]["size"], 2) for p in plans}
        self.assertEqual(len(sizes), 1, f"同侪组字号不统一: {sizes}")
        self.assertGreater(changed, 0)


class EndToEndMockDrawingTest(unittest.TestCase):
    """完整模拟 CAD 图纸端到端 Mock 回归（零溢框 / 零压字 / 同侪一致 / 保色保线）"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='cadup-')
        src = os.path.join(cls.tmp.name, 'drawing.pdf')
        build_mock_drawing(src)
        out = os.path.join(cls.tmp.name, 'out_zh.pdf')
        cls.result = run_pipeline(src, out, target='zh')
        cls.out = out
        cls.doc = fitz.open(out)
        cls.page = cls.doc[0]
        cls.spans = collect_spans(cls.page)

    @classmethod
    def tearDownClass(cls):
        cls.doc.close()
        cls.tmp.cleanup()

    def _spans_with_text(self, t):
        return [s for s in self.spans if t in s["text"]]

    def test_success_and_qa_report(self):
        self.assertTrue(self.result["success"])
        qa = self.result.get("qa_report")
        self.assertIsNotNone(qa)
        self.assertEqual(qa["pass_rate"], 1.0)
        self.assertEqual(len(qa["overflow_items"]), 0)
        self.assertEqual(qa["collision_count"], 0)
        self.assertEqual(len(qa["untranslated_suspects"]), 0)
        self.assertIn("【交付质检】", self.result["summary"])

    def test_translations_present(self):
        for t in ("烟雾探测器", "制图主管", "遮光弹簧帘", "进风口", "侧板",
                  "未经项目经理许可", "In", "Out"):
            self.assertTrue(self._spans_with_text(t), t)

    def test_notes_text_stays_inside_unfilled_box(self):
        notes_rect = fitz.Rect(620, 400, 832, 585)
        for s in self._spans_with_text("未经项目经理") + \
                 self._spans_with_text("仅供工厂生产") + \
                 self._spans_with_text("毫米") + self._spans_with_text("版权"):
            r = fitz.Rect(s["bbox"])
            self.assertTrue(notes_rect.contains(r + (-0.5, -0.5, 0.5, 0.5)),
                            f"Notes 译文越界 {s['text']} @ {s['bbox']}")

    def test_static_dimension_numbers_not_covered(self):
        statics = [fitz.Rect(92, 92, 102, 98.5), fitz.Rect(92, 104, 102, 110.5),
                   fitz.Rect(70, 514, 86, 520.5)]
        for s in self.spans:
            if not any('\u4e00' <= ch <= '\u9fff' for ch in s["text"]):
                continue
            r = fitz.Rect(s["bbox"])
            for st in statics:
                inter = r & (st + (0.5, 0.5, -0.5, -0.5))
                self.assertTrue(inter.is_empty,
                                f"译文压住尺寸数字: {s['text']} @ {s['bbox']} vs {st}")

    def test_font_consistency_no_mixed_serif(self):
        zh_spans = [s for s in self.spans
                    if any('\u4e00' <= ch <= '\u9fff' for ch in s["text"])]
        self.assertTrue(zh_spans)
        fonts = {s["font"] for s in zh_spans}
        self.assertNotIn("SimSun", fonts)
        self.assertTrue(all("SimHei" in f or "simhei" in f.lower() or "CJK" in f
                            for f in fonts), fonts)

    def test_foreground_color_preserved(self):
        spans = self._spans_with_text("进风口")
        self.assertTrue(spans)
        self.assertEqual(spans[0]["color"] & 0xFFFFFF, 0x3366CC,
                         f"蓝色原文未保色: {hex(spans[0]['color'])}")

    def test_circle_chars_centered_and_translated(self):
        for name, cx in (("In", 200), ("Out", 240)):
            spans = self._spans_with_text(name)
            self.assertTrue(spans, name)
            r = fitz.Rect(spans[0]["bbox"])
            ccx = (r.x0 + r.x1) / 2
            self.assertAlmostEqual(ccx, cx, delta=4.0, msg=name)
            self.assertAlmostEqual((r.y0 + r.y1) / 2, 500, delta=4.0, msg=name)
        # (D) 圆圈为静态代号：圈内除原 D 外不应出现新译文
        circle_d = fitz.Rect(269, 489, 291, 511)
        for s in self.spans:
            r = fitz.Rect(s["bbox"])
            if circle_d.contains(r):
                self.assertIn("D", s["text"], f"(D) 圈内被塞入译文 {s['text']}")

    def test_peer_group_sizes_uniform_in_rendered_output(self):
        s1 = self._spans_with_text("遮光弹簧帘")
        self.assertEqual(len(s1), 2)
        self.assertAlmostEqual(s1[0]["size"], s1[1]["size"], delta=0.05,
                               msg="对称重复标注字号不一致")

    def test_date_and_other_title_rows_keep_one_font(self):
        spans = [self._spans_with_text(t)[0] for t in ('日期', '制图主管', '审核人')]
        self.assertLess(max(s['size'] for s in spans) - min(s['size'] for s in spans), .05)
        self.assertTrue(fitz.Rect(620, 138, 832, 164).contains(fitz.Rect(spans[0]['bbox'])))
        self.assertAlmostEqual(spans[0]['bbox'][0], spans[1]['bbox'][0], delta=.1)

    def test_shrunk_notes_keep_equal_gaps(self):
        boxes = [fitz.Rect(self._spans_with_text(t)[0]['bbox']) for t in
                 ('未经项目经理', '仅供工厂生产', '毫米', '版权')]
        gaps = [b.y0-a.y1 for a, b in zip(boxes, boxes[1:])]
        self.assertGreater(min(gaps), 0)
        self.assertLess(max(gaps)-min(gaps), .15)

    def test_vertical_label_rendered_rotated(self):
        spans = self._spans_with_text("侧板")
        self.assertTrue(spans)
        r = fitz.Rect(spans[0]["bbox"])
        self.assertGreater(r.height, r.width, "竖排标注未按 90° 渲染")

    def test_frame_line_preserved_after_redaction(self):
        pix = self.page.get_pixmap(matrix=fitz.Matrix(3, 3), alpha=False)
        img = __import__('numpy').frombuffer(pix.samples, __import__('numpy').uint8) \
            .reshape(pix.height, pix.width, pix.n)[:, :, :3]
        # 主视图框左边线 x=40、Notes 框边线 x=620 处仍应为黑线
        for x, y in ((40.3, 300), (620.3, 500)):
            px = img[int(y * 3), int(x * 3)]
            self.assertLess(int(px.mean()), 120, f"框线在 ({x},{y}) 处被擦断")

    def test_original_english_removed(self):
        self.assertFalse(self._spans_with_text("Smoke detectors"),
                         "原英文未被擦除")


class ResidualHanRepairTest(unittest.TestCase):
    """圈内单字首轮漏译（模型原样返回）时的残留汉字补译回归：
    非中文/日文目标下强制重译；重译仍不达标时孤立单字按工程用词兜底。"""

    def _run(self, repair_map=None, calls=None):
        tmp = tempfile.TemporaryDirectory(prefix='cadrepair-')
        try:
            src = os.path.join(tmp.name, 'drawing.pdf')
            build_mock_drawing(src)
            out = os.path.join(tmp.name, 'out.pdf')
            res = run_pipeline(src, out, target='en',
                               residual_map={'进': '进', '出': '出'},
                               repair_map=repair_map, calls=calls)
            self.assertTrue(res.get('success'), res.get('error'))
            doc = fitz.open(out)
            try:
                spans = collect_spans(doc[0])
            finally:
                doc.close()
            return res, spans
        finally:
            tmp.cleanup()

    def test_residual_han_repaired_by_model(self):
        calls = []
        res, spans = self._run(repair_map={'进': 'Enter', '出': 'Exit'},
                               calls=calls)
        texts = "".join(s['text'] for s in spans)
        self.assertNotIn('出', texts)
        self.assertNotIn('进', texts)
        self.assertIn('Exit', texts)
        self.assertIn('Enter', texts)
        self.assertIn('repair', calls)
        qa = res['qa_report']
        self.assertEqual(qa['pass_rate'], 1.0, qa['untranslated_suspects'])
        self.assertFalse(qa['untranslated_suspects'])

    def test_residual_han_falls_back_to_engineering_terms(self):
        calls = []
        # 补译轮仍原样返回汉字 → 孤立单字按工程用词兜底
        res, spans = self._run(repair_map={'进': '进', '出': '出'}, calls=calls)
        texts = "".join(s['text'] for s in spans)
        self.assertNotIn('出', texts)
        self.assertNotIn('进', texts)
        self.assertIn('Out', texts)
        self.assertIn('Enter', texts)
        self.assertIn('repair', calls)
        self.assertFalse(res['qa_report']['untranslated_suspects'])

    def test_repair_covers_ocr_blocks_and_skips_han_targets(self):
        """OCR 路径（SHX/圈内单字）翻译缺失同样纳入补译；中日目标不补译"""
        blocks = [{'units': [{'text': '出'}], 'source': 'ocr',
                   'kind': 'circle', 'context': 'Air Outlet'}]
        vlm_results = {}
        calls = []
        with patch.object(translator, 'translate_text_blocks',
                          side_effect=make_translate(repair_map={'出': 'Out'},
                                                     calls=calls)):
            fixed, usage = translator.repair_residual_han(
                blocks, vlm_results, {'name': 'mock'}, '英语', 'en')
        self.assertEqual(fixed, 1)
        self.assertEqual(vlm_results[0][1], 'Out')
        self.assertEqual(calls, ['repair'])
        self.assertEqual(usage['prompt_tokens'], 10)

        vlm_results = {}
        fixed, usage = translator.repair_residual_han(
            blocks, vlm_results, {'name': 'mock'}, '简体中文', 'zh')
        self.assertEqual((fixed, usage), (0, None))
        self.assertEqual(vlm_results, {})


class MultiLanguageTest(unittest.TestCase):
    """多语种端到端：en/de/ru/ar(RTL)"""

    def _run_lang(self, target, trans_map, expect_substrings):
        tmp = tempfile.TemporaryDirectory(prefix='cadlang-')
        try:
            src = os.path.join(tmp.name, 'drawing.pdf')
            build_mock_drawing(src)
            out = os.path.join(tmp.name, 'out.pdf')
            res = run_pipeline(src, out, target=target, extra=trans_map)
            self.assertTrue(res.get('success'), res.get('error'))
            qa = res.get('qa_report') or {}
            self.assertEqual(qa.get('pass_rate'), 1.0,
                             f"{target}: {qa.get('untranslated_suspects')}")
            doc = fitz.open(out)
            try:
                spans = collect_spans(doc[0])
                texts = "".join(s["text"] for s in spans)
                for sub in expect_substrings:
                    self.assertTrue(self._contains(sub, spans, texts),
                                    f"{target}: 未找到 {sub}")
            finally:
                doc.close()
            return qa, spans
        finally:
            tmp.cleanup()

    @staticmethod
    def _contains(sub, spans, texts):
        # RTL 经 HarfBuzz 整形后按 presentation forms 提取，NFKC 归一后匹配
        norm = unicodedata.normalize('NFKC', texts)
        if sub in norm:
            return True
        # RTL 呈现形（HarfBuzz 整形后按 presentation forms 提取）逐字匹配
        arabic = [ch for ch in sub if '\u0600' <= ch <= '\u06ff']
        return bool(arabic) and all(ch in norm for ch in arabic)

    def test_german(self):
        qa, spans = self._run_lang('de', {
            "Spring blackout curtain": "Verdunkelungsvorhang mit Feder",
            "Air inlet": "Lufteinlass", "进": "Ein", "出": "Aus",
            "Date:": "Datum:",
        }, ["Verdunkelungsvorhang", "Lufteinlass", "Ein", "Aus"])
        self.assertFalse(any('Verdunkelungsvorhang' in x['text'] for x in qa['overflow_items']), qa)
        labels = [s for s in spans if 'Verdunkelungsvorhang' in s['text']]
        self.assertEqual(len(labels), 2)  # neither instance silently condensed away
        self.assertAlmostEqual(labels[0]['size'], labels[1]['size'], delta=.05)
        narrow = max(labels, key=lambda s: s['bbox'][1])
        self.assertTrue(fitz.Rect(60, 226, 140, 240).contains(fitz.Rect(narrow['bbox'])))

    def test_japanese_kanji_not_flagged_as_source_text(self):
        qa, _ = self._run_lang('ja', {'Air inlet': '空気取入口'}, ['空気取入口'])
        self.assertFalse(qa['untranslated_suspects'])
        self.assertEqual(qa['pass_rate'], 1.0)

    def test_russian(self):
        self._run_lang('ru', {
            "Spring blackout curtain": "Светонепроницаемая штора",
            "Air inlet": "Воздухозаборник",
            "Date:": "Дата:",
        }, ["Светонепроницаемая", "Воздухозаборник"])

    def test_arabic_rtl(self):
        bundle = cad_fonts.build_html_font_bundle('ar')
        self.assertIn('direction: rtl', bundle['css'])
        self._run_lang('ar', {
            "Spring blackout curtain": "ستارة حجب الضوء",
            "Air inlet": "مدخل الهواء",
        }, ["ستارة", "مدخل"])


# Mixed rectangle + line export, identical geometry in upright view at every /Rotate.
NOTE_SRC = ['1. 工程图纸不得擅自修改', '必须取得项目经理书面许可。', '2. 生产前仔细核对所有现场尺寸。',
            '3. 本图所示尺寸均采用毫米。', '4. 图纸版权归本公司所有。']
BOM_SRC = ['折叠桌板', '插座*2', '硅胶灯带', '折叠镜*2']
NOTE_DST = {
    'en': ['1. Do not change the approved engineering drawing without written permission from the project manager.',
           '2. Check all dimensions on site before production.', '3. All dimensions are in millimeters.', '4. The company owns the copyright.'],
    'de': ['1. Technische Änderungen an dieser Zeichnung sind nur mit schriftlicher Genehmigung der Projektleitung zulässig.',
           '2. Vor der Fertigung alle Maße vor Ort prüfen.', '3. Alle Maße sind in Millimetern.', '4. Das Urheberrecht liegt beim Unternehmen.'],
    'ru': ['1. Изменять этот рабочий чертеж можно только с письменного разрешения руководителя проекта.',
           '2. Проверить все размеры на месте до начала работ.', '3. Все размеры указаны в миллиметрах.', '4. Авторские права принадлежат компании.'],
}
BOM_DST = {'en': ['Folding table', 'Sockets *2', 'LED strip', 'Mirrors *2'],
           'de': ['Klapptisch', 'Steckdosen *2', 'Lichtband', 'Spiegel *2'],
           'ru': ['Стол', 'Розетки *2', 'Лента', 'Зеркала *2']}


def build_mixed_drawing(path, rotation):
    with fitz.open() as doc:
        w, h = (320, 480) if rotation in (90, 270) else (480, 320)
        page = doc.new_page(width=w, height=h)
        page.set_rotation(rotation)
        m = page.derotation_matrix
        page.set_rotation(0)
        page.insert_font(fontname='source', fontfile=CJK_FONT)
        page.draw_rect(fitz.Rect(10, 10, 470, 310) * m)
        page.draw_rect(fitz.Rect(285, 30, 430, 290) * m)
        page.draw_line(fitz.Point(285, 126) * m, fitz.Point(430, 126) * m)
        for text, y in zip(BOM_SRC + NOTE_SRC, [44, 54, 64, 74, 140, 150, 160, 170, 180]):
            page.insert_text(fitz.Point(291, y) * m, text, fontname='source', fontsize=8, rotate=rotation)
        page.set_rotation(rotation)
        doc.save(path)


class ExpansionAndRotationTest(unittest.TestCase):
    def check_render(self, root, lang, rot):
        src = os.path.join(root, f'source_{rot}.pdf')
        out = os.path.join(root, f'out_{lang}_{rot}.pdf')
        build_mixed_drawing(src, rot)
        with fitz.open(src) as d:
            units, _ = translator.extract_text_lines(d[0])
            self.assertEqual(len(units), 9)
            if rot == 270:
                self.assertEqual(units[0]['dir'], (0, 1))
        mapping = dict(zip(['\n'.join(NOTE_SRC[:2]), *NOTE_SRC[2:]], NOTE_DST[lang]))
        mapping.update(zip(BOM_SRC, BOM_DST[lang]))
        report = run_pipeline(src, out, target=lang, extra=mapping)['qa_report']
        self.assertEqual(report['pass_rate'], 1, report)
        self.assertEqual(report['collision_count'], 0, report)
        self.assertFalse(report['overflow_items'], report)
        self.assertEqual(report['peer_nonuniform'], 0, report)
        notes, items = [], []
        with fitz.open(out) as doc:
            p = doc[0]
            self.assertEqual(p.rotation, rot)
            self.assertNotRegex(p.get_text(), r'[一-鿿]')
            for b in p.get_text('dict')['blocks']:
                for ln in b.get('lines', []):
                    d = fitz.Point(ln['dir']) * p.rotation_matrix - fitz.Point(0, 0) * p.rotation_matrix
                    self.assertAlmostEqual(d.x, 1, places=4)
                    self.assertAlmostEqual(d.y, 0, places=4)
                    r = fitz.Rect(ln['bbox']) * p.rotation_matrix
                    text = ' '.join(''.join(s['text'] for s in ln['spans']).split())
                    if r.y0 >= 126:
                        self.assertTrue(fitz.Rect(285, 126, 430, 290).contains(r), (text, r))
                        self.assertAlmostEqual(r.x0, 291, delta=1.1)  # 1pt HTML body margin
                        if notes:
                            self.assertAlmostEqual(r.x0, notes[0][2].x0, delta=.05)
                        notes.append((r.y0, text, r, ln['spans'][0]['size'], ln['spans'][0]['font']))
                    else:
                        items.append((r.y0, text))
            self.assertEqual([t for _, t in sorted(items)], BOM_DST[lang])
        paras = []
        for y, text, r, size, font in sorted(notes):
            if text[:2] == f'{len(paras)+1}.':
                paras.append([])
            self.assertTrue(paras, text)
            paras[-1].append((text, r))
        self.assertEqual([' '.join(t for t, _ in para) for para in paras], NOTE_DST[lang])
        self.assertGreaterEqual(len(paras[0]), 3)
        gaps = [b[0][1].y0-a[-1][1].y1 for a, b in zip(paras, paras[1:])]
        self.assertGreater(min(gaps), 0)
        self.assertLess(max(gaps)-min(gaps), .15)
        print('RENDER', lang, rot, 'qa=', report, 'notes_y=', [round(p[0][1].y0, 2) for p in paras],
              'max_x=', round(max(n[2].x1 for n in notes), 2), 'gaps=', [round(g, 2) for g in gaps],
              'sizes_fonts=', sorted({(round(n[3], 2), n[4]) for n in notes}))
        return [tuple(n[2]) for n in sorted(notes)]

    def test_expansion_all_languages_and_rotated_equivalence(self):
        with tempfile.TemporaryDirectory() as tmp:
            en = self.check_render(tmp, 'en', 0)
            for rot in (270, 90, 180):
                rotated = self.check_render(tmp, 'en', rot)
                self.assertEqual(len(en), len(rotated))
                for a, b in zip(en, rotated):
                    for x, y in zip(a, b):
                        self.assertAlmostEqual(x, y, delta=.05)
            for lang in ('de', 'ru'):
                self.check_render(tmp, lang, 0)


class QAAccountingTest(unittest.TestCase):
    def test_final_render_quality_after_condensing(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = (os.path.join(tmp, n) for n in ('source.pdf', 'out.pdf'))
            build_mixed_drawing(src, 0)
            original_render = cad_qa.render_block_htmlbox
            def render(page, bundle, dst, fit, *args, **kwargs):
                if dst == 'Residual 中文':
                    # Emulate a narrower htmlbox: MuPDF actually scales this block.
                    fit = dict(fit, render_rect=fitz.Rect(fit['render_rect']))
                    fit['render_rect'].y1 = fit['render_rect'].y0 + 6
                return original_render(page, bundle, dst, fit, *args, **kwargs)
            with patch.object(cad_qa, 'render_block_htmlbox', side_effect=render):
                qa = run_pipeline(src, out, 'en', extra={BOM_SRC[0]: 'W' * 350},
                                  condense_map={BOM_SRC[0]: 'Residual 中文'})['qa_report']
            self.assertEqual(qa['untranslated_suspects'], [BOM_SRC[0]])
            self.assertEqual(qa['translated_count'], 8)
            self.assertLess(qa['pass_rate'], 1)
            self.assertEqual(qa['peer_nonuniform'], 1)

    def test_supplement_crop_and_ocr_obstacle_refresh(self):
        import cv2
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            src, out = (os.path.join(tmp, n) for n in ('ocr.pdf', 'out.pdf'))
            with fitz.open() as d:
                p = d.new_page(width=220, height=120)
                p.draw_rect((15, 20, 19, 24))  # SHX stroke inside the OCR box
                p.draw_circle((130, 70), 10)
                p.draw_line((127, 70), (133, 70))
                d.save(src)
            def remote(data, _url):
                img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                if img.shape[1] > 200:
                    return [tuple(v*280/72 for v in r)+(t, .99) for r, t in
                            [((9, 14, 32, 30), '风口'), ((50, 20, 65, 30), '825')]]
                self.assertTrue(np.all(img[:16] == 255))
                h, w = img.shape[:2]
                return [(w/2-12, h/2-15, w/2+12, h/2+15, '进', .95)]
            def vision(grid, provider, lang, hints, **kw):
                return ([dict(id=i, original=t, translation={'风口':'Vent', '进':'In'}[t])
                         for i, t in hints.items()], {})
            with patch.object(translator, 'remote_ocr', side_effect=remote), \
                 patch.object(translator, 'vision_read_translate', side_effect=vision), \
                 patch.object(cad_layout, 'group_cad_units', wraps=cad_layout.group_cad_units) as group, \
                 patch.object(translator, 'load_cache', return_value={}), \
                 patch.object(translator, 'save_cache'), patch.object(translator, 'bump_cache_counts'):
                qa = translator.process_pdf(src, out, target_lang='en', provider={'name':'mock'})['qa_report']
            units, obs = group.call_args.args
            self.assertEqual(len(units), 2)
            self.assertEqual(qa['circle_supplements'], 1)
            self.assertEqual(qa['pass_rate'], 1)
            self.assertEqual(obs['static_boxes'], [fitz.Rect(50, 20, 65, 30)])
            self.assertNotIn(fitz.Rect(15, 20, 19, 24), obs['closed_rects'])
            with fitz.open(out) as d:
                self.assertTrue(d[0].search_for('In'))


class CondenseRewriteTest(unittest.TestCase):
    """极值定向凝练：触底仍溢框的条目按宽度预算重写一次"""

    def test_overflow_triggers_condense(self):
        tmp = tempfile.TemporaryDirectory(prefix='cadcond-')
        try:
            src = os.path.join(tmp.name, 'tiny.pdf')
            doc = fitz.open()
            page = doc.new_page(width=300, height=200)
            # 窄格（40x22）：译文触底 3.5pt 仍放不下 → 触发凝练重写
            page.draw_rect(fitz.Rect(60, 60, 100, 82), color=(0, 0, 0), width=0.7)
            page.insert_text((63, 70), "Rewrite me", fontsize=6)
            # 页面填充文字量（≥60 有效字符），远离窄格
            page.insert_text((130, 100),
                             "NOTE verify all reference dimensions and "
                             "tolerances before assembly", fontsize=6)
            doc.save(src)
            doc.close()
            out = os.path.join(tmp.name, 'out.pdf')
            long_zh = ("这是一个非常长的中文翻译用于测试当原始译文在最小安全字号下"
                       "仍然无法完全放入目标安全区域时会自动触发定向凝练重写机制")
            condense_map = {"Rewrite me": CONDENSE_ZH}
            long_map = {"Rewrite me": long_zh}
            res = run_pipeline(src, out, target='zh', condense_map=condense_map,
                               long_map=long_map)
            self.assertTrue(res['success'])
            doc2 = fitz.open(out)
            try:
                texts = "".join(s["text"] for s in collect_spans(doc2[0]))
                self.assertIn(CONDENSE_ZH, texts, "凝练重写未生效")
                self.assertNotIn(long_zh[:8], texts, "触底溢框译文未被凝练替换")
            finally:
                doc2.close()
        finally:
            tmp.cleanup()


class CollisionAvoidanceTest(unittest.TestCase):
    """碰撞避让：墨迹框互撞时在 safe 余量内错位，渲染框同步平移"""

    def _plan(self, dst, safe, ink, render):
        return {"dst": dst, "safe": fitz.Rect(safe),
                "fit": {"render_rect": fitz.Rect(render),
                        "ink_rect": fitz.Rect(ink)}}

    def test_overlapping_inks_get_nudged_apart(self):
        plans = [
            self._plan("框架型材截面", (40, 50, 300, 90),
                       (50, 56, 148, 63), (50, 55, 152, 65)),
            self._plan("框架型材装配", (40, 50, 300, 100),
                       (60, 61, 168, 68), (58, 60, 172, 70)),
        ]
        nudged, collisions = cad_qa.resolve_collisions_and_audit(
            plans, [], fitz.Rect(0, 0, 400, 200))
        self.assertEqual(len(collisions), 0, collisions)
        self.assertEqual(nudged, 1)
        i0 = fitz.Rect(plans[0]["fit"]["ink_rect"])
        i1 = fitz.Rect(plans[1]["fit"]["ink_rect"])
        self.assertTrue((i0 & i1).is_empty, f"避让后仍重叠: {i0} vs {i1}")
        # 渲染框随墨迹框同步平移，保持相对排版余量（中心近似重合）
        r1 = fitz.Rect(plans[1]["fit"]["render_rect"])
        self.assertAlmostEqual((r1.y0 + r1.height / 2.0)
                               - (i1.y0 + i1.height / 2.0), 0.0, delta=2.5)
        # 错位保持在 safe 余量内
        safe1 = fitz.Rect(plans[1]["safe"])
        self.assertGreaterEqual(i1.y0, safe1.y0 - 1)
        self.assertLessEqual(i1.y1, safe1.y1 + 1)

    def test_translation_over_static_box_is_pushed_away(self):
        plans = [
            self._plan("尺寸标注说明", (150, 85, 320, 105),
                       (155, 90, 260, 97), (153, 88, 262, 99)),
        ]
        statics = [fitz.Rect(160, 92, 175, 98)]  # 墨迹带内的尺寸数字
        nudged, collisions = cad_qa.resolve_collisions_and_audit(
            plans, statics, fitz.Rect(0, 0, 400, 200))
        self.assertEqual(nudged, 1, "压住静态数字的译文未被错位")
        ink = fitz.Rect(plans[0]["fit"]["ink_rect"])
        ov = ink & (statics[0] + (1, 1, -1, -1))
        self.assertTrue(ov.is_empty or ov.get_area() <= 0.10 * 7.0 * 9.0,
                        f"译文墨迹仍压住静态数字: {ink}")

    def test_adjacent_callouts_do_not_overlap_e2e(self):
        tmp = tempfile.TemporaryDirectory(prefix='cadcol-')
        try:
            src = os.path.join(tmp.name, 'crowd.pdf')
            doc = fitz.open()
            page = doc.new_page(width=400, height=200)
            page.insert_text((40, 60), "Frame profile section annotation drawing",
                             fontsize=7)
            page.insert_text((40, 78), "Frame profile assembly exploded detail",
                             fontsize=7)
            doc.save(src)
            doc.close()
            out = os.path.join(tmp.name, 'out.pdf')
            res = run_pipeline(src, out, target='zh',
                               extra={"Frame profile section annotation drawing":
                                      "框架型材截面示意标注",
                                      "Frame profile assembly exploded detail":
                                      "框架型材装配标注"})
            self.assertTrue(res['success'])
            doc2 = fitz.open(out)
            try:
                spans = [s for s in collect_spans(doc2[0]) if "框架型材" in s["text"]]
                self.assertEqual(len(spans), 2)
                r0, r1 = fitz.Rect(spans[0]["bbox"]), fitz.Rect(spans[1]["bbox"])
                self.assertTrue((r0 & r1).is_empty,
                                f"相邻标注译文重叠: {r0} vs {r1}")
            finally:
                doc2.close()
        finally:
            tmp.cleanup()


class VectorTransparentEraseTest(unittest.TestCase):
    """通道 A 透明擦除：矢量文字删除、底纹与黑线框完整保留"""

    def test_rotated_gray_header_erases_source_and_keeps_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = (os.path.join(tmp, n) for n in ('source.pdf', 'out.pdf'))
            header = fitz.Rect(260, 40, 420, 60)  # deliberately disjoint from raw coordinates
            with fitz.open() as doc:
                p = doc.new_page(width=220, height=440)
                p.set_rotation(270)
                m = p.derotation_matrix
                p.set_rotation(0)
                p.draw_rect(header * m, fill=(.75, .75, .75))
                p.insert_text(fitz.Point(268, 53) * m, 'Original heading', fontsize=8, rotate=270)
                p.insert_text(fitz.Point(30, 108) * m,
                              'Verify all reference dimensions and tolerances before assembly please',
                              fontsize=6, rotate=270)
                p.set_rotation(270)
                doc.save(src)
            run_pipeline(src, out, 'en', extra={'Original heading': 'Model'})
            with fitz.open(out) as doc:
                p = doc[0]
                self.assertEqual(p.rotation, 270)
                self.assertFalse(p.search_for('Original heading'))
                hits = p.search_for('Model')
                self.assertEqual(len(hits), 1)
                self.assertTrue(header.contains(hits[0] * p.rotation_matrix))
                pix = p.get_pixmap(matrix=fitz.Matrix(3, 3), alpha=False)
                # Under the removed source tail, and in untouched fill farther right.
                for x in (315, 405):
                    self.assertTrue(all(abs(v-191) <= 2 for v in pix.pixel(3*x, 3*51)))

    def test_erase_keeps_tinted_background_and_frame(self):
        tmp = tempfile.TemporaryDirectory(prefix='cadfade-')
        try:
            import numpy as np
            src = os.path.join(tmp.name, 'tint.pdf')
            doc = fitz.open()
            page = doc.new_page(width=300, height=150)
            page.draw_rect(fitz.Rect(10, 10, 190, 100), color=None, fill=(0.8, 0.85, 0.9))
            page.draw_rect(fitz.Rect(14, 14, 186, 96), color=(0, 0, 0), width=0.8)
            page.insert_text((30, 55), "Air inlet", fontsize=8, color=(0.2, 0.4, 0.8))
            # 页面填充文字量（≥60 有效字符），置于底纹框外避免干扰像素断言
            page.insert_text((30, 115),
                             "NOTE verify all reference dimensions and "
                             "tolerances before assembly please", fontsize=6)
            doc.save(src)
            doc.close()
            out = os.path.join(tmp.name, 'out.pdf')
            res = run_pipeline(src, out, target='zh',
                               extra={"Air inlet": "进风口"})
            self.assertTrue(res['success'])
            doc2 = fitz.open(out)
            try:
                p = doc2[0]
                self.assertTrue(p.search_for("进风口"))
                self.assertFalse(p.search_for("Air inlet"), "原英文未擦除")
                pix = p.get_pixmap(matrix=fitz.Matrix(3, 3), alpha=False)
                img = np.frombuffer(pix.samples, np.uint8).reshape(
                    pix.height, pix.width, pix.n)[:, :, :3]
                def px(x, y):
                    return tuple(int(v) for v in img[int(y * 3), int(x * 3)])
                self.assertLess(max(px(14.2, 50)), 120)  # 黑框线保留
                tint = (204, 217, 229)
                for x, y, tag in ((60, 30, "底纹色"), (56, 52, "原文字尾部")):
                    got = px(x, y)
                    self.assertTrue(all(abs(a - b) <= 2 for a, b in zip(got, tint)),
                                    f"{tag}被破坏: {got} @ ({x},{y})")
            finally:
                doc2.close()
        finally:
            tmp.cleanup()


class PrecisionUpgradeRegressionTest(unittest.TestCase):
    """30 页真实图纸实测 4 类核心排版与合块缺陷的定向回归"""

    def _u(self, x0, y0, x1, y1, text, source="vector"):
        return {"rect": fitz.Rect(x0, y0, x1, y1), "text": text,
                "line_h": y1 - y0, "source": source}

    def test_v_line_and_different_cells_prevent_merge(self):
        # 左侧绘图区与右侧图签栏跨 x=988.3 竖线绝不合并；无横向交叠绝不合并
        obs = {
            "symbol_circles": [], "h_lines": [],
            "v_lines": [(988.3, 40.0, 560.0)],
            "closed_rects": [fitz.Rect(988.3, 100, 1180, 140),
                             fitz.Rect(988.3, 140, 1180, 180)],
            "page_rect": fitz.Rect(0, 0, 1190, 842),
        }
        units = [
            self._u(840, 110, 980, 120, "进风口直接方转圆接口"),
            self._u(995, 112, 1060, 122, "Drawn by:"),
            self._u(995, 150, 1040, 160, "Date:"),
            # 开放区无横向交叠的两块（相距 30pt）
            self._u(100, 200, 190, 210, "侧板两侧预留卡条"),
            self._u(220, 212, 300, 222, "烟雾报警器"),
        ]
        blocks = cad_layout.group_cad_units(units, obs)
        self.assertEqual(len(blocks), 5, [b["text"] for b in blocks])

    def test_inline_stitch_same_cell_fragments(self):
        # P5 Material 格中拆成两段的同基线片段按左到右缝合；冒号标签与大间距短标不误并
        cell = fitz.Rect(990, 200, 1170, 230)
        obs = {
            "symbol_circles": [], "h_lines": [], "v_lines": [],
            "closed_rects": [cell],
            "page_rect": fitz.Rect(0, 0, 1190, 842),
        }
        units = [
            self._u(996, 210, 1095, 220, "阻燃多层板-792-15"),
            self._u(1102, 210.5, 1135, 220.5, "木皮"),
            # 开放区冒号标签与右侧值不缝合
            self._u(100, 300, 140, 310, "Material:"),
            self._u(144, 300, 210, 310, "Plywood"),
            # 开放区较大间距短标不缝合
            self._u(100, 340, 150, 350, "Air inlet"),
            self._u(180, 340, 230, 350, "Air outlet"),
        ]
        blocks = cad_layout.group_cad_units(units, obs)
        texts = [b["text"] for b in blocks]
        self.assertIn("阻燃多层板-792-15 木皮", texts, texts)
        self.assertEqual(len(blocks), 5, texts)

    def test_huge_title_blocked_by_tiny_callout_and_strict_fit(self):
        # 100pt 巨字号标题右侧紧邻 10pt 小字标注与尺寸数字 "2400"，不得忽略小字扩框
        big_rect = fitz.Rect(100, 100, 280, 200)
        small_callout = fitz.Rect(295, 145, 380, 155)
        dim_2400 = fitz.Rect(290, 120, 315, 130)
        obs = {
            "closed_rects": [], "h_lines": [], "v_lines": [],
            "graphic_obstacles": [], "symbol_circles": [],
            "static_boxes": [dim_2400],
            "page_rect": fitz.Rect(0, 0, 842, 595),
        }
        blocks = [
            {"rect": big_rect, "units": [self._u(100, 100, 280, 200, "数量3件", "ocr")],
             "kind": "label", "line_h": 100, "source": "ocr"},
            {"rect": small_callout, "units": [self._u(295, 145, 380, 155, "注意两侧带卡条", "ocr")],
             "kind": "label", "line_h": 10, "source": "ocr"},
        ]
        plans = cad_layout.solve_safe_zones(blocks, obs)
        self.assertLessEqual(plans[0]["safe"].x1, dim_2400.x0 + 0.5,
                             f"巨字号安全框穿透小字/尺寸数字: {plans[0]['safe']}")
        # 二阶段保框缩字折行：严禁顶破 safe
        strict = cad_layout.fit_text_strict_in_safe(
            "QTY: 3 PCS", plans[0]["safe"], 88.0, align=plans[0]["align"],
            anchor=plans[0]["base"])
        self.assertFalse(strict["overflow"])
        ink = strict["ink_rect"]
        sf = plans[0]["safe"]
        self.assertGreaterEqual(ink.x0, sf.x0 - 0.5)
        self.assertLessEqual(ink.x1, sf.x1 + 0.5)
        self.assertGreaterEqual(ink.y0, sf.y0 - 0.5)
        self.assertLessEqual(ink.y1, sf.y1 + 0.5)

    def test_open_callout_right_wall_bottom_ample_wraps_downward(self):
        # 右侧靠图签竖线受限、下方留白充足 → 优先控制宽度并向下多行折行
        obs = {
            "closed_rects": [], "h_lines": [],
            "v_lines": [(420.0, 20.0, 560.0)],
            "graphic_obstacles": [], "symbol_circles": [], "static_boxes": [],
            "page_rect": fitz.Rect(0, 0, 842, 595),
        }
        blk = {"rect": fitz.Rect(300, 100, 410, 112),
               "units": [self._u(300, 100, 410, 112, "备注：保持烟雾报警器居中")],
               "kind": "label", "line_h": 12, "source": "vector"}
        plan = cad_layout.solve_safe_zones([blk], obs)[0]
        self.assertLessEqual(plan["safe"].width, 140.0, plan["safe"])
        self.assertGreaterEqual(plan["safe"].height, 80.0, plan["safe"])
        fit = cad_layout.fit_text_plan(
            "Note: Keep the smoke detector centered on the ceiling panel",
            plan["safe"], 10.0, align=plan["align"], anchor=plan["base"])
        self.assertFalse(fit["overflow"])
        self.assertGreaterEqual(len(fit["lines"]), 2)
        # 下方留白优先：首行锚定原块顶边，只向下生长
        self.assertEqual(plan["safe"].y0, blk["rect"].y0, plan["safe"])
        self.assertGreaterEqual(fit["ink_rect"].y0, blk["rect"].y0 - 0.2, fit["ink_rect"])
        self.assertGreater(fit["ink_rect"].y1, blk["rect"].y1, fit["ink_rect"])

    def test_ocr_overhang_clipped_at_wall_and_wipeout_filtered(self):
        # 1) 纯白无描边遮罩矩形被 extract_page_obstacles 过滤
        with fitz.open() as doc:
            p = doc.new_page(width=400, height=300)
            p.draw_rect(fitz.Rect(50, 50, 180, 120), color=None, fill=(1.0, 1.0, 1.0))
            p.draw_rect(fitz.Rect(200, 50, 350, 120), color=(0, 0, 0), width=0.8)
            obs = cad_layout.extract_page_obstacles(p)
            self.assertEqual(len(obs["closed_rects"]), 1)
            self.assertAlmostEqual(obs["closed_rects"][0].x0, 200.0, delta=0.5)
        # 2) OCR 块右侧 <=25% 毛刺越过长竖线 x=300 → solve_safe_zones 与 shrink_erase_rect 均裁回
        wall_obs = {
            "closed_rects": [], "h_lines": [],
            "v_lines": [(300.0, 20.0, 280.0)],
            "graphic_obstacles": [], "symbol_circles": [], "static_boxes": [],
            "page_rect": fitz.Rect(0, 0, 500, 300),
        }
        overhang = fitz.Rect(200, 100, 315, 140)  # 右侧 15/115 = 13% 越过 x=300
        erased = cad_qa.shrink_erase_rect(overhang, wall_obs, protect=0.4)
        self.assertLessEqual(erased.x1, 300.0 - 0.35)
        blk = {"rect": overhang, "units": [self._u(200, 100, 315, 140, "数量3件", "ocr")],
               "kind": "label", "line_h": 40, "source": "ocr"}
        plan = cad_layout.solve_safe_zones([blk], wall_obs)[0]
        self.assertLessEqual(plan["safe"].x1, 300.0)

    def test_same_cell_non_single_col_reflow_and_large_span_collision(self):
        # 1) 同格非单列碰撞兜底：两块错行但 ink_rect 相撞 → 重排至互不侵入子槽位
        cell = fitz.Rect(50, 50, 250, 130)
        csafe = fitz.Rect(52.5, 51.5, 247.5, 128.5)
        p0 = {"cell": cell, "cell_safe": csafe, "safe": fitz.Rect(csafe),
              "base": fitz.Rect(55, 60, 130, 72), "align": "left", "rot": 0,
              "dst": "Flame retardant plywood panel", "natural": 8.0}
        p1 = {"cell": cell, "cell_safe": csafe, "safe": fitz.Rect(csafe),
              "base": fitz.Rect(140, 62, 220, 74), "align": "left", "rot": 0,
              "dst": "Wood veneer surface finish", "natural": 8.0}
        p0["fit"] = cad_layout.fit_text_at_size(p0["dst"], csafe, 8.0, align="left",
                                                base_cy=66, anchor=p0["base"])
        p1["fit"] = cad_layout.fit_text_at_size(p1["dst"], csafe, 8.0, align="left",
                                                base_cy=68, anchor=fitz.Rect(90, 62, 220, 74))
        cad_layout.reflow_cell_vertical_stack([p0, p1])
        self.assertTrue((p0["fit"]["ink_rect"] & p1["fit"]["ink_rect"]).is_empty)

        # 2) 大跨度碰撞避让（需要平移 > 20pt 才能越过障碍）
        plans = [
            {"dst": "Fixed block", "safe": fitz.Rect(40, 40, 300, 160),
             "fit": {"ink_rect": fitz.Rect(60, 60, 180, 90),
                     "render_rect": fitz.Rect(58, 58, 182, 92), "size": 8.0}},
            {"dst": "Shifted block", "safe": fitz.Rect(40, 40, 300, 160),
             "fit": {"ink_rect": fitz.Rect(65, 65, 175, 85),
                     "render_rect": fitz.Rect(63, 63, 177, 87), "size": 8.0}},
        ]
        nudged, collisions = cad_qa.resolve_collisions_and_audit(
            plans, [], fitz.Rect(0, 0, 400, 200))
        self.assertEqual(len(collisions), 0, collisions)
        self.assertEqual(nudged, 1)
        self.assertTrue((plans[0]["fit"]["ink_rect"] & plans[1]["fit"]["ink_rect"]).is_empty)

        # 3) OCR 面积交叉占比去重
        import numpy as np
        img = np.full((200, 300, 3), 255, dtype=np.uint8)
        with fitz.open() as doc:
            page = doc.new_page(width=150, height=100)
            # existing_rects: (10, 10, 60, 25) pt；OCR 返回偏心但面积交叉 >= 45% 的重复框
            existing = [fitz.Rect(10, 10, 60, 25)]
            # dpi=144 -> scale=0.5, px=(30, 20, 160, 50) -> pt=(15, 10, 80, 25)
            # center=(47.5, 17.5) 在内，另测一个中心在外但交叉 >= 45% 的框:
            # px=(70, 20, 190, 50) -> pt=(35, 10, 95, 25), inter=(35..60)=25*15=375, min_area=50*15=750 -> 50% >= 45%
            def fake_ocr(_png):
                return [(70, 20, 190, 50, "DupText", 0.95),
                        (200, 120, 260, 150, "NewText", 0.95)]
            units, _statics, _meta = cad_qa.detect_ocr_boxes_adaptive(
                page, img, 144, fake_ocr, existing_rects=existing)
            self.assertEqual([u["text"] for u in units], ["NewText"])

    def test_vector_overhang_past_long_frame_line_is_clipped(self):
        # 矢量行源文右缘 x=1184 越过 x=1170 外框 14pt（7%，<=25% 毛刺）：
        # 回裁到外框内后才能识别出外框内单元格，译文不得再戳穿边框
        obs = {"closed_rects": [],
               "h_lines": [(20, 20, 1170), (20, 822, 1170), (988.3, 740, 1170)],
               "v_lines": [(20, 20, 822), (988.3, 20, 822), (1170, 20, 822)],
               "graphic_obstacles": [], "symbol_circles": [], "static_boxes": [],
               "page_rect": fitz.Rect(0, 0, 1190, 842)}
        over = fitz.Rect(995, 771, 1184, 780)
        blk = {"rect": over, "units": [self._u(995, 771, 1184, 780, "备注：本图纸所有尺寸")],
               "kind": "label", "line_h": 9, "source": "vector"}
        plan = cad_layout.solve_safe_zones([blk], obs)[0]
        self.assertLessEqual(plan["base"].x1, 1170, plan["base"])       # 毛刺已回裁到外框内
        self.assertEqual(plan["cell"], fitz.Rect(988.3, 740, 1170, 822), plan)
        self.assertLessEqual(plan["safe"].x1, 1170, plan["safe"])
        # 对照：图内短引线（< max(40, 3h)）不是表格/外框边界，矢量块不因它被误裁
        leader = dict(obs, v_lines=[(20, 20, 822), (988.3, 20, 822), (1100, 765, 790)])
        plan = cad_layout.solve_safe_zones([blk], leader)[0]
        self.assertEqual(plan["base"], over, plan["base"])
        self.assertIsNone(plan["cell"])

    def test_same_row_units_across_divider_never_stitch(self):
        # 同行同字高、仅隔一条图签竖线的两个单元（…央空调 | Drawn by:）严禁缝合
        page = fitz.Rect(0, 0, 1190, 842)
        units = [self._u(876, 550, 984, 576, "央空调"),
                 self._u(995, 550, 1088, 576, "Drawn by:")]
        base = {"symbol_circles": [], "h_lines": [], "closed_rects": []}
        separate = [["央空调"], ["Drawn by:"]]

        def group(obs):
            return [[u["text"] for u in b["units"]]
                    for b in cad_layout.group_cad_units([dict(u) for u in units], obs)]

        divider = dict(base, v_lines=[(988.3, 20.0, 822.0)], page_rect=page)
        self.assertEqual(group(divider), separate)
        # 左侧单元在封闭框内、右侧单元在框外，二者之间没有结构竖线：仅凭格归属不同也不缝合
        boxed = dict(base, v_lines=[], closed_rects=[fitz.Rect(860, 540, 986, 586)],
                     page_rect=page)
        self.assertEqual(group(boxed), separate)
        # 右侧是线栅格合成的表格格、左侧在绘图区：不同格同样不缝合
        grid = dict(base, v_lines=[(988.3, 20.0, 822.0), (1170, 20.0, 822.0)],
                    h_lines=[(988.3, 520, 1170), (988.3, 580, 1170)], page_rect=page)
        self.assertEqual(group(grid), separate)
        # 对照：同一开放区、同基线且间隙极小的两个片段才允许缝合
        self.assertEqual(group(dict(base, v_lines=[], page_rect=page)),
                         [["央空调", "Drawn by:"]])

    def test_phase3_refit_cuts_every_blocker_inside_safe(self):
        # 微移/平移均无解 → Phase 3：最大无碰子框若只避开"初始命中"，会整体落到 safe 内
        # 另一个原先未相交的尺寸数字上（旧实现直接报残余碰撞）
        plans = [
            {"dst": "Shifted block", "safe": fitz.Rect(40, 40, 300, 160), "align": "center",
             "fit": {"ink_rect": fitz.Rect(60, 60, 180, 90),
                     "render_rect": fitz.Rect(58, 58, 182, 92), "size": 8.0}},
            {"dst": "Fixed block", "safe": fitz.Rect(40, 40, 300, 160), "align": "center",
             "fit": {"ink_rect": fitz.Rect(20, 50, 240, 100),
                     "render_rect": fitz.Rect(20, 50, 240, 100), "size": 8.0}},
        ]
        statics = [fitz.Rect(150, 110, 290, 158)]  # 位于初始墨迹下方，初始并未相交
        nudged, collisions = cad_qa.resolve_collisions_and_audit(
            plans, statics, fitz.Rect(0, 0, 400, 200))
        self.assertEqual(collisions, [])
        self.assertEqual(nudged, 1)
        inks = [fitz.Rect(p["fit"]["ink_rect"]) for p in plans]
        self.assertTrue((inks[0] & inks[1]).is_empty, inks)
        for ink in inks:
            self.assertTrue((ink & statics[0]).is_empty, ink)
        self.assertTrue(fitz.Rect(40, 40, 300, 160).contains(inks[0]), inks[0])


# ---- 新加坡睡眠舱图签几何端到端回归（P1 / P5 / P17 / P21）----
POD_PAGE = fitz.Rect(0, 0, 1190, 842)
POD_FRAME = fitz.Rect(20, 20, 1170, 822)
POD_DIVIDER_X = 988.3          # 图签栏与绘图区之间的长竖线
POD_ROWS = (520, 580, 620, 660, 700, 740)
POD_DRAWN_CELL = fitz.Rect(POD_DIVIDER_X, POD_ROWS[0], POD_FRAME.x1, POD_ROWS[1])
POD_MATERIAL_CELL = fitz.Rect(POD_DIVIDER_X, POD_ROWS[3], POD_FRAME.x1, POD_ROWS[4])
POD_NOTE_CELL = fitz.Rect(POD_DIVIDER_X, POD_ROWS[5], POD_FRAME.x1, POD_FRAME.y1)
POD_P1_X0 = 876                # 18pt 六字行宽 108pt，右缘 984 距图签竖线 4.3pt
POD_P1_BASELINES = (500, 524, 548, 572)
POD_P1_SRC = ['进风口直接方', '转圆接口，通', '过软管连接中', '央空调']
POD_P1_DST = ('Air inlet: direct square-to-round transition, '
              'connected to the central AC by flexible duct')
POD_MATERIAL_SRC = ['阻燃多层板-792-15', '木皮']
POD_MATERIAL_DST = 'Flame-retardant plywood-792-15 veneer'
POD_NOTE_SRC = '备注：本图纸所有尺寸均以毫米为单位，未经许可不得修改。'
POD_NOTE_DST = ('Note: All dimensions on this drawing are in millimetres; '
                'no modification is allowed without written approval.')
POD_TRANS = {
    "Drawn by:": "Prepared by:",
    "Date:": "Date: 2026-12",
    "\n".join(POD_MATERIAL_SRC): POD_MATERIAL_DST,
    "\n".join(POD_P1_SRC): POD_P1_DST,
    "M1 睡眠舱": "M1 Pod",
    "数量3件": "QTY: 3 PCS",
    "注意两侧带卡条": "Note: retaining strips on both sides",
    POD_NOTE_SRC: POD_NOTE_DST,
}


def build_pod_drawing(path):
    """图签几何模拟：右侧图签竖线 x=988.3、外框右线 x=1170、Material 格内拆成两段的片段
    （间隙 26.2pt）、源文右缘 x=1184 戳出外框的备注行、右缘距图签竖线 4.3pt 的 18pt 多行
    进风口标注（左邻 M1 标题、隔线同行的同字高 Drawn by:）、巨字号标题与紧邻矮小标注。"""
    with fitz.open() as doc:
        p = doc.new_page(width=POD_PAGE.width, height=POD_PAGE.height)
        p.insert_font(fontname="cjk", fontfile=CJK_FONT)
        p.draw_rect(POD_FRAME, color=(0, 0, 0), width=0.8)
        p.draw_line(fitz.Point(POD_DIVIDER_X, POD_FRAME.y0),
                    fitz.Point(POD_DIVIDER_X, POD_FRAME.y1), color=(0, 0, 0), width=0.8)
        for y in POD_ROWS:  # 首行线 POD_ROWS[0] 把 Drawn by: 格与上方绘图区分开
            p.draw_line(fitz.Point(POD_DIVIDER_X, y), fitz.Point(POD_FRAME.x1, y),
                        color=(0, 0, 0), width=0.7)
        # 图签行：Drawn by: 与进风口标注末行同行同字高，中间只隔 x=988.3 竖线
        p.insert_text((995, POD_P1_BASELINES[3]), "Drawn by:", fontsize=18, fontname="cjk")
        p.insert_text((995, 605), "Date:", fontsize=8)
        # P5 Material 格（660~700）中被拆成两段的片段
        p.insert_text((995, 685), POD_MATERIAL_SRC[0], fontsize=7.5, fontname="cjk")
        p.insert_text((1085, 685), POD_MATERIAL_SRC[1], fontsize=7.5, fontname="cjk")
        # 源文 27 字 × 7pt：右缘 x=1184，越出 x=1170 外框 14pt
        p.insert_text((995, 760), POD_NOTE_SRC, fontsize=7, fontname="cjk")
        # P1：18pt 四行进风口标注；左侧同基线高度的 M1 标题
        for text, y in zip(POD_P1_SRC, POD_P1_BASELINES):
            p.insert_text((POD_P1_X0, y), text, fontsize=18, fontname="cjk")
        p.insert_text((740, POD_P1_BASELINES[1] - 1), "M1 睡眠舱", fontsize=18, fontname="cjk")
        # P17/P21：巨字号标题 + 紧邻矮小标注 + 静态尺寸数字
        p.insert_text((80, 220), "数量3件", fontsize=64, fontname="cjk")
        p.insert_text((350, 185), "2400", fontsize=8)
        p.insert_text((350, 205), "注意两侧带卡条", fontsize=8, fontname="cjk")
        doc.save(path)


# MuPDF HTMLBox 回填后文字层里的内部标记（视觉字形正常）：空格→不换行空格、
# 连字符→软连字符、分号→希腊问号；比对译文字符串前还原
_MUPDF_TEXT_MARKS = {" ": " ", "­": "-", ";": ";"}


def _norm(text):
    for mark, char in _MUPDF_TEXT_MARKS.items():
        text = text.replace(mark, char)
    return " ".join(text.split())


class PodGeometryEndToEndTest(unittest.TestCase):
    """图签几何端到端：译文命中、Material 同格缝合、外框/图签竖线零越界、
    18pt 多行进风口标注向下折行且不跨竖线"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='cadpod-')
        src = os.path.join(cls.tmp.name, 'pod_sim.pdf')
        out = os.path.join(cls.tmp.name, 'pod_out.pdf')
        build_pod_drawing(src)
        captured = {}
        group, audit = cad_layout.group_cad_units, cad_qa.resolve_collisions_and_audit

        def spy_group(units, obstacles):
            captured['blocks'] = group(units, obstacles)
            return captured['blocks']

        def spy_audit(plans, static_boxes, page_rect, *args, **kwargs):
            captured['plans'] = list(plans)  # 与渲染阶段共用同一批 plan 对象
            return audit(plans, static_boxes, page_rect, *args, **kwargs)

        with patch.object(translator, 'remote_ocr', return_value=[]), \
             patch.object(translator, 'translate_text_blocks',
                          side_effect=make_translate(extra=POD_TRANS)), \
             patch.object(translator, 'load_cache', return_value={}), \
             patch.object(translator, 'save_cache'), \
             patch.object(translator, 'bump_cache_counts'), \
             patch.object(cad_layout, 'group_cad_units', side_effect=spy_group), \
             patch.object(cad_qa, 'resolve_collisions_and_audit', side_effect=spy_audit):
            cls.result = translator.process_pdf(
                src, out, target_lang='en', provider={'name': 'mock', 'vision_model': 'm'})
        cls.blocks = captured['blocks']
        cls.plans = captured['plans']
        cls.doc = fitz.open(out)
        cls.page = cls.doc[0]
        cls.lines = sorted(((_norm("".join(s["text"] for s in ln["spans"])), fitz.Rect(ln["bbox"]))
                            for b in cls.page.get_text("dict", sort=True)["blocks"]
                            for ln in b.get("lines", [])
                            if _norm("".join(s["text"] for s in ln["spans"]))),
                           key=lambda t: (round(t[1].y0, 1), t[1].x0))
        cls.text = " ".join(t for t, _r in cls.lines)

    @classmethod
    def tearDownClass(cls):
        cls.doc.close()
        cls.tmp.cleanup()

    def _rendered(self, cell):
        """完全落入 cell 的渲染行，按阅读序返回 (text, rect)"""
        return [(t, r) for t, r in self.lines if cell.contains(r)]

    def _block_lines(self, dst):
        """落在 dst 对应块的渲染框内（>=90% 面积）的渲染行：即该块实际画出的译文"""
        plan = next(p for p in self.plans if p.get("dst") == dst)
        box = fitz.Rect(plan["fit"]["render_rect"])
        return [t for t, r in self.lines
                if not (r & box).is_empty and (r & box).get_area() >= 0.9 * r.get_area()]

    def test_qa_report_is_clean_and_every_translation_rendered(self):
        self.assertTrue(self.result['success'], self.result.get('error'))
        qa = self.result['qa_report']
        self.assertEqual(qa['pass_rate'], 1.0, qa)
        self.assertEqual(qa['untranslated_suspects'], [], qa)
        self.assertEqual(qa['overflow_items'], [], qa)
        self.assertEqual(qa['collision_count'], 0, qa)
        self.assertEqual(qa['total_units'], 12, qa)  # 8 块：Material 2 单元 + 进风口 4 行
        self.assertNotIn("Technical note", self.text)  # 未命中译文字典时的回退串
        self.assertNotIn("中文译文", self.text)
        # 每个块的译文都必须一字不差地画在自己的渲染框内（旧版只查 qa_report，放过了回退串）
        for dst in POD_TRANS.values():
            self.assertEqual(" ".join(self._block_lines(dst)), dst, dst)

    def test_material_fragments_stitched_into_single_block(self):
        stitched = [b for b in self.blocks if POD_MATERIAL_SRC[0] in b["text"]]
        self.assertEqual(len(stitched), 1, [b["text"] for b in self.blocks])
        self.assertEqual([u["text"] for u in stitched[0]["units"]], POD_MATERIAL_SRC)
        self.assertEqual(self.text.count(POD_MATERIAL_DST), 1, self.text)
        rendered = self._rendered(POD_MATERIAL_CELL)
        self.assertTrue(rendered, self.lines)
        self.assertEqual(" ".join(t for t, _r in rendered), POD_MATERIAL_DST, rendered)

    def test_note_row_overhanging_frame_is_wrapped_inside_frame(self):
        # 修复前：单行 x=1015.23..1182.88，越出 x=1170 外框 12.88pt
        rendered = self._rendered(POD_NOTE_CELL)
        self.assertGreaterEqual(len(rendered), 2, rendered)
        self.assertEqual(" ".join(t for t, _r in rendered), POD_NOTE_DST, rendered)

    def test_no_text_crosses_divider_or_leaves_frame(self):
        self.assertTrue(self.lines)
        for t, r in self.lines:
            self.assertFalse(r.x0 < POD_DIVIDER_X - 0.01 and r.x1 > POD_DIVIDER_X + 0.01,
                             f"文本跨过图签竖线 x={POD_DIVIDER_X}: {t} @ {r}")
            self.assertTrue(POD_FRAME.contains(r), f"文本越出外框: {t} @ {r}")

    def test_p1_multiline_callout_wraps_downward_without_crossing_divider(self):
        # 合块：四行进风口标注自成一块，不与左侧 M1 / 隔线同行的 Drawn by: 合并
        unit_texts = [[u["text"] for u in b["units"]] for b in self.blocks]
        self.assertIn(POD_P1_SRC, unit_texts, unit_texts)
        self.assertIn(["M1 睡眠舱"], unit_texts, unit_texts)
        self.assertIn(["Drawn by:"], unit_texts, unit_texts)
        callout = next(b for b in self.blocks if POD_P1_SRC[0] in b["text"])
        # 排版：多行 + 大字号 + 右侧靠墙 + 下方留白 → 按原区宽度向下折行，绝不向右跨过竖线
        plan = next(p for p in self.plans if p.get("dst") == POD_P1_DST)
        fit = plan["fit"]
        self.assertFalse(fit["overflow"], fit)
        self.assertGreaterEqual(len(fit["lines"]), 2, fit["lines"])
        self.assertLessEqual(plan["safe"].x1, POD_DIVIDER_X, plan["safe"])
        ink = fitz.Rect(fit["ink_rect"])
        self.assertLessEqual(ink.x1, POD_DIVIDER_X - 1.0, ink)
        # 首行锚定原块顶边、只向下生长：上方不越过原块顶边，下方延伸进留白区
        self.assertGreaterEqual(ink.y0, callout["rect"].y0 - 0.5, (ink, callout["rect"]))
        self.assertGreater(ink.y1, callout["rect"].y1, (ink, callout["rect"]))
        self.assertGreaterEqual(fit["size"], 0.5 * plan["natural"], fit)
        # 渲染：译文全部落在图签竖线左侧、至少两行，且不压 M1 / Drawn by:
        zone = fitz.Rect(callout["rect"].x0 - 40, callout["rect"].y0 - 60,
                         POD_DIVIDER_X, POD_FRAME.y1)
        rendered = self._rendered(zone)
        self.assertGreaterEqual(len(rendered), 2, rendered)
        self.assertEqual(" ".join(t for t, _r in rendered), POD_P1_DST, rendered)
        neighbours = [(t, r) for t, r in self.lines if t in ("M1 Pod", "Prepared by:")]
        self.assertEqual(len(neighbours), 2, self.lines)
        for t, r in rendered:
            for t2, r2 in neighbours:
                self.assertTrue((r & r2).is_empty, f"{t} @ {r} 压住 {t2} @ {r2}")
        drawn = self._rendered(POD_DRAWN_CELL)
        self.assertEqual([t for t, _r in drawn], ["Prepared by:"], self.lines)


# ---- HTMLBox 字体流去重（garbage=4）----
DEDUP_PAGES = 3


def build_pod_booklet(path, pages=DEDUP_PAGES):
    """多页图纸：同一张图签图纸逐页重复，各页 HTMLBox 回填块跨页共用同一字体文件"""
    single = path + '.single'
    build_pod_drawing(single)
    try:
        with fitz.open(single) as one:
            doc = fitz.open()
            for _ in range(pages):
                doc.insert_pdf(one)
            doc.save(path, deflate=True, garbage=4)
            doc.close()
    finally:
        os.remove(single)


def htmlbox_fonts(doc):
    """HTMLBox 回填字体 [(页码, 字体对象 xref, 字体名)]：页面（含其 Form XObject）上
    除源图自带 cjk 字体外的 Type0 字体"""
    return [(pno, f[0], f[3])
            for pno in range(doc.page_count)
            for f in doc[pno].get_fonts(full=True)
            if f[2] == 'Type0' and f[4] != 'cjk']


def fontfile_xrefs(doc, font_xref):
    """字体经 DescendantFonts[0] → FontDescriptor 引用的 /FontFile* 流 xref 集合。
    PyMuPDF 1.25 的 xref_get_key 不支持 "a/b[0]" 路径写法，故逐级取键。"""
    kind, val = doc.xref_get_key(font_xref, 'DescendantFonts')
    m = re.search(r'(\d+)\s+\d+\s+R', val) if kind != 'null' else None
    kind, val = doc.xref_get_key(int(m.group(1)) if m else font_xref, 'FontDescriptor')
    if kind != 'xref':
        return frozenset()
    descriptor = int(val.split()[0])
    xrefs = set()
    for key in ('FontFile', 'FontFile2', 'FontFile3'):
        kind, val = doc.xref_get_key(descriptor, key)
        if kind == 'xref':
            xrefs.add(int(val.split()[0]))
    return frozenset(xrefs)


def htmlbox_font_files(doc):
    """{字体名: {/FontFile* 流 xref}}：各 HTMLBox 回填字体实际引用的字体文件流"""
    files = {}
    for _pno, xref, name in htmlbox_fonts(doc):
        files.setdefault(name, set()).update(fontfile_xrefs(doc, xref))
    return files


def htmlbox_form_xobjects(doc):
    """列出全部 HTMLBox 生成的 Form XObject（外层 fzFrm 与内层 fullpage）每次引用到的 xref。"""
    refs = []
    for pno in range(doc.page_count):
        for xobj in doc.get_page_xobjects(pno):
            outer_xref, name = xobj[0], xobj[1]
            if not name.startswith('fzFrm'):
                continue
            refs.append(outer_xref)
            kind, rval = doc.xref_get_key(outer_xref, 'Resources')
            if kind == 'xref':
                kind, xval = doc.xref_get_key(int(rval.split()[0]), 'XObject')
                if kind == 'xref':
                    xval = doc.xref_object(int(xval.split()[0]), compressed=False)
            elif kind == 'dict':
                xval = rval
            else:
                xval = ''
            for m in re.finditer(r'(\d+)\s+\d+\s+R', xval):
                inner_xref = int(m.group(1))
                if doc.xref_get_key(inner_xref, 'Subtype')[1] == '/Form':
                    refs.append(inner_xref)
    return refs


class HtmlboxFontStreamDedupTest(unittest.TestCase):
    """HTMLBox 字体流去重：每块 insert_htmlbox 都独立挂载一份完整的 @font-face 字体流，
    garbage=3 原样落盘（30 页图纸 1,018 份重复 Arial 流 → 549.61 MB）。process_pdf 先按内容
    哈希仅合并 /FontDescriptor 引用的 /FontFile* 字体流，再以 garbage=3 保存：字体对象与
    HTMLBox Form XObject（含内层 /fullpage）仍逐块独立不跨块/跨页共享，字体文件全文件只剩
    1 份，渲染像素与文本同保存前零差异（不做字体子集化）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='caddedup-')
        cls.src = os.path.join(cls.tmp.name, 'pod_booklet.pdf')
        cls.out = os.path.join(cls.tmp.name, 'pod_booklet_out.pdf')
        build_pod_booklet(cls.src)
        real_dedup = translator._dedup_font_streams
        real_save = fitz.Document.save
        cls.save_calls, cls.before = [], {}

        def spy_dedup(doc):
            # 记下字体流去重与保存前的内存态，随后照常执行生产去重逻辑
            files = htmlbox_font_files(doc)
            cls.before.update(
                font_objects=len(htmlbox_fonts(doc)),
                font_files=files,
                font_program=doc.xref_stream(min(set().union(*files.values()))),
                text=[p.get_text() for p in doc],
                pix=[p.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False).samples for p in doc],
            )
            return real_dedup(doc)

        def spy_save(doc, filename, **kwargs):
            cls.save_calls.append((filename, kwargs))
            return real_save(doc, filename, **kwargs)

        with patch.object(translator, '_dedup_font_streams', spy_dedup), \
             patch.object(fitz.Document, 'save', spy_save):
            cls.result = run_pipeline(cls.src, cls.out, target='en', extra=POD_TRANS)
        cls.doc = fitz.open(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.doc.close()
        cls.tmp.cleanup()

    def test_pipeline_saves_with_garbage3_and_unshared_form_xobjects(self):
        self.assertTrue(self.result['success'], self.result.get('error'))
        self.assertEqual(self.save_calls, [(self.out, {'garbage': 3, 'deflate': True})])
        refs = htmlbox_form_xobjects(self.doc)
        self.assertGreater(len(refs), 0)
        self.assertEqual(len(refs), len(set(refs)),
                         'HTMLBox Form XObject 不应跨块或跨页共享')

    def test_htmlbox_fonts_stay_separate_but_share_one_font_stream(self):
        blocks = 8 * DEDUP_PAGES  # 每页 8 块回填
        # 保存前：每块一个独立的 Type0 字体对象（非 cjk），各挂一份字体流 —— 体积膨胀根因
        self.assertEqual(self.before['font_objects'], blocks)
        self.assertEqual(len(set().union(*self.before['font_files'].values())), blocks)
        # 保存后：字体对象仍逐块独立，且各自仍真实嵌入了字体文件
        fonts = htmlbox_fonts(self.doc)
        self.assertEqual(len({xref for _pno, xref, _name in fonts}), blocks)
        files = htmlbox_font_files(self.doc)
        for xrefs in files.values():
            self.assertEqual(len(xrefs), 1, xrefs)
        # /FontFile* 流 xref 全文件严格合并为 1 份
        merged = set().union(*files.values())
        self.assertEqual(len(merged), 1, f"HTMLBox 字体流未合并为 1 份: {sorted(merged)}")
        # 留下的那一份与合并前逐字节相同（完整字形，未做子集化）
        self.assertEqual(self.doc.xref_stream(*merged), self.before['font_program'])

    def test_only_one_font_copy_is_written(self):
        # 体积只比原图多「1 份字体文件」；garbage=3 时为每块 1 份
        streams = set().union(*htmlbox_font_files(self.doc).values())
        font_bytes = sum(int(self.doc.xref_get_key(x, 'Length')[1]) for x in streams)
        self.assertLessEqual(os.path.getsize(self.out) - os.path.getsize(self.src),
                             font_bytes + (1 << 20))

    def test_saved_output_reads_and_renders_identically(self):
        zoom = fitz.Matrix(2, 2)
        for pno in range(self.doc.page_count):
            page = self.doc[pno]
            self.assertEqual(page.get_text(), self.before['text'][pno],
                             f"第 {pno + 1} 页文本层与保存前不一致")
            self.assertEqual(page.get_pixmap(matrix=zoom, alpha=False).samples,
                             self.before['pix'][pno],
                             f"第 {pno + 1} 页渲染像素与保存前不一致")
            text = " ".join(_norm(page.get_text()).split())
            for dst in POD_TRANS.values():
                self.assertIn(dst, text, f"第 {pno + 1} 页译文缺失: {dst}")
        # 字体流合并后仍真实出墨：图签 Drawn by: 格内的译文不是空白
        hit = self.doc[0].search_for('Prepared by:')
        self.assertEqual(len(hit), 1)
        self.assertLess(min(self.doc[0].get_pixmap(matrix=zoom, clip=hit[0],
                                                   alpha=False).samples), 128)

    def test_complex_scripts_merge_per_font_file_and_render_identically(self):
        # 俄文西里尔 / 阿拉伯文 RTL 整形 / 泰文组合字符 / 越南文声调：不做子集化，
        # 同一字体文件多块共用 1 份，保存前后逐像素一致
        samples = [('ru', 'Воздухозаборник 2400'), ('ar', 'مدخل الهواء 2400'),
                   ('th', 'ช่องรับอากาศ 2400'), ('vi', 'Đầu vào không khí 2400')]
        doc = fitz.open()
        try:
            for lang, text in samples:
                bundle = cad_fonts.build_html_font_bundle(lang)
                if bundle is None:
                    continue
                page = doc.new_page(width=600, height=200)
                for i in range(3):
                    fit = {'render_rect': fitz.Rect(40, 30 + i * 50, 560, 70 + i * 50),
                           'lines': [text], 'size': 14.0, 'text_align': 'left'}
                    cad_qa.render_block_htmlbox(page, bundle, text, fit, (0.0, 0.0, 0.0))
            if not doc.page_count:
                self.skipTest('未找到可用系统字体')
            zoom = fitz.Matrix(2, 2)
            before = htmlbox_font_files(doc)
            self.assertGreaterEqual(len(set().union(*before.values())), 3 * doc.page_count)
            self.assertTrue(all(len(v) >= 3 for v in before.values()), before)
            text = [p.get_text() for p in doc]
            pix = [p.get_pixmap(matrix=zoom, alpha=False).samples for p in doc]
            path = os.path.join(self.tmp.name, 'scripts.pdf')
            translator._save_pdf_dedup_fonts(doc, path)
        finally:
            doc.close()
        with fitz.open(path) as saved:
            # 每种字体文件全文件只剩 1 份，且 Form XObject 不共享
            self.assertEqual(sorted(len(v) for v in htmlbox_font_files(saved).values()),
                             [1] * len(before))
            refs = htmlbox_form_xobjects(saved)
            self.assertEqual(len(refs), len(set(refs)))
            self.assertEqual([p.get_text() for p in saved], text)
            for pno in range(saved.page_count):
                self.assertEqual(saved[pno].get_pixmap(matrix=zoom, alpha=False).samples,
                                 pix[pno], f"第 {pno + 1} 页渲染像素与保存前不一致")


def assert_preview_matches_saved_first_page(test, res, out):
    """管线写出的 _preview.png 必须与落盘 PDF 首页 150 dpi 渲染逐像素一致，且确实有墨"""
    import numpy as np
    test.assertTrue(res.get('success'), res.get('error'))
    preview = res.get('preview_png')
    test.assertTrue(preview and os.path.exists(preview), '未生成预览图')
    test.assertEqual(preview, out.replace('.pdf', '_preview.png'))
    with fitz.open(out) as doc:
        page = doc[0]
        pix = page.get_pixmap(dpi=150, alpha=False)
        hit = page.search_for('Prepared by:')  # HTMLBox 回填的译文
    test.assertEqual(len(hit), 1)
    pm = fitz.Pixmap(preview)
    test.assertEqual((pm.width, pm.height), (pix.width, pix.height),
                     '预览图尺寸与首页不符（如变成 Letter 空白页）')
    rgb = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width, pm.n)[:, :, :3]
    ref = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
    differing = int(np.count_nonzero(~(rgb == ref).all(axis=2)))
    test.assertEqual(differing, 0, f'预览图与落盘 PDF 首页渲染有 {differing} 个像素不一致')
    test.assertGreater(int(np.count_nonzero((rgb < 240).any(axis=2))), 0, '预览图是全白')
    scale = 150 / 72
    box = fitz.Rect(hit[0]) * scale
    ink = rgb[int(box.y0):int(box.y1) + 1, int(box.x0):int(box.x1) + 1]
    test.assertLess(int(ink.min()), 128, '预览图中译文 Prepared by: 处没有出墨')


class PreviewPngTest(unittest.TestCase):
    """首页预览图回归：process_pdf 此前在 doc.save() 之后才渲染预览，而 PyMuPDF 1.25 的
    save(garbage>=1) 会就地重编号 xref、使内存文档的页面与字体缓存失效——单页 PDF 的预览
    变成空白 Letter 页，多页图纸预览里 HTMLBox 译文变成乱码字形（落盘 PDF 始终正确）。
    预览必须在保存之前渲染。"""

    def test_single_page_preview_is_not_blank(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = (os.path.join(tmp, n) for n in ('single.pdf', 'single_out.pdf'))
            build_pod_drawing(src)
            assert_preview_matches_saved_first_page(
                self, run_pipeline(src, out, target='en', extra=POD_TRANS), out)

    def test_multi_page_htmlbox_preview_has_no_garbled_glyphs(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = (os.path.join(tmp, n) for n in ('booklet.pdf', 'booklet_out.pdf'))
            build_pod_booklet(src)
            assert_preview_matches_saved_first_page(
                self, run_pipeline(src, out, target='en', extra=POD_TRANS), out)


if __name__ == '__main__':
    unittest.main(verbosity=2)
