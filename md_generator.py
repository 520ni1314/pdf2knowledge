"""Markdown 文档生成模块 — 生成标准 GFM 格式的 .md 文件。

功能：
- 标准 GFM Markdown 格式
- 表格使用管道语法
- 图片引用：![](images/xxx.png)
- 术语锚点链接：[术语](#术语表)
- 内容摘要用 blockquote
- 自动生成目录锚点
"""

import os
import re
from typing import Optional

from pdf_parser import ParsedDocument, Section, TableInfo, ImageInfo
from glossary import build_glossary_entries, get_term_anchor


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def generate_markdown(
    parsed_doc: ParsedDocument,
    summary: str,
    terms: dict,
    output_path: str,
    config: dict,
) -> str:
    """生成 Markdown 文档。

    Args:
        parsed_doc: 解析后的文档结构
        summary: 内容摘要（可为空）
        terms: 术语字典 {术语: 解释}
        output_path: 输出 .md 文件完整路径
        config: 配置字典

    Returns:
        生成的 .md 文件路径
    """
    lines = []

    display_mode = config.get('term_display_mode', 'footnote')
    term_entries = build_glossary_entries(terms, parsed_doc.sections) if terms else []
    term_index = {entry.term: idx + 1 for idx, entry in enumerate(term_entries)}

    # 1. 文档标题
    lines.append(f"# {parsed_doc.title}")
    lines.append("")

    # 2. 内容摘要
    if summary:
        lines.append("## 内容摘要")
        lines.append("")
        # blockquote 格式
        for line in summary.split('\n'):
            if line.strip():
                lines.append(f"> {line.strip()}")
            else:
                lines.append(">")
        lines.append("")

    # 3. 目录
    lines.append("## 目录")
    lines.append("")
    toc_num = 1
    for sec in parsed_doc.sections:
        if sec.heading:
            anchor = _heading_to_anchor(sec.heading)
            prefix = '  ' * (sec.level - 1) if sec.level > 0 else ''
            lines.append(f"{prefix}- [{sec.heading}](#{anchor})")
    lines.append("")

    # 4. 正文
    footnote_counter = [0]
    footnotes = []

    for sec in parsed_doc.sections:
        _write_section_md(lines, sec, term_index, display_mode, footnote_counter, footnotes)

    # 5. 脚注
    if footnotes and display_mode == 'footnote':
        lines.append("---")
        lines.append("")
        for note_num, term, definition in footnotes:
            lines.append(f"[注{note_num}]: {term}：{definition}")
        lines.append("")

    # 6. 术语表
    if term_entries and display_mode in ('glossary_link', 'both'):
        lines.append("## 术语表")
        lines.append("")
        lines.append("| 术语 | 解释 | 出现章节 |")
        lines.append("|------|------|----------|")
        for entry in term_entries:
            anchor = get_term_anchor(entry.term)
            term_safe = entry.term.replace('|', '\\|')
            defn_safe = entry.definition.replace('|', '\\|')
            sections_str = "、".join(entry.sections) if entry.sections else "-"
            lines.append(f"| <span id=\"{anchor}\">{term_safe}</span> | {defn_safe} | {sections_str} |")
        lines.append("")

    # 7. 图片引用附录
    if parsed_doc.all_images:
        lines.append("## 图片索引")
        lines.append("")
        for img in parsed_doc.all_images:
            lines.append(f"- [{img.filename}](images/{img.filename}) (第{img.page_num}页)")
        lines.append("")

    # 写入文件
    content = '\n'.join(lines)
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else '.', exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(content)

    return output_path


# ---------------------------------------------------------------------------
# 内部函数
# ---------------------------------------------------------------------------

def _heading_to_anchor(heading: str) -> str:
    """将标题转换为 GitHub 风格的锚点"""
    # 去除编号标记，保留核心文字
    h = heading.strip().lower()
    # 保留中文、字母、数字、连字符、空格
    h = re.sub(r'[^\w\s一-鿿-]', '', h)
    h = re.sub(r'\s+', '-', h)
    return h


def _write_section_md(
    lines: list,
    sec: Section,
    term_index: dict,
    display_mode: str,
    footnote_counter: list,
    footnotes: list,
):
    """写入一个章节的 Markdown 内容"""
    if sec.heading:
        level = min(sec.level + 1, 6)  # Markdown 最多 6 级标题
        lines.append(f"{'#' * level} {sec.heading}")
        lines.append("")

    # 段落
    for para_text in sec.paragraphs:
        text = _inject_term_annotations(para_text, term_index, display_mode, footnote_counter, footnotes)
        lines.append(text)
        lines.append("")

    # 表格
    for table_info in sec.tables:
        _write_table_md(lines, table_info)


def _inject_term_annotations(
    text: str,
    term_index: dict,
    display_mode: str,
    footnote_counter: list,
    footnotes: list,
) -> str:
    """在文本中注入术语标注。

    - footnote 模式：术语后添加 [注N] 标记
    - glossary_link 模式：术语包装为 [术语](#术语表) 锚点链接
    - both 模式：同时添加两种标记
    """
    if not term_index or display_mode not in ('footnote', 'glossary_link', 'both'):
        return text

    # 按术语长度降序，优先匹配长术语
    sorted_terms = sorted(term_index.keys(), key=len, reverse=True)

    # 收集所有术语出现位置
    positions = []
    for term in sorted_terms:
        idx = text.find(term)
        while idx >= 0:
            positions.append((idx, idx + len(term), term))
            idx = text.find(term, idx + 1)

    if not positions:
        return text

    positions.sort(key=lambda x: x[0])

    # 去嵌套（短术语在长术语内部时忽略）
    filtered = []
    last_end = 0
    for start, end, term in positions:
        if start >= last_end:
            filtered.append((start, end, term))
            last_end = end

    # 构建结果
    result = []
    cursor = 0
    for start, end, term in filtered:
        result.append(text[cursor:start])

        if display_mode == 'glossary_link':
            anchor = get_term_anchor(term)
            result.append(f'[{term}](#{anchor})')
        elif display_mode == 'footnote':
            footnote_counter[0] += 1
            note_num = footnote_counter[0]
            result.append(f'{term}[^{note_num}]')
            footnotes.append((note_num, term, ''))
        elif display_mode == 'both':
            footnote_counter[0] += 1
            note_num = footnote_counter[0]
            anchor = get_term_anchor(term)
            result.append(f'[{term}](#{anchor})[^{note_num}]')
            footnotes.append((note_num, term, ''))

        cursor = end

    result.append(text[cursor:])
    return ''.join(result)


def _write_table_md(lines: list, table_info: TableInfo):
    """写入 Markdown 表格（管道语法）"""
    if not table_info.rows:
        return

    # 标准化列数
    cols = max(len(row) for row in table_info.rows)
    rows = []
    for row in table_info.rows:
        padded = list(row)
        while len(padded) < cols:
            padded.append('')
        # 转义管道符
        cleaned = [str(c).replace('|', '\\|').replace('\n', ' ') for c in padded]
        rows.append(cleaned)

    if not rows:
        return

    # 标题行（第一行作为表头）
    header = rows[0]
    lines.append('| ' + ' | '.join(header) + ' |')
    lines.append('| ' + ' | '.join(['---'] * cols) + ' |')

    # 数据行
    for row in rows[1:]:
        lines.append('| ' + ' | '.join(row) + ' |')

    lines.append("")
