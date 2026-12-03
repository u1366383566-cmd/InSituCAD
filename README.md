<div align="center">

# InSituCAD

### In-place translation workbench for CAD drawings, engineering PDFs, Excel workbooks and Word documents

**Strict-field write-back.** Translations are written back into the field they came from,
so geometry lines, table borders, formulas and approved terminology stay intact.

[English](README.md) | [简体中文](README_ZH.md)

<br>

![Python](https://img.shields.io/badge/Python-3.12%20tested-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/built%20with-FastAPI-009688)
![PyMuPDF](https://img.shields.io/badge/PyMuPDF-1.25-00A986)
![HarfBuzz](https://img.shields.io/badge/text%20shaping-HarfBuzz-7C3AED)
![Languages](https://img.shields.io/badge/target%20languages-16-2563EB)
![Tests](https://img.shields.io/badge/tests-74-16A34A)
![Deployment](https://img.shields.io/badge/deployment-self--hosted%20%7C%20on--premises-0891B2)
![Web UI](https://img.shields.io/badge/web%20UI-Chinese-F59E0B)
![License](https://img.shields.io/badge/license-not%20declared-6B7280)

[![Stars](https://img.shields.io/github/stars/u1366383566-cmd/InSituCAD?style=social)](https://github.com/u1366383566-cmd/InSituCAD)
[![Last commit](https://img.shields.io/github/last-commit/u1366383566-cmd/InSituCAD)](https://github.com/u1366383566-cmd/InSituCAD/commits/main)

</div>

InSituCAD is a self-hosted workbench for teams that must deliver drawings and business
documents in another language **without redrawing or reformatting them**: export-oriented
manufacturers, engineering and interior-detailing studios, trading companies and
localization vendors. It reads each label where it sits — dimension callouts, title
blocks, BOM cells, notes, material cards — and writes the translation back into the same
place under strict layout constraints.

Typical jobs: construction and shop drawings, furniture and cabinetry detail drawings,
hardware and material schedules, quotations, installation and operation manuals, product
catalogs, contracts.

## Why strict-field write-back

Engineering documents do not survive generic translation. A drawing is not a stream of
paragraphs: it is a set of labels pinned to geometry, and many of them are plotted as SHX
stroke fonts that leave no text layer at all. A quotation is not prose: it is a grid of
cells whose numbers, formulas and macros must not move. InSituCAD treats every text item as
a **field with a fixed home** — a cell, a frame, a label anchored to its leader — and solves
each translation to fit that home.

| | Typical PDF machine translation | InSituCAD |
| --- | --- | --- |
| **SHX stroke-font text** (no text layer) | Invisible to text extraction; left untranslated or garbled | Text-layer direct read **plus** sliced OCR box detection **plus** vision-LLM reading, with a 400 DPI re-check inside symbol circles |
| **Placement** | Re-flows paragraphs; labels drift away from leaders and cells | Each block gets a safe zone solved from frames, table lines, graphics and neighbors; alignment and rotation are inherited from the source |
| **Dimension numbers and codes** | Can be overwritten or "translated" | Registered as protected obstacles; translations wrap, shrink or shift away from them |
| **Erasing** | White boxes stamped over the original | Transparent redaction for vector text; background-matched fill for scanned and SHX regions; frame lines preserved |
| **Typography** | One fallback font, mixed serif and sans | Unified sans-serif chain per language, HarfBuzz shaping, peer-group font-size harmonization |
| **Overflow** | Text spills out of its cell | Tight tracking, proportional shrink, targeted condensing and collision avoidance, in that order |
| **Terminology** | Varies between runs and documents | Direction-aware term base; stored entries always override the model |
| **Deliverable check** | None | QA report: coverage, overflow, collisions, tiny fonts, suspected misses |

InSituCAD enforces layout and terminology. It does not replace a human check of meaning —
read the QA report and the preview before delivery.

## Four document modes

| Mode | Input | Output | What stays intact |
| --- | --- | --- | --- |
| **CAD drawings** | PDF exported from CAD (AutoCAD and others) | PDF with translations written back in place, plus first-page PNG preview | Geometry, frames, circles, dimension numbers, text color, page and label rotation |
| **Excel workbooks** | `.xlsx` `.xlsm` `.xls` | Same format with cell text replaced, plus sheet preview (Excel required) | Images, merged cells, fonts and colors, row heights and column widths, formulas, VBA |
| **Word documents** | `.docx` | Editable `.docx`, plus first-page preview (Word required) | Styles, numbering, tables, images, headers and footers |
| **Manuals, catalogs, contracts** | Text PDFs | Monolingual or bilingual PDF through the BabelDOC flow-layout engine | Flow layout and illustrations (table text is translated as well) |

## CAD drawings and engineering PDFs

The heart of InSituCAD. Input is the PDF that CAD exports — title blocks, schedules,
detail callouts, notes, BOM tables, dimension strings. Output is the same drawing with every
label translated in place.

```
 source PDF page
        |
        v
 [1] Upright frame ...... page rotation (0/90/180/270) normalized, restored on save
        |
        v
 [2] Read the text ...... text-layer direct read ....... +
                          adaptive-DPI sliced OCR ....... +--> translation units
                          400 DPI circle re-check ...... +     + static boxes
        |
        v
 [3] Map the page ....... frames, table lines, graphics, circles, dimension numbers
        |
        v
 [4] Group & translate .. structural blocks -> domain prompt + context -> term base override
        |
        v
 [5] Fit ................ safe zone -> wrap -> shrink -> harmonize -> condense -> avoid collisions
        |
        v
 [6] Erase & write back .. two-channel erase -> HarfBuzz rendering in the original color
        |
        v
 translated PDF + first-page preview + QA report
```

### 1. Reading: never blind to SHX text

- **Two text channels per page.** True-font text is read straight from the PDF text layer
  (exact text, position, size, color and writing direction). Everything without a text
  layer — SHX stroke fonts, rasterized or scanned sheets — is located by OCR. Overlapping
  OCR boxes are discarded, so exact text always wins.
- **OCR with a guaranteed fallback.** An optional remote PaddleOCR service is tried first;
  local RapidOCR (ONNX Runtime, CPU) takes over automatically, so detection works with no
  OCR service at all. OCR text is only a hint: the vision model reads the pixels.
- **Adaptive raster resolution.** DPI follows the physical sheet size — 280 DPI on sheets up
  to about 13 inches on the long side, tapering to a floor of 200 DPI on larger sheets —
  instead of one fixed value for everything.
- **Sliding-window sliced OCR** for large sheets: when the long edge exceeds 2400 px the page
  is tiled into 1800 px windows with 160 px overlap, and duplicate detections are merged by
  IoU, overlap ratio and center containment.
- **Symbol-circle re-check.** Numbered bubbles and marks (8–36 pt circles that hold ink but
  no detected text) are re-read from a 400 DPI crop, so single-character labels such as
  进 / 出 are not missed.
- **Vision-LLM read-and-translate.** Text crops are tiled into numbered grids; the multimodal
  model reads and translates every crop of a grid in one call. Rotated and vertical crops are
  passed as they appear, and the model is asked to preserve diacritics, case and punctuation.

### 2. Structure: blocks, cells and merge guards

- **Full-page obstacle map.** Closed frames (including unfilled stroked boxes), collinear
  table lines merged into long walls, graphic outlines, symbol circles and every dimension
  number or code (61, 825, M5, R1.5, 1:2) become obstacles that a translation may not cross.
  Strokes belonging to SHX glyphs inside a text box are filtered out so they cannot jam the
  solver. On scanned sheets with few vector objects, a raster line-detection fallback builds
  the map from pixels.
- **Structural grouping with guards.** Continuation lines are merged into one paragraph;
  fragments split inside the same cell are stitched back together. List numbers, BOM quantity
  entries (`*2`), colon-ended labels and sentence-final lines act as break points and are
  never merged. Nothing is merged across a table divider or into a different cell, and text
  inside a symbol circle is always isolated.
- **Context where it matters.** Every block is sent to the model with its neighboring text as
  context, so short labels and in-circle characters are translated in place: 进 next to
  进风口 becomes *In*, not *Enter*.
- **Domain prompt, consistent terms.** The built-in prompt addresses custom-furniture and
  interior-detailing construction drawings, asks for drawing-style compact wording in tables
  and callouts, and requires identical terms on one sheet to be translated identically.

### 3. Layout: solved, not guessed

- **Safe zone per block.** In a closed cell the zone is locked inside the cell with padding.
  In open space the block probes left, right, up and down to the nearest wall and may extend
  within a capped reach. Every zone is clamped to the page with a 2.5 pt margin.
- **Alignment and rotation inherited.** Left, center or right alignment is inferred from the
  source lines. Pages rotated 0/90/180/270° and individually rotated annotations are
  processed in an upright frame and written back reading upright.
- **Three-level fit.** Natural size first; then tight letter-spacing (−0.02 em); then
  proportional shrink down to a floor of half the natural size, never below 3.5 pt.
- **Wrap downward into blank space.** When the right-hand side is tight and there is room
  below, multi-line text grows downward from the original top edge instead of pushing
  sideways into the drawing.
- **Peer-group harmonization.** Repeated labels, same-column entries and sibling items in one
  cell form a peer group and receive one common font size, so sizes do not jump between
  neighbors.
- **Targeted condensing.** Entries still overflowing at the floor are rewritten once under a
  character budget. The prompt allows standard drawing abbreviations (THK, QTY, DIA, TYP) and
  forbids changes of meaning.
- **Collision avoidance.** Translations are checked pairwise and against every dimension
  number. Overlaps are resolved by a small shift, then a larger relocation, then a refit
  inside the largest free sub-rectangle; anything left over is counted in the QA report.
- **Right-to-left.** Arabic targets are rendered RTL, with left/right alignment mirrored for
  note paragraphs.

### 4. Erasing and rendering

- **Two-channel, two-stage erase.** Vector text is removed by transparent redaction: fills,
  tints, frames and circles are untouched. SHX and scanned regions are erased with a
  rectangle shrunk clear of adjacent frame lines and circle outlines and filled with the color
  probed underneath (vector fill first, ring-median sampling of the bitmap second) — no white
  patches on gray headers or colored cells.
- **Headers clipped by page breaks.** When only part of a title row is visible, its
  translation is centered in the visible band.
- **HarfBuzz shaping.** Text is written through MuPDF's HTML box: Arabic RTL, Thai combining
  marks, Vietnamese tone marks and CJK are shaped natively.
- **One font chain per language.** A sans-serif stack is resolved per target language from the
  project `fonts/` folder, Linux system font directories and Windows fonts, so letters,
  digits and unit symbols share one weight and spacing.
- **Original color kept.** Blue annotations come out blue; color is taken from the text layer
  or, for OCR regions, from the pixel cluster of the glyphs.
- **Graceful fallback.** On PyMuPDF builds without HTML box support, text is written with
  `insert_text` instead.

### 5. Deliverable confidence

- **QA report** appended to each task summary: coverage, overflow items, nudges and residual
  collisions, fonts under 4 pt, suspected untranslated text, peer-group uniformity and circle
  re-checks.
- **Compact files.** PDFs are saved with `garbage=4`, which merges identical font streams:
  each distinct font file is embedded once per document instead of once per text block.
- **Exact preview.** The first-page PNG is rendered before the PDF is written and is
  pixel-identical to the first page of the saved file (asserted by the test suite).
- **Page-range jobs.** Translate only the pages you need — `18, 22-25, 81` — and get back a
  PDF containing just those pages.
- **Accounting.** Token usage and cost per task, plus the engine balance where available.

## Excel workbooks

Quotations, BOMs, material and hardware schedules, price lists. Cell text is exact data, so
no OCR is involved: the string of each cell is translated and written back, and nothing else
in the file is edited.

| Capability | Detail |
| --- | --- |
| **Formats** | `.xlsx`, `.xlsm` and legacy `.xls`. A real `.xls` (detected by file magic, even when renamed) is converted automatically by Excel or WPS on Windows and by LibreOffice on Linux |
| **In-place cell translation** | Every line of every text cell; multi-line cells keep their line structure. Numbers, dates and formulas are never touched, and a cell whose translation is missing keeps its source text |
| **Layout untouched** | Images, merged cells, fonts and colors, row heights, column widths and formulas survive the openpyxl round-trip; VBA projects in `.xlsm` are kept |
| **WPS compatibility** | WPS in-cell pictures (`=DISPIMG()` references, including those stored in old `.xls` files) are restored as standard anchored pictures that open correctly outside WPS |
| **Text inside images** (optional, on by default) | Chinese text inside embedded images — material cards, dimension callouts — is detected by OCR, translated and refilled in place. Photos without text stay byte-identical, repeated images are processed once, and a text block without a reliable background color (for example text on a photo) is skipped rather than risk a poor erase |
| **Recalculation and preview** | On Windows with Excel installed, the workbook is recalculated and re-saved by Excel so cached formula results appear in read-only viewers, and a PNG preview of the first sheet is exported. Skipped automatically elsewhere |

Known boundaries: rich text inside a cell (partly bold) is flattened to one format;
text-in-image translation covers Chinese source sheets and needs `rapidocr-onnxruntime`;
whatever openpyxl itself cannot round-trip (for example shapes and form controls) is outside
this tool's control.

## Word documents

Installation and operation manuals, technical specifications, contracts. The output is an
editable `.docx`, not a PDF.

- **Coverage.** Paragraphs in document order, tables including nested ones, and headers and
  footers.
- **Formatting untouched.** Heading styles, numbering, tables and images are preserved by the
  python-docx round-trip; only run text is replaced.
- **Bold labels kept.** A paragraph that starts with a colon-ended label (注意：, 解决方法：)
  is split into label and body, and each is written back in its own formatting.
- **Language-neutral numbering.** CJK literals inside automatic numbering definitions
  (第N节 → N) are stripped, so translated headings are not prefixed with Chinese text.
- **No empty paragraphs.** A unit whose translation is missing keeps its source text.
- **Preview.** With Word installed (Windows), the first page is exported as a PNG preview.

## Manuals, catalogs and contract PDFs

For text documents — brochures, manuals, catalogs, contracts — InSituCAD drives the
[BabelDOC](https://github.com/funstory-ai/BabelDOC) flow-layout engine with the active
engine's OpenAI-compatible credentials.

- **Two output layouts:** monolingual (target language only) or bilingual (source and
  translation shown together for comparison).
- **Layout-preserving flow layout.** BabelDOC is invoked with `--lang-in auto`,
  `--translate-table-text`, `--split-short-lines`, `--skip-scanned-detection` and
  `--no-watermark`.
- **Source language** is detected automatically by BabelDOC; the target is the language
  selected in the workbench.
- **No accounting in this mode.** Token usage and cost are not reported for BabelDOC jobs.
- **Requirement:** `babeldoc` installed into the project's `venv` (Windows layout) — see
  Quick start.

## Team governance

- **Bring your own model.** Any OpenAI-compatible `/chat/completions` endpoint that accepts
  images — a cloud service or a model hosted on your own network. Each engine must pass a
  live vision test before it can be activated; text-only models are rejected.
- **Hot-switching without casualties.** A task locks its engine when it starts, so switching
  engines mid-queue never affects running jobs. An optional per-engine switch sends
  `thinking: {type: disabled}` to speed up GLM-style reasoning models on these structured
  tasks.
- **Cost visibility.** Token usage and cost per task, per-engine input and output prices, the
  account balance for engines that expose a DeepSeek-format balance endpoint, and cumulative
  spend in the settings panel.
- **Terminology base as a control point.** Categorized terms with usage counters and JSON/CSV
  import and export. Keys are isolated per target language, so an entry approved for Chinese
  never leaks into a Russian job. Stored entries always override the model, and every new
  translation is captured automatically, so the base grows with each job.
- **Project history.** Every task, including failures, is written to `task_history.json`
  (latest 500 records) with engine, language, cost and output file. Filter by status, search
  by project or file name, re-open or download finished results.
- **Zero-install LAN sharing.** One host serves the whole office at `http://<lan-ip>:7860`;
  colleagues only need a browser.
- **Workbench UI.** Drag-and-drop upload, live progress log, multi-page PDF preview,
  one-click download, and a target language remembered per browser.

## Target languages

| Code | Language | Notes |
| --- | --- | --- |
| `zh` | Simplified Chinese | Default target |
| `zh-TW` | Traditional Chinese | |
| `en` | English | |
| `ja` | Japanese | |
| `ko` | Korean | |
| `vi` | Vietnamese | Tone marks preserved |
| `th` | Thai | Experimental (labeled so in the UI) |
| `ar` | Arabic | Experimental (labeled so in the UI); RTL rendering with mirrored alignment for note paragraphs |
| `ru` | Russian | Cyrillic |
| `fr` `de` `es` `it` `pt` | French, German, Spanish, Italian, Portuguese | |
| `id` `tr` | Indonesian, Turkish | |

The **source language** can be anything your chosen model can read. It needs no setting: the
model reports it for each text item and the task takes the majority vote.

## Quick start

**Requirements**

- Python 3.12 — the version the project is developed and tested on; Windows or Linux.
- Optional, Windows with Office installed (Excel and Word; WPS also works for `.xls`
  conversion): formula recalculation, sheet and page previews, and `.xls` conversion
  through COM.
- Optional, Linux: LibreOffice, to convert legacy `.xls` files.
- Optional: [BabelDOC](https://github.com/funstory-ai/BabelDOC) for the document mode.
- Fonts are found automatically in the system font directories (SimHei and Microsoft YaHei on
  Windows; Noto Sans CJK, Source Han Sans, WenQuanYi and similar on Linux). Drop extra
  `.ttf` / `.otf` / `.ttc` files into a `fonts/` folder next to `server.py` to override.

### Install

```bash
git clone https://github.com/u1366383566-cmd/InSituCAD.git
cd InSituCAD
python -m venv venv
# Windows: venv\Scripts\activate      Linux: source venv/bin/activate

# Core: web service + CAD pipeline
pip install fastapi uvicorn python-multipart pymupdf numpy opencv-python pillow requests rapidocr-onnxruntime
# Excel and Word modes
pip install openpyxl python-docx olefile
# Windows only, with Office installed: recalculation, previews, legacy .xls conversion
pip install pywin32
# Optional: document mode (manuals, catalogs, contracts)
pip install babeldoc
```

On a headless Linux server, `opencv-python-headless` is a drop-in replacement for
`opencv-python`.

### Configure

```bash
# Windows
copy config.example.json config.json
# Linux
cp config.example.json config.json
```

Edit `config.json` with the `base_url`, `api_key` and `vision_model` of an
OpenAI-compatible multimodal engine, or add engines later in the web UI under
*设置 → 翻译引擎* (Settings → Translation engines), where each one is verified with a live
vision test.

### Run

```bash
python server.py
```

Open `http://127.0.0.1:7860`. Colleagues on the same network use `http://<lan-ip>:7860` — the
address is printed on startup. On Windows, double-click `启动翻译工作台.bat` instead: it
activates `venv`, starts the service and opens the browser when the port is ready.

1. Pick a mode: **CAD 图纸** (drawing), **说明书画册** (document PDF), **Excel 表格**
   (workbook) or **Word 文档**.
2. Choose the target language (**目标语言**) and, for drawings, an optional page range
   (**页面范围**).
3. Click **开始翻译** (Start). Watch the progress log, check the preview (**译文预览**) and
   download the result (**下载译文**).

The web UI is currently Chinese-language only. A short glossary of the labels you will meet:

| Label | Meaning |
| --- | --- |
| 源文件 / 译文预览 | Source file / translation preview |
| 目标语言 / 页面范围 | Target language / page range (CAD mode only) |
| 输出版式：纯中文译文版 / 中英双语对照 | Output layout: target language only / bilingual (the language follows your selection) |
| 术语库：新建词条 / 导出库 / 导出 CSV | Term base: new term / export JSON / export CSV |
| 项目记录：全部 / 进行中 / 已完成 / 失败 | Project history: all / in progress / completed / failed |
| 设置：翻译引擎 / 账单与余额 / 局域网共享 | Settings: engines / billing and balance / LAN sharing |

### Command line

`cad_pdf_translator.py` runs the same pipelines without the web service:

```bash
# CAD drawing: pages 18, 22-25 and 81, into English
python cad_pdf_translator.py drawing.pdf out/drawing_en.pdf "18,22-25,81" en

# Whole workbook or document (no page range)
python cad_pdf_translator.py quotation.xlsx out/quotation_en.xlsx en
python cad_pdf_translator.py manual.docx out/manual_en.docx en
```

Positional arguments are `input [output] [page range] [target language]`; for `.xlsx` /
`.xlsm` / `.docx` input the page range is omitted. Without an output path the result is
saved under `output/` with the language suffix.

## Configuration reference

`config.json` has the same fields as `config.example.json`.

| Field | Required | Description |
| --- | --- | --- |
| `providers` | yes | Engine list |
| `providers[].id` | yes | Unique engine id |
| `providers[].name` | yes | Display name |
| `providers[].base_url` | yes | OpenAI-compatible API root; `/chat/completions` is appended |
| `providers[].api_key` | yes | Key for that engine; stored only in the local `config.json` |
| `providers[].vision_model` | yes | Model name; must accept image input |
| `providers[].price_in` / `price_out` | no | Input / output price per million tokens, used for per-task cost (displayed in CNY) |
| `providers[].balance_url` | no | Balance endpoint (DeepSeek format) |
| `providers[].disable_thinking` | no | Sends `thinking: {type: disabled}` (GLM-style reasoning models) |
| `active_provider` | yes | Id of the active engine |
| `ocr_api_url` | no | Remote PaddleOCR detection endpoint |
| `deepseek_api_key` | no | Legacy single-key field, kept for compatibility; also read from the `DEEPSEEK_API_KEY` environment variable |

Minimal example (placeholders only):

```json
{
  "providers": [
    {
      "id": "my-engine",
      "name": "My multimodal engine",
      "base_url": "https://your-endpoint.example.com",
      "api_key": "sk-REPLACE_ME",
      "vision_model": "your-vision-model"
    }
  ],
  "active_provider": "my-engine"
}
```

**Remote OCR endpoint.** `ocr_api_url` is optional and improves text-box recall; without it,
local RapidOCR takes over. The service receives a `POST` with the page PNG as multipart field
`file` and answers with boxes in that image's pixel coordinates:

```json
{"blocks": [{"box": [[x1, y1], [x2, y2], [x3, y3], [x4, y4]], "text": "...", "confidence": 0.98}]}
```

A self-hosted [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) service can be plugged in
behind this format.

## Output files

All results are written to `output/`. Language names in file names are Chinese
(for example `_专业英语版`, `_英语译文版`).

| Mode | Output | Preview |
| --- | --- | --- |
| CAD drawings | `<name>_专业<语言>版.pdf` | `<name>_专业<语言>版_preview.png` (first page, 150 DPI) |
| Document, monolingual | `<name>_<语言>译文版.pdf` | PDF.js preview in the browser |
| Document, bilingual | `<name>_<语言>双语对照版.pdf` | PDF.js preview in the browser |
| Excel | `<name>_<语言>译文版.xlsx` or `.xlsm` | `<name>_<语言>译文版_preview.png` (first sheet; Excel required) |
| Word | `<name>_<语言>译文版.docx` | `<name>_<语言>译文版_preview.png` (first page; Word required) |

Re-translating an earlier result replaces the old language suffix instead of stacking a new
one.

## Project layout

```
InSituCAD/
├── server.py                  # FastAPI service: tasks, engines, term base, history, downloads
├── cad_pdf_translator.py      # CAD pipeline + Excel (process_xlsx) + Word (process_docx) + CLI
├── cad_fonts.py               # Cross-platform sans-serif font chain; @font-face bundles for HTML box rendering
├── cad_layout.py              # Obstacle map, block grouping, safe zones, text fitting, peer groups
├── cad_qa.py                  # Adaptive sliced OCR, collision avoidance, condensing, HTML rendering, QA report
├── wps_cell_images.py         # Restores WPS in-cell pictures (DISPIMG) as portable spreadsheet images
├── web/index.html             # Single-page workbench UI
├── tests/                     # 74 unittest regressions
│   ├── test_cad_layout_upgrade.py
│   ├── test_clipped_header.py
│   ├── test_linux_xls_conversion.py
│   ├── test_translation_layout.py
│   └── test_wps_cell_images.py
├── design-system/             # UI design specification
├── config.example.json        # Configuration template
├── 启动翻译工作台.bat           # Windows one-click launcher
├── 使用说明.txt                 # End-user manual (Chinese)
├── README.md                  # This file
└── README_ZH.md               # 简体中文版说明
```

Created at run time and excluded by `.gitignore`: `config.json` (keys),
`翻译缓存_deepseek.json` (term base, shared by all engines despite its legacy name),
`task_history.json` (project history), `output/` (results) and `uploads/` (scratch).

## Security and privacy

- **Keys stay local.** API keys live only in `config.json` or the `DEEPSEEK_API_KEY`
  environment variable. `config.json` is excluded by `.gitignore`, keys are masked in the
  API and UI, and nothing is hardcoded in the code.
- **No vendor in the middle.** Files are processed on your host. Only text — and, for
  drawings, cropped images of text regions — is sent to the model endpoint you configured,
  plus your OCR endpoint if you set one. Point the engine at a model hosted on your own
  network to keep everything on-premises.
- **Same-origin service.** Frontend and API are served by the same process and port; CORS is
  not enabled, so third-party pages cannot read API responses.
- **Path handling.** Download and preview endpoints validate file names with `basename` plus
  `realpath` against the output directory (no path traversal); uploaded file names are
  sanitized before they touch the disk.
- **No built-in login.** The service listens on `0.0.0.0:7860` and has no user accounts. Run
  it on a trusted network, or put it behind a reverse proxy with authentication before
  exposing it further.
- **Document mode.** BabelDOC runs as a child process and receives the engine key on its
  command line, which is visible in the host's process list.
- **Client CDNs.** The web UI loads Tailwind CSS and PDF.js from public CDNs, so browsers
  need access to `cdn.tailwindcss.com` and `cdnjs.cloudflare.com`.

## Known limits

- Input for drawings is **PDF**. DWG/DXF files are not read; export PDF from your CAD system
  first.
- The web UI is **Chinese-language only**.
- **Thai and Arabic** targets are marked experimental in the UI.
- Legacy **`.doc`** files are not supported; save them as `.docx` first. Text inside Word
  text boxes and SmartArt is left untranslated, and mixed-format paragraphs are translated as
  a whole (local font differences inside the paragraph are flattened).
- Excel: rich text inside a cell is flattened; text-in-image translation handles **Chinese**
  source sheets.
- Office-dependent steps (Excel recalculation and preview, Word preview, `.xls` conversion on
  Windows) need Windows with Excel and Word (WPS is enough for `.xls` conversion) and are
  skipped elsewhere.
- The document mode needs BabelDOC installed in the project's `venv` (Windows venv layout).
- The drawing prompt is built in for custom-furniture and interior-detailing drawings and is
  not editable from the UI; adjust it in `cad_pdf_translator.py` if your field differs.
- Translations come from the model you configure. Review the QA report and the preview before
  delivery.

## Tests

```bash
python -m unittest discover -s tests -v
```

74 tests covering the layout engine, font chain, erase and rendering, multi-language and
rotated output, font-stream deduplication, preview fidelity and Excel image handling. Model
and OCR calls are mocked, so the suite runs without an API key. One test — legacy `.xls`
conversion through LibreOffice — is skipped unless it runs on Linux with LibreOffice installed.

## License

No license file is included in this repository yet. Contact the maintainer before
redistributing or commercializing the code.

---

<sub>Keywords: CAD translation · CAD drawing translation · AutoCAD PDF translation · engineering drawing translation · in-place translation · strict-field write-back · SHX font · PDF translation with layout preservation · Excel translation · BOM and quotation translation · Word docx translation · BabelDOC · manual and catalog translation · OCR · PaddleOCR · RapidOCR · vision language model · PyMuPDF · HarfBuzz · FastAPI · terminology management · self-hosted localization · enterprise localization · manufacturing · export documentation</sub>
