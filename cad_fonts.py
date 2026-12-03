# -*- coding: utf-8 -*-
"""CAD 图纸译文统一工程字体链（跨平台扫描 + HarfBuzz HTMLBox 渲染基座）。

设计目标（对应「可交付级」升级方案 Component 1）：
1. 废除旧版按纯 ASCII 硬切 helv / SimHei 造成的“同页宋体等宽丑字 + 西文无衬线
   混拼”割裂观感——为全部 16 种 LANG_NAMES 语言提供统一的干净无衬线工程字体栈，
   同一张图内所有字母、数字、单位符号（* - / :）字重与字距完全一致。
2. 字体源自动扫描：项目 fonts/ 目录 → Linux 系统字库目录 → Windows 系统字库，
   同名文件按优先级取第一个命中。
3. build_html_font_bundle() 产出 fitz.Archive + @font-face CSS 包，供
   PyMuPDF page.insert_htmlbox(..., archive=...) 使用（MuPDF 内置 HarfBuzz
   复杂脚本整形：阿拉伯语 RTL、泰语组合字符、越语声调、CJK 全部原生支持）。
4. find_font_for_lang() 提供跨平台单文件查找，供 cad_pdf_translator.
   get_font_for_lang 复用（惠及 Excel 图片翻译等 insert_font / PIL 路径）。

本模块只依赖 fitz 与标准库，保持可独立单测。
"""

import os
import sys

try:
    import fitz  # PyMuPDF
except Exception:  # pragma: no cover - 极端环境（无 PyMuPDF）下仅字体查找可用
    fitz = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 字体文件扩展名
_FONT_EXTS = (".ttf", ".otf", ".ttc")

# 按目标语言给出候选字体文件名关键片段（全小写匹配，顺序即优先级）。
# 原则：拉丁/西里尔/越/土/印尼首选宽高比一致的干净无衬线（Arial 系），
# CJK/日/韩/泰/阿分别匹配同风格无衬线家族；每档都带跨平台兜底（Noto /
# Liberation / DejaVu / WQY 等 Linux 常见字库），找不到专用字体时允许
# 落到中文黑体链（黑体含基本拉丁字形，不会出现空框）。
_LANG_FONT_CANDIDATES = {
    "zh": ["simhei", "msyh", "notosanssc", "notosans sc", "sourcehansans",
           "wqy-microhei", "wqy-zenhei", "droidsansfallback", "msjh"],
    "zh-TW": ["msjh", "msjhbd", "notosanstc", "sourcehant", "simhei", "msyh"],
    "en": ["arial.", "segoeui", "liberationsans-regular", "dejavusans",
           "notosans-", "calibri", "helvetica", "msyh", "simhei"],
    "es": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "fr": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "de": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "it": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "pt": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "id": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "tr": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "vi": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-",
           "tahoma"],
    "ru": ["arial.", "segoeui", "liberationsans-regular", "dejavusans", "notosans-"],
    "ja": ["msgothic", "yugothm", "meiryo", "notosansjp", "sourcehansans",
           "yugoth", "msyh", "simhei", "droidsansfallback"],
    "ko": ["malgun", "gulim", "dotum", "notosanskr", "malgunbd", "msyh", "simhei"],
    "th": ["tahoma", "leelawui", "notosansthai", "notosansthaihab", "arial."],
    "ar": ["tahoma", "notosansarabic", "segoeui", "arial.", "dejavusans"],
}

# CSS 字体栈的西文 / CJK 伴随字体（回退顺序中排在主字体之后）
_LATIN_CANDIDATES = ["arial.", "segoeui", "liberationsans-regular",
                     "dejavusans", "notosans-", "calibri", "tahoma"]
_CJK_CANDIDATES = ["simhei", "msyh", "notosanssc", "sourcehansans",
                   "wqy-microhei", "droidsansfallback", "msgothic", "malgun"]


def _iter_font_dirs():
    """按优先级产出候选字体目录（不去重，调用方负责）"""
    yield os.path.join(BASE_DIR, "fonts")
    if sys.platform.startswith("linux") or sys.platform.startswith("darwin"):
        yield "/usr/share/fonts"
        yield "/usr/local/share/fonts"
        yield os.path.join(os.path.expanduser("~"), ".fonts")
        yield os.path.join(os.path.expanduser("~"), ".local", "share", "fonts")
    if os.name == "nt":
        yield r"C:\Windows\Fonts"


def discover_font_dirs_and_files():
    """扫描全部字体源，返回 (dirs, files)：
    dirs  = 实际存在的字体目录列表（按优先级）
    files = {basename小写: 绝对路径}，同名文件高优先级源先到先得。
    供 HTMLBox Archive 构建与单文件查找共用。"""
    dirs = []
    files = {}
    for d in _iter_font_dirs():
        if not os.path.isdir(d):
            continue
        dirs.append(d)
        for root, _dirs, names in os.walk(d):
            for n in names:
                if n.lower().endswith(_FONT_EXTS):
                    key = n.lower()
                    if key not in files:
                        files[key] = os.path.join(root, n)
    return dirs, files


def _match_candidate(candidates, files):
    """按候选关键片段在已发现字体里找第一个命中路径"""
    for frag in candidates:
        frag = frag.lower()
        for key, path in files.items():
            if frag in key:
                return path
    return None


_FONT_FILES_CACHE = None


def _font_files():
    global _FONT_FILES_CACHE
    if _FONT_FILES_CACHE is None:
        try:
            _FONT_FILES_CACHE = discover_font_dirs_and_files()[1]
        except Exception:
            _FONT_FILES_CACHE = {}
    return _FONT_FILES_CACHE


def find_font_for_lang(target_lang=None):
    """跨平台按目标语言挑一个字体文件（绝对路径），找不到返回 None。
    优先语言专用无衬线，其次西文伴随，最后 CJK 伴随。"""
    lang = (target_lang or "zh").strip() or "zh"
    files = _font_files()
    if not files:
        return None
    p = _match_candidate(_LANG_FONT_CANDIDATES.get(lang, _LANG_FONT_CANDIDATES["en"]), files)
    if p:
        return p
    p = _match_candidate(_LATIN_CANDIDATES, files)
    if p:
        return p
    return _match_candidate(_CJK_CANDIDATES, files)


def _unique_arc_name(files, path):
    """Archive 内部名：basename 已存在（同名不同文件）时加序号防覆盖"""
    base = os.path.basename(path)
    name = base
    i = 1
    while name.lower() in files:
        stem, ext = os.path.splitext(base)
        name = f"{stem}_{i}{ext}"
        i += 1
    files[name.lower()] = path
    return name


def build_html_font_bundle(target_lang=None):
    """构建 insert_htmlbox 用的字体包：
    {"archive": fitz.Archive, "css": str, "primary": path, "fontfile": path}
    CSS 内含 cad_primary / cad_latin / cad_cjk 三个 @font-face 与统一
    .cadt 工程样式（无衬线栈 + 紧凑字距档 .tight + 阿拉伯语 RTL .rtl）。
    找不到任何字体时返回 None（调用方走 insert_text 兜底）。"""
    if fitz is None:
        return None
    lang = (target_lang or "zh").strip() or "zh"
    files = discover_font_dirs_and_files()[1]
    if not files:
        return None
    primary = _match_candidate(_LANG_FONT_CANDIDATES.get(lang, _LANG_FONT_CANDIDATES["en"]), files)
    if primary is None:
        primary = _match_candidate(_CJK_CANDIDATES, files)
    if primary is None:
        return None
    latin = _match_candidate(_LATIN_CANDIDATES, files) or primary
    cjk = _match_candidate(_CJK_CANDIDATES, files) or primary

    archive = fitz.Archive()
    used = {}
    by_path = {}
    names = {}
    for role, path in (("cad_primary", primary), ("cad_latin", latin), ("cad_cjk", cjk)):
        if path in by_path:
            names[role] = by_path[path]
            continue
        arc_name = _unique_arc_name(used, path)
        try:
            # PyMuPDF 1.25.x treats a string arg in archive.add(str, name) as a
            # document path and raises FzErrorUnsupported on .ttf; pass font bytes.
            with open(path, "rb") as fh:
                archive.add(fh.read(), arc_name)
        except Exception:
            return None
        by_path[path] = arc_name
        names[role] = arc_name

    face_p = "@font-face {font-family: cad_primary; src: url(%s);}" % names["cad_primary"]
    face_l = "@font-face {font-family: cad_latin; src: url(%s);}" % names["cad_latin"]
    face_c = "@font-face {font-family: cad_cjk; src: url(%s);}" % names["cad_cjk"]
    css = "\n".join([
        face_p, face_l, face_c,
        "div.cadt {margin: 0; padding: 0;}",
        ".cadt {font-family: cad_primary, cad_latin, cad_cjk, sans-serif;}",
        # 轻微紧凑字距档：仅轻微超框（约 5%~18%）时启用，保住原图单行形态
        ".cadt.tight {letter-spacing: -0.02em;}",
    ])
    if lang == "ar":
        css += "\n.cadt.rtl {direction: rtl; unicode-bidi: plaintext;}\n"
    return {
        "archive": archive,
        "css": css,
        "primary": primary,
        "fontfile": primary,
        "lang": lang,
        "rtl": lang == "ar",
    }
