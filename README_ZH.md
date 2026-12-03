<div align="center">

# InSituCAD

### CAD 图纸、工程 PDF、Excel 表格与 Word 文档的原位翻译工作台

**严苛字段原位回写。** 译文写回它原来的位置，图线、表格边框、公式与企业术语保持原样。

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

InSituCAD 是一套自托管的翻译工作台，面向需要用另一种语言交付图纸与商务资料、又不想重新绘图或重排版的外贸服务商、工程出海企业、家居与机电制造企业以及跨境团队。它在每个文字所在的位置读取——尺寸标注、图签栏、BOM 单元格、注释、材质卡——并在严格的版面约束下把译文写回原处。

典型任务：施工图与深化图、家具与固装节点大样、五金表与材料表、报价单、安装与操作说明书、产品画册、合同。

## 为什么需要严苛字段原位回写

工程资料经不起通用翻译的折腾。图纸不是连续的段落，而是一组钉在几何上的标注，其中很多用 SHX 单线字绘制，根本没有文字层。报价单也不是文章，而是一张网格，数字、公式和宏都不能动。InSituCAD 把每个文字项当作一个**有固定位置的“字段”**——一个单元格、一个线框、一条挂在引线上的标注——并为每条译文求出恰好放得下的排法。

| | 普通 PDF 机翻 | InSituCAD |
| --- | --- | --- |
| **SHX 单线字**（无文字层） | 文字提取看不见，漏翻或乱码 | 文字层直读 **＋** 滑窗切片 OCR 检测 **＋** 视觉大模型读字，并对符号圆圈做 400 DPI 补检 |
| **落位** | 重排段落，标注偏离引线与单元格 | 每个块的安全区由线框、表格线、图形和邻块求解而来；对齐与旋转继承原图 |
| **尺寸数字与代号** | 可能被覆盖或被“翻译” | 登记为受保护障碍物；译文折行、缩字或错位避开 |
| **擦除** | 在原图上盖白框 | 矢量文字透明擦除；扫描与 SHX 区域按底色填充；框线保留 |
| **字体** | 单一回退字体，衬线与无衬线混排 | 按语种统一无衬线字体链、HarfBuzz 整形、同侪组字号统一 |
| **溢出** | 文字冲出单元格 | 依次收紧字距、等比缩字、定向凝练、碰撞避让 |
| **术语** | 不同批次、不同文件译法不一 | 按翻译方向隔离的术语库；库内词条始终覆盖模型译文 |
| **交付检查** | 无 | 质检报告：覆盖率、溢框、碰撞、过小字号、疑似漏翻 |

InSituCAD 管住的是版面和术语，不能替代人工核对语义——交付前请看质检报告和预览。

## 四种文档模式

| 模式 | 输入 | 输出 | 保持不变 |
| --- | --- | --- | --- |
| **CAD 图纸** | CAD 导出的 PDF（AutoCAD 等） | 原位写回译文的 PDF，另附首页 PNG 预览 | 几何图线、线框、圆圈、尺寸数字、文字颜色、页面与标注旋转 |
| **Excel 表格** | `.xlsx` `.xlsm` `.xls` | 同格式、单元格文字原位替换，另附整表预览（需 Excel） | 图片、合并单元格、字体颜色、行高列宽、公式、VBA |
| **Word 文档** | `.docx` | 可编辑的 `.docx`，另附首页预览（需 Word） | 样式、编号、表格、图片、页眉页脚 |
| **说明书、画册、合同** | 文字型 PDF | 经 BabelDOC 流式排版引擎输出的单语或双语 PDF | 流式版式与插图（表格文字同样翻译） |

## CAD 图纸与工程 PDF

这是 InSituCAD 的核心。输入是 CAD 导出的 PDF——图签栏、明细表、节点标注、注释、BOM 表格、尺寸标注；输出是同一张图，每条标注都已原位翻译。

```
 源 PDF 页面
        |
        v
 [1] 摆正坐标 .......... 页面旋转 (0/90/180/270) 归一化，保存时恢复
        |
        v
 [2] 读字 .............. 文字层直读 ............ +
                        自适应 DPI 切片 OCR .... +--> 翻译单元
                        400 DPI 圆圈补检 ...... +     + 静态框
        |
        v
 [3] 建图 .............. 线框、表格线、图形、圆圈、尺寸数字
        |
        v
 [4] 合块与翻译 ........ 结构化合块 -> 领域提示词 + 上下文 -> 术语库覆写
        |
        v
 [5] 排版 .............. 安全区 -> 折行 -> 缩字 -> 同侪统一 -> 凝练 -> 碰撞避让
        |
        v
 [6] 擦除与回写 ........ 双通道擦除 -> HarfBuzz 按原色渲染
        |
        v
 译文 PDF + 首页预览 + 质检报告
```

### 1. 读字：SHX 单线字不再致盲

- **每页双通道取字。** 真字体文字直接读 PDF 文字层（文本、位置、字号、颜色、书写方向均为精确值）；没有文字层的部分——SHX 单线字、栅格化或扫描页面——由 OCR 定位。与文字层重叠的 OCR 框被丢弃，精确文本永远优先。
- **OCR 必有兜底。** 优先调用可选的远程 PaddleOCR 服务，失败时自动切换到本地 RapidOCR（ONNX Runtime，CPU 运行），不配置任何 OCR 服务也能工作。OCR 文字只作提示，真正读字的是视觉模型。
- **自适应栅格分辨率。** DPI 随图纸物理尺寸变化——长边约 13 英寸以内用 280 DPI，更大的图纸逐步降到 200 DPI 下限——而不是一刀切。
- **滑窗切片 OCR。** 长边超过 2400 px 时按 1800 px 窗口、160 px 重叠切片，重复检出按 IoU、面积交叉占比和中心包含关系合并。
- **符号圆圈补检。** 有墨迹但未检出文字的编号圈与符号（8–36 pt 的圆）用 400 DPI 局部放大片补读，进 / 出 这类圈内单字不再漏掉。
- **视觉大模型一步读译。** 文字裁片拼成带编号的网格图，多模态模型对每张网格一次调用完成读字与翻译。竖排、旋转的裁片原样传入，并要求保留声调符号、大小写与标点。

### 2. 结构：块、单元格与合并守卫

- **全页障碍物地图。** 闭合线框（含无填充描边框）、拼接成长墙的共线表格线、图形轮廓、符号圆圈，以及每一个尺寸数字或代号（61、825、M5、R1.5、1:2），都成为译文不可跨越的障碍物。文字框内部属于 SHX 字形本身的笔画被过滤，不会卡住求解器。矢量对象稀少的扫描图改用栅格直线检测，从像素建图。
- **带守卫的结构化合块。** 断行续写合并为一段，同格内被拆开的片段重新缝合。列表编号、BOM 数量条目（`*2`）、冒号结尾的标签、句尾收行都是断点，绝不合错。跨表格分隔线或不同单元格的块绝不合并，符号圆圈内的文字始终隔离。
- **就近上下文。** 每个块都连同邻近文字一起交给模型，短标和圈内单字按语境翻译：进 挨着 进风口 时译作 *In*，而不是 *Enter*。
- **领域提示词，术语一致。** 内置面向酒店定制家具与室内深化施工图的提示词，要求表格与引线标注使用工程制图的紧凑表达，并要求同一张图内相同术语译法一致。

### 3. 排版：求解，而非猜测

- **逐块安全区。** 闭合单元格内按内边距锁死在格内；开放区域的块向左、右、上、下探测到最近的墙，在限幅内延伸。所有安全区钳制在页面内缩 2.5 pt 的范围内。
- **继承对齐与旋转。** 左对齐、居中或右对齐由原文字行反推；0/90/180/270° 旋转页面与局部旋转的标注在摆正坐标系中处理，写回后显示为水平正读。
- **三级自适应。** 先用原字号；再收紧字距（−0.02 em）；最后等比缩字，下限为原字号的二分之一且不低于 3.5 pt。
- **向下方空白折行。** 右侧受限而下方有空白时，多行文字从原块顶边向下生长，而不是横向挤进图形。
- **同侪组字号统一。** 重复标注、同列条目和同格兄弟项组成同侪组，取统一字号，相邻条目之间不再忽大忽小。
- **定向凝练。** 缩到下限仍溢框的条目，按字符预算重写一次。提示词允许使用通用工程简写（THK、QTY、DIA、TYP），禁止改变含义。
- **碰撞避让。** 译文两两之间、译文与每个尺寸数字之间逐一检查。先小幅错位，再大跨度平移，最后在最大无碰子框内重新排版；仍未解决计入质检报告。
- **从右向左。** 阿拉伯语按 RTL 渲染，注释段落的左右对齐做镜像。

### 4. 擦除与渲染

- **双通道、两阶段擦除。** 矢量文字用透明擦除移除：底纹、色块、线框和圆圈分毫不动。SHX 与扫描区域的擦除框先内缩避开相邻框线与圆圈轮廓，再按探测到的底色填充（先取矢量填充色，取不到再对位图环带取中位色）——灰色表头、彩色单元格上不再出现白色补丁。
- **跨页被裁的表头。** 标题行只露出一部分时，译文居中落在可见条带内。
- **HarfBuzz 整形。** 文字经 MuPDF HTML Box 写入：阿拉伯语 RTL、泰语组合字符、越语声调、中日韩文字均原生整形。
- **每语种一条字体链。** 按目标语言从项目 `fonts/` 目录、Linux 系统字库、Windows 字体中解析出一条无衬线字体栈，字母、数字与单位符号字重字距一致。
- **保留原色。** 蓝色标注译后仍是蓝色：颜色取自文字层，OCR 区域取自字形像素簇。
- **平滑降级。** PyMuPDF 版本不支持 HTML Box 时，自动改用 `insert_text` 写入。

### 5. 交付底气

- **质检报告**（`qa_report`）附在每个任务小结末尾：覆盖率、溢框条目、避让次数与残余碰撞、小于 4 pt 的字号、疑似漏翻、同侪组一致性、圆圈补检次数。
- **文件不膨胀。** PDF 以 `garbage=4` 保存，合并相同的字体流：每种字体文件在整份文档中只嵌入一份，而不是每个文字块一份。
- **预览即所得。** 首页 PNG 在 PDF 写盘之前渲染，与落盘 PDF 首页逐像素一致（测试套件断言）。
- **按页抽翻。** 只翻需要的页，如 `18, 22-25, 81`，输出 PDF 只包含这些页。
- **计量。** 每个任务的 Token 用量与费用，以及可用时的引擎余额。

## Excel 表格

报价单、BOM、材料表、五金表、价格表。单元格文字是精确数据，不经过 OCR：翻译每个单元格的字符串并写回，文件里的其他内容不动。

| 能力 | 说明 |
| --- | --- |
| **格式** | `.xlsx`、`.xlsm` 与老版 `.xls`。真正的 `.xls`（按文件魔数识别，仅改扩展名也会被认出）在 Windows 上由 Excel 或 WPS 自动转换，在 Linux 上由 LibreOffice 自动转换 |
| **单元格原位翻译** | 逐个文字单元格逐行翻译；多行单元格保持原有行结构。数字、日期与公式绝不改动，译文缺失的单元格保留原文 |
| **版面不动** | 图片、合并单元格、字体颜色、行高、列宽与公式经 openpyxl 回环原样保留；`.xlsm` 的 VBA 工程保留 |
| **WPS 兼容** | WPS 嵌入单元格的图片（`=DISPIMG()` 引用，含老 `.xls` 中存储的）被恢复为标准的锚定图片，离开 WPS 也能正常显示 |
| **图片内文字**（可选，默认开启） | 内嵌图片里的中文——材质卡、尺寸标注图——经 OCR 检出、翻译并原位回填。没有文字的照片逐字节不变，重复图片只处理一次，找不到可靠底色的文字块（例如压在照片上的文字）宁可跳过也不冒险擦除 |
| **重算与预览** | Windows 上装有 Excel 时，由 Excel 重算并另存，缓存结果在只读预览器里也能看到合计；同时导出首张工作表的 PNG 预览。不具备条件时自动跳过 |

已知边界：单元格内的富文本（局部加粗）被摊平为统一格式；图片内文字翻译面向中文源表格，需要 `rapidocr-onnxruntime`；openpyxl 自身无法回环的内容（例如形状和表单控件）不在本工具控制范围内。

## Word 文档

安装与操作说明书、技术规格书、合同。输出是可编辑的 `.docx`，不是 PDF。

- **覆盖范围。** 按文档顺序的段落、表格（含嵌套）、页眉页脚。
- **格式不动。** 标题样式、编号、表格与图片经 python-docx 回环保留，只替换文字块（run）内的文本。
- **加粗标签保留。** 以冒号结尾的标签（如 注意：、解决方法：）开头的段落，拆成标签与正文两个单位，各自按原格式写回。
- **编号语言中立化。** 自动编号定义里的中文字面量（第N节 → N）被剥除，译文标题不再带中文前缀。
- **不出现空段。** 译文缺失的单位保留原文。
- **预览。** 装有 Word 的 Windows 主机上导出首页 PNG 预览。

## 说明书、画册与合同 PDF

面向文字型文档——宣传册、说明书、产品画册、合同——InSituCAD 用当前引擎的 OpenAI 兼容凭据驱动 [BabelDOC](https://github.com/funstory-ai/BabelDOC) 流式排版引擎。

- **两种输出版式：** 单语（仅目标语言）或双语（原文与译文对照呈现）。
- **保留版式的流式排版。** 调用参数为 `--lang-in auto`、`--translate-table-text`、`--split-short-lines`、`--skip-scanned-detection` 与 `--no-watermark`。
- **源语言**由 BabelDOC 自动识别；目标语言取工作台中所选。
- **此模式不计量。** BabelDOC 任务不报告 Token 用量与费用。
- **前提：** `babeldoc` 需安装在项目的 `venv` 中（Windows 布局），见快速开始。

## 团队治理

- **自带模型。** 任何接受图片输入的 OpenAI 兼容 `/chat/completions` 接口——云端服务或部署在自己网络里的模型都可以。每个引擎启用前必须通过一次真实识图验证，纯文本模型会被拒绝。
- **热切换不伤任务。** 任务开始时锁定引擎，排队中途切换不影响进行中的任务。每个引擎可选开启 `thinking: {type: disabled}`，让 GLM 类推理模型在这类结构化任务上提速。
- **费用可见。** 每个任务的 Token 用量与费用、各引擎的输入输出单价、支持 DeepSeek 格式余额接口的引擎余额，以及设置页的累计消耗。
- **术语库即管控点。** 分类词条、使用次数自动累计、JSON/CSV 导入导出。词条按目标语言隔离，中文项目审定的译法不会串进俄语项目。库内词条始终覆盖模型译文，每条新译文自动沉淀，词库随任务增长。
- **项目记录。** 每个任务（包括失败的）都写入 `task_history.json`（保留最近 500 条），含引擎、语言、费用与输出文件。可按状态筛选、按项目名或文件名搜索、重新打开或下载已完成成果。
- **局域网零安装共享。** 一台主机通过 `http://<局域网IP>:7860` 供全公司使用，同事只需要浏览器。
- **工作台界面。** 拖拽上传、实时进度日志、PDF 多页预览、一键下载，目标语言按浏览器记住。

## 目标语言

| 代码 | 语言 | 说明 |
| --- | --- | --- |
| `zh` | 简体中文 | 默认目标语言 |
| `zh-TW` | 繁体中文 | |
| `en` | 英语 | |
| `ja` | 日语 | |
| `ko` | 韩语 | |
| `vi` | 越南语 | 声调符号保留 |
| `th` | 泰语 | 实验性（界面中已标注） |
| `ar` | 阿拉伯语 | 实验性（界面中已标注）；RTL 渲染，注释段落对齐镜像 |
| `ru` | 俄语 | 西里尔字母 |
| `fr` `de` `es` `it` `pt` | 法语、德语、西班牙语、意大利语、葡萄牙语 | |
| `id` `tr` | 印尼语、土耳其语 | |

**源语言**只要所选模型读得懂即可，无需设置：模型逐条报告语种，任务取多数票。

## 快速开始

**环境要求**

- Python 3.12——项目开发与测试所用版本；Windows 或 Linux。
- 可选，装有 Office 的 Windows（Excel 与 Word；转换 `.xls` 用 WPS 也可以）：公式重算、整表与整页预览、经 COM 转换 `.xls`。
- 可选，Linux：LibreOffice，用于转换老版 `.xls`。
- 可选：[BabelDOC](https://github.com/funstory-ai/BabelDOC)，用于文档模式。
- 字体从系统字库自动查找（Windows 的 SimHei、微软雅黑；Linux 的 Noto Sans CJK、思源黑体、文泉驿等）。把额外的 `.ttf` / `.otf` / `.ttc` 放进 `server.py` 同级的 `fonts/` 目录可优先使用。

### 安装

```bash
git clone https://github.com/u1366383566-cmd/InSituCAD.git
cd InSituCAD
python -m venv venv
# Windows: venv\Scripts\activate      Linux: source venv/bin/activate

# 核心：Web 服务 + CAD 管线
pip install fastapi uvicorn python-multipart pymupdf numpy opencv-python pillow requests rapidocr-onnxruntime
# Excel 与 Word 模式
pip install openpyxl python-docx olefile
# 仅 Windows 且装有 Office：公式重算、预览、老版 .xls 转换
pip install pywin32
# 可选：文档模式（说明书、画册、合同）
pip install babeldoc
```

无桌面的 Linux 服务器上，`opencv-python-headless` 可直接替代 `opencv-python`。

### 配置

```bash
# Windows
copy config.example.json config.json
# Linux
cp config.example.json config.json
```

在 `config.json` 中填入某个 OpenAI 兼容多模态引擎的 `base_url`、`api_key` 与 `vision_model`；也可以稍后在网页界面「设置 → 翻译引擎」中添加，每个引擎启用前都会自动做一次真实识图验证。

### 启动

```bash
python server.py
```

打开 `http://127.0.0.1:7860`。同一网络中的同事访问 `http://<局域网IP>:7860`，启动时会打印实际地址。Windows 上也可以直接双击 `启动翻译工作台.bat`：脚本会激活 `venv`、启动服务，并在端口就绪后自动打开浏览器。

1. 选择模式：**CAD 图纸**、**说明书画册**、**Excel 表格** 或 **Word 文档**。
2. 选择**目标语言**；图纸模式可填写**页面范围**（如 `18, 22-25, 81`，留空翻全本）。
3. 点击**开始翻译**。在进度日志中跟踪任务，完成后查看**译文预览**并**下载译文**。

### 命令行

`cad_pdf_translator.py` 不依赖 Web 服务，直接运行同一套管线：

```bash
# CAD 图纸：只翻第 18、22-25、81 页，译入英语
python cad_pdf_translator.py drawing.pdf out/drawing_en.pdf "18,22-25,81" en

# 整本表格或文档（无页码参数）
python cad_pdf_translator.py quotation.xlsx out/quotation_en.xlsx en
python cad_pdf_translator.py manual.docx out/manual_en.docx en
```

位置参数依次为 `输入 [输出] [页码范围] [目标语言]`；输入为 `.xlsx` / `.xlsm` / `.docx` 时省略页码范围。不指定输出路径时，结果保存在 `output/` 下并带语言后缀。

## 配置项参考

`config.json` 与 `config.example.json` 字段相同。

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `providers` | 是 | 引擎列表 |
| `providers[].id` | 是 | 引擎唯一标识 |
| `providers[].name` | 是 | 显示名称 |
| `providers[].base_url` | 是 | OpenAI 兼容接口根路径；程序会拼接 `/chat/completions` |
| `providers[].api_key` | 是 | 该引擎的密钥；只保存在本地 `config.json` 中 |
| `providers[].vision_model` | 是 | 模型名；必须支持图片输入 |
| `providers[].price_in` / `price_out` | 否 | 输入 / 输出单价（每百万 Token），用于计算单任务费用（按人民币显示） |
| `providers[].balance_url` | 否 | 余额查询地址（DeepSeek 格式） |
| `providers[].disable_thinking` | 否 | 发送 `thinking: {type: disabled}`（GLM 类推理模型） |
| `active_provider` | 是 | 当前启用的引擎 id |
| `ocr_api_url` | 否 | 远程 PaddleOCR 检测服务地址 |
| `deepseek_api_key` | 否 | 旧版单密钥字段，为兼容保留；也可通过环境变量 `DEEPSEEK_API_KEY` 提供 |

最小示例（仅为占位符）：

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

**远程 OCR 服务。** `ocr_api_url` 为可选项，用于提高文字框检出率；不配置时由本地 RapidOCR 接管。服务接收一个 `POST` 请求，页面 PNG 以 multipart 字段 `file` 上传，返回该图像像素坐标系下的文字框：

```json
{"blocks": [{"box": [[x1, y1], [x2, y2], [x3, y3], [x4, y4]], "text": "...", "confidence": 0.98}]}
```

也可以按此格式接入自行部署的 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 服务。

## 输出文件

所有成果写入 `output/`。文件名中的语言名为中文（例如 `_专业英语版`、`_英语译文版`）。

| 模式 | 输出 | 预览 |
| --- | --- | --- |
| CAD 图纸 | `<原名>_专业<语言>版.pdf` | `<原名>_专业<语言>版_preview.png`（首页，150 DPI） |
| 文档·单语 | `<原名>_<语言>译文版.pdf` | 浏览器内 PDF.js 预览 |
| 文档·双语 | `<原名>_<语言>双语对照版.pdf` | 浏览器内 PDF.js 预览 |
| Excel | `<原名>_<语言>译文版.xlsx` 或 `.xlsm` | `<原名>_<语言>译文版_preview.png`（首张工作表；需 Excel） |
| Word | `<原名>_<语言>译文版.docx` | `<原名>_<语言>译文版_preview.png`（首页；需 Word） |

对已有译文再次翻译时，会替换旧的语言后缀，而不会叠加新的后缀。

## 项目结构

```
InSituCAD/
├── server.py                  # FastAPI 服务：任务、引擎、术语库、项目记录、下载
├── cad_pdf_translator.py      # CAD 管线 + Excel (process_xlsx) + Word (process_docx) + 命令行
├── cad_fonts.py               # 跨平台无衬线字体链；HTML Box 渲染用的 @font-face 字体包
├── cad_layout.py              # 障碍物地图、结构化合块、安全区、文字排版、同侪组
├── cad_qa.py                  # 自适应切片 OCR、碰撞避让、定向凝练、HTML 渲染、质检报告
├── wps_cell_images.py         # 把 WPS 嵌入单元格图片 (DISPIMG) 恢复为可移植的标准图片
├── web/index.html             # 单页工作台界面
├── tests/                     # 74 项 unittest 回归测试
│   ├── test_cad_layout_upgrade.py
│   ├── test_clipped_header.py
│   ├── test_linux_xls_conversion.py
│   ├── test_translation_layout.py
│   └── test_wps_cell_images.py
├── design-system/             # 界面设计规范
├── config.example.json        # 配置模板
├── 启动翻译工作台.bat          # Windows 一键启动脚本
├── 使用说明.txt                # 终端用户使用说明
├── README.md                  # English README
└── README_ZH.md               # 本文件（简体中文）
```

运行时自动生成、已被 `.gitignore` 排除：`config.json`（密钥）、`翻译缓存_deepseek.json`（术语库，虽是历史命名但由所有引擎共用）、`task_history.json`（项目记录）、`output/`（翻译成果）、`uploads/`（上传暂存）。

## 安全与隐私

- **密钥留在本地。** API 密钥只存在于 `config.json` 或环境变量 `DEEPSEEK_API_KEY`。`config.json` 已被 `.gitignore` 排除，密钥在接口与界面中脱敏显示，代码中没有硬编码密钥。
- **中间没有第三方服务商。** 文件在你的主机上处理。发往外部的只有文本（图纸则是文字区域的裁剪图），目的地只有你配置的模型接口，以及设置了的话你的 OCR 接口。把引擎指向自建的内网模型，即可全程不出内网。
- **同源服务。** 前端与 API 由同一进程、同一端口提供，未启用 CORS，第三方网页无法读取接口响应。
- **路径处理。** 下载与预览接口对文件名做 `basename` 加 `realpath` 双重校验，杜绝路径穿越；上传文件名落盘前先清洗。
- **没有内置登录。** 服务监听 `0.0.0.0:7860`，没有用户账号体系。请只在可信网络中运行，或在对外开放前置于带鉴权的反向代理之后。
- **文档模式。** BabelDOC 以子进程运行，引擎密钥通过命令行参数传入，在主机的进程列表中可见。
- **前端 CDN。** 网页界面的 Tailwind CSS 与 PDF.js 从公共 CDN 加载，浏览器需能访问 `cdn.tailwindcss.com` 与 `cdnjs.cloudflare.com`。

## 已知边界

- 图纸输入为 **PDF**。不读取 DWG/DXF，请先在 CAD 中导出 PDF。
- 网页界面**仅有中文**。
- **泰语与阿拉伯语**目标在界面中标注为实验性。
- 不支持老版 **`.doc`**，请先另存为 `.docx`。Word 文本框与 SmartArt 内的文字不翻译；混合格式的段落整体翻译（段内局部字体差异被摊平）。
- Excel：单元格内富文本被摊平；图片内文字翻译只处理**中文**源表格。
- 依赖 Office 的步骤（Excel 重算与预览、Word 预览、Windows 上的 `.xls` 转换）需要装有 Excel 与 Word 的 Windows（仅转换 `.xls` 时 WPS 即可），其他环境自动跳过。
- 文档模式需要把 BabelDOC 装在项目的 `venv` 中（Windows venv 布局）。
- 图纸提示词内置为酒店定制家具与室内深化施工图领域，界面中不可编辑；领域不同请调整 `cad_pdf_translator.py`。
- 译文来自你所配置的模型。交付前请核对质检报告与预览。

## 测试

```bash
python -m unittest discover -s tests -v
```

共 74 项测试，覆盖排版引擎、字体链、擦除与渲染、多语种与旋转输出、字体流去重、预览一致性以及 Excel 图片处理。模型与 OCR 调用均为模拟，无需 API 密钥即可运行。其中一项——经 LibreOffice 转换老版 `.xls`——只在装有 LibreOffice 的 Linux 上执行，其他环境跳过。

## 许可

本仓库暂未附带许可证文件。再分发或商用前请联系维护者。
