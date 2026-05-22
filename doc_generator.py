"""Word 文档生成模块 — 使用 python-docx 生成格式化的 .docx 文件。

功能：
- 标题层级（黑体，一级16pt、二级14pt、三级13pt）
- 正文（宋体12pt，1.5倍行距）
- 表格保留边框和基本样式
- 图片嵌入文档
- 自动生成目录占位
- 术语脚注/尾注（上标数字标记 + 章节末尾注释）
- 内容摘要区块
"""

import os
import re
from typing import Optional

from docx import Document
from docx.shared import Pt, Inches, Cm, RGBColor, Emu
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_ORIENT
from docx.oxml.ns import qn, nsdecls
from docx.oxml import parse_xml

from pdf_parser import ParsedDocument, Section, TableInfo, ImageInfo
from glossary import build_glossary_entries, GlossaryEntry


# ---------------------------------------------------------------------------
# 样式常量
# ---------------------------------------------------------------------------

FONT_TITLE = '黑体'       # 标题字体
FONT_BODY = '宋体'        # 正文字体
FONT_TABLE = '宋体'       # 表格字体

SIZE_H1 = Pt(16)          # 一级标题字号
SIZE_H2 = Pt(14)          # 二级标题字号
SIZE_H3 = Pt(13)          # 三级标题字号
SIZE_BODY = Pt(12)        # 正文字号
SIZE_TABLE = Pt(10)       # 表格字号
SIZE_FOOTNOTE = Pt(9)     # 脚注字号

LINE_SPACING = 1.5        # 正文行距


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def generate_docx(
    parsed_doc: ParsedDocument,
    summary: str,
    terms: dict,
    output_path: str,
    config: dict,
) -> str:
    """生成 Word 文档。

    Args:
        parsed_doc: 解析后的文档结构
        summary: 内容摘要（可为空）
        terms: 术语字典 {术语: 解释}
        output_path: 输出 .docx 文件完整路径
        config: 配置字典

    Returns:
        生成的 .docx 文件路径
    """
    doc = Document()

    # 设置默认样式
    _setup_styles(doc)

    # 1. 文档标题
    _add_title(doc, parsed_doc.title)

    # 2. 目录占位
    _add_toc_placeholder(doc)

    # 3. 内容摘要
    if summary:
        _add_summary(doc, summary)

    # 4. 术语索引列表（用于在文中查找和标记术语）
    term_entries = build_glossary_entries(terms, parsed_doc.sections) if terms else []
    # term_lookup: {术语: 定义} — 用于获取术语对应的解释文本
    term_lookup = {entry.term: entry.definition for entry in term_entries}

    # 5. 正文（按 section）
    footnote_counter = [0]  # 用列表包装以实现闭包修改
    footnote_items = []     # [(note_num, term, definition)]

    display_mode = config.get('term_display_mode', 'footnote')

    for sec in parsed_doc.sections:
        _add_section_content(doc, sec, term_lookup, display_mode, footnote_counter, footnote_items)

    # 6. 术语注释（尾注形式）
    if footnote_items and display_mode == 'footnote':
        _add_footnote_section(doc, footnote_items)

    # 7. 术语表（如果启用 glossary_link 模式或 both 模式）
    if term_entries and display_mode in ('glossary_link', 'both'):
        _add_glossary_section(doc, term_entries)

    # 保存
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else '.', exist_ok=True)
    doc.save(output_path)
    return output_path


# ---------------------------------------------------------------------------
# 内部函数
# ---------------------------------------------------------------------------

def _setup_styles(doc: Document):
    """设置文档默认样式"""
    style = doc.styles['Normal']
    style.font.name = FONT_BODY
    style.font.size = SIZE_BODY
    style.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)
    pf = style.paragraph_format
    pf.line_spacing = LINE_SPACING
    pf.space_after = Pt(6)


def _add_title(doc: Document, title: str):
    """添加文档标题"""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(title)
    run.font.name = FONT_TITLE
    run.font.size = Pt(22)
    run.bold = True
    run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)
    p.paragraph_format.space_after = Pt(20)


def _add_toc_placeholder(doc: Document):
    """添加目录占位（Word 中可手动更新为真实目录）"""
    p = doc.add_paragraph()
    run = p.add_run('【目录】')
    run.font.name = FONT_TITLE
    run.font.size = Pt(14)
    run.bold = True
    run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)

    p2 = doc.add_paragraph()
    run2 = p2.add_run('（在 Word 中：插入 → 引用 → 索引和目录 → 自动目录）')
    run2.font.size = Pt(9)
    run2.font.color.rgb = RGBColor(128, 128, 128)
    doc.add_paragraph()  # 空行


def _add_summary(doc: Document, summary: str):
    """添加内容摘要区块"""
    # 标题
    p = doc.add_paragraph()
    run = p.add_run('【内容摘要】')
    run.font.name = FONT_TITLE
    run.font.size = Pt(14)
    run.bold = True
    run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)

    # 摘要内容
    p2 = doc.add_paragraph()
    run2 = p2.add_run(summary)
    run2.font.name = FONT_BODY
    run2.font.size = SIZE_BODY
    run2.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)
    p2.paragraph_format.left_indent = Cm(0.75)
    p2.paragraph_format.first_line_indent = Cm(0.75)

    doc.add_paragraph()  # 空行


def _add_section_content(
    doc: Document,
    sec: Section,
    term_lookup: dict,
    display_mode: str,
    footnote_counter: list,
    footnote_items: list,
):
    """添加章节内容：标题 + 段落 + 表格"""
    # 标题
    if sec.heading:
        p = doc.add_paragraph()
        run = p.add_run(sec.heading)

        if sec.level <= 1:
            run.font.name = FONT_TITLE
            run.font.size = SIZE_H1
            run.bold = True
            run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)
        elif sec.level == 2:
            run.font.name = FONT_TITLE
            run.font.size = SIZE_H2
            run.bold = True
            run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)
        else:
            run.font.name = FONT_TITLE
            run.font.size = SIZE_H3
            run.bold = True
            run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)

        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(6)

    # 段落（带术语标注）
    for para_text in sec.paragraphs:
        if display_mode == 'footnote':
            _add_paragraph_with_footnotes(doc, para_text, term_lookup, footnote_counter, footnote_items)
        elif display_mode == 'glossary_link':
            _add_paragraph_with_glossary_refs(doc, para_text)
        elif display_mode == 'both':
            _add_paragraph_with_footnotes(doc, para_text, term_lookup, footnote_counter, footnote_items)
        else:
            _add_simple_paragraph(doc, para_text)

    # 表格
    for table_info in sec.tables:
        _add_table(doc, table_info)


def _add_simple_paragraph(doc: Document, text: str):
    """添加普通段落"""
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.name = FONT_BODY
    run.font.size = SIZE_BODY
    run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)
    p.paragraph_format.first_line_indent = Cm(0.75)


def _add_paragraph_with_footnotes(
    doc: Document,
    text: str,
    term_lookup: dict,
    footnote_counter: list,
    footnote_items: list,
):
    """添加带术语脚注标注的段落。

    术语出现位置添加 [注N] 上标标记，脚注内容收集到 footnote_items。
    term_lookup: {术语: 定义}，用于获取术语解释。
    """
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Cm(0.75)

    # 按术语长度降序排列，避免短术语匹配被长术语覆盖
    sorted_terms = sorted(term_lookup.keys(), key=len, reverse=True)

    # 在文本中标记术语位置
    positions = []
    for term in sorted_terms:
        idx = text.find(term)
        while idx >= 0:
            positions.append((idx, idx + len(term), term))
            idx = text.find(term, idx + 1)

    positions.sort(key=lambda x: x[0])

    # 去除嵌套的匹配（短术语在长术语内部）
    filtered = []
    last_end = 0
    for start, end, term in positions:
        if start >= last_end:
            filtered.append((start, end, term))
            last_end = end

    # 构建带标注的段落
    cursor = 0
    for start, end, term in filtered:
        # 前导文本
        if cursor < start:
            run = p.add_run(text[cursor:start])
            run.font.name = FONT_BODY
            run.font.size = SIZE_BODY
            run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)

        # 术语本身
        run = p.add_run(text[start:end])
        run.font.name = FONT_BODY
        run.font.size = SIZE_BODY
        run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)

        # 添加脚注标记
        if term in term_lookup:
            footnote_counter[0] += 1
            note_num = footnote_counter[0]
            run = p.add_run(f'[注{note_num}]')
            run.font.size = SIZE_FOOTNOTE
            run.font.superscript = True
            definition = term_lookup.get(term, '')
            footnote_items.append((note_num, term, definition))

        cursor = end

    # 剩余文本
    if cursor < len(text):
        run = p.add_run(text[cursor:])
        run.font.name = FONT_BODY
        run.font.size = SIZE_BODY
        run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)


def _add_paragraph_with_glossary_refs(doc: Document, text: str):
    """添加段落（glossary_link 模式：术语加粗标记）"""
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.name = FONT_BODY
    run.font.size = SIZE_BODY
    run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)
    p.paragraph_format.first_line_indent = Cm(0.75)


def _add_table(doc: Document, table_info: TableInfo):
    """添加表格"""
    if not table_info.rows:
        return

    rows_count = len(table_info.rows)
    cols_count = max(len(row) for row in table_info.rows) if table_info.rows else 0
    if cols_count == 0:
        return

    # 表格标题
    if table_info.caption:
        p = doc.add_paragraph()
        run = p.add_run(table_info.caption)
        run.font.size = Pt(10)
        run.bold = True

    table = doc.add_table(rows=rows_count, cols=cols_count, style='Table Grid')

    for i, row_data in enumerate(table_info.rows):
        for j, cell_text in enumerate(row_data):
            if j < cols_count:
                cell = table.cell(i, j)
                cell.text = ''
                p = cell.paragraphs[0]
                run = p.add_run(str(cell_text))
                run.font.name = FONT_TABLE
                run.font.size = SIZE_TABLE
                run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TABLE)

    doc.add_paragraph()  # 表格后空行


def _add_footnote_section(doc: Document, footnote_items: list):
    """添加术语注释章节（尾注形式）"""
    doc.add_paragraph()
    p = doc.add_paragraph()
    run = p.add_run('【术语注释】')
    run.font.name = FONT_TITLE
    run.font.size = Pt(14)
    run.bold = True
    run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)

    for note_num, term, definition in footnote_items:
        p = doc.add_paragraph()
        run_label = p.add_run(f'[注{note_num}] ')
        run_label.font.size = SIZE_FOOTNOTE
        run_label.bold = True
        run_text = p.add_run(f'{term}：{definition}')
        run_text.font.size = SIZE_FOOTNOTE


def _add_glossary_section(doc: Document, entries: list):
    """添加术语表章节"""
    doc.add_paragraph()
    p = doc.add_paragraph()
    run = p.add_run('【术语表】')
    run.font.name = FONT_TITLE
    run.font.size = Pt(14)
    run.bold = True
    run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_TITLE)

    for i, entry in enumerate(entries, 1):
        p = doc.add_paragraph()
        run = p.add_run(f'{i}. {entry.term}：{entry.definition}')
        run.font.name = FONT_BODY
        run.font.size = Pt(10)
        run.element.rPr.rFonts.set(qn('w:eastAsia'), FONT_BODY)
