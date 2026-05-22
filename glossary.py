"""术语词汇表模块 — 生成独立的 glossary.md 文件。

功能：
- 从术语字典生成 Markdown 格式的词汇表
- 记录每个术语在文档中的出现位置（章节）
- 支持术语按拼音排序
- 同时提供纯文本词汇表（用于 Word 文档插入）
"""

import os
import re
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class GlossaryEntry:
    """单个术语条目"""
    term: str           # 术语名称
    definition: str     # 解释
    sections: list = field(default_factory=list)  # 出现的章节标题列表


def build_glossary_entries(terms_dict: dict, sections: list) -> list:
    """从术语字典和文档结构构建术语条目列表。

    Args:
        terms_dict: {术语: 解释}
        sections: Section 对象列表（来自 pdf_parser）

    Returns:
        GlossaryEntry 列表，按术语拼音/字母排序
    """
    entries = []

    # 构建全文搜索用的位置映射
    section_texts = []
    for i, sec in enumerate(sections):
        heading = sec.heading if hasattr(sec, 'heading') else ''
        text = heading + '\n' + '\n'.join(
            sec.paragraphs if hasattr(sec, 'paragraphs') else []
        )
        section_texts.append((heading or f"第{i+1}部分", text))

    for term, definition in terms_dict.items():
        # 查找术语出现位置
        found_sections = []
        for heading, text in section_texts:
            if term in text:
                found_sections.append(heading if heading else "正文")

        entries.append(GlossaryEntry(
            term=term.strip(),
            definition=definition.strip(),
            sections=found_sections if found_sections else ["全文"],
        ))

    # 按术语排序（中文按 Unicode 码点排序，近似拼音排序）
    entries.sort(key=lambda e: e.term)
    return entries


def generate_glossary_markdown(entries: list, title: str = "术语词汇表") -> str:
    """生成 Markdown 格式的词汇表内容。

    Returns:
        Markdown 格式的词汇表字符串
    """
    lines = [
        f"# {title}",
        "",
        f"> 本文档共收录 {len(entries)} 个专业术语。",
        "",
        "| 术语 | 解释 | 出现章节 |",
        "|------|------|----------|",
    ]

    for entry in entries:
        sections_str = "、".join(entry.sections) if entry.sections else "-"
        # 转义表格中的特殊字符
        term = entry.term.replace('|', '\\|')
        definition = entry.definition.replace('|', '\\|')
        lines.append(f"| {term} | {definition} | {sections_str} |")

    return '\n'.join(lines) + '\n'


def save_glossary(entries: list, output_path: str, doc_title: str = "") -> bool:
    """保存词汇表到 glossary.md 文件。

    Args:
        entries: GlossaryEntry 列表
        output_path: 输出目录路径
        doc_title: 文档标题（用于词汇表标题）

    Returns:
        是否保存成功
    """
    title = f"{doc_title} - 术语词汇表" if doc_title else "术语词汇表"
    content = generate_glossary_markdown(entries, title)

    filepath = os.path.join(output_path, 'glossary.md')
    try:
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)
        return True
    except OSError as e:
        print(f"[Glossary Error] 无法写入文件: {e}")
        return False


def generate_glossary_text(entries: list) -> str:
    """生成纯文本格式的词汇表（用于 Word 文档末尾）。

    Returns:
        纯文本词汇表字符串
    """
    lines = ["术语词汇表", "=" * 40, ""]
    for i, entry in enumerate(entries, 1):
        lines.append(f"{i}. {entry.term}：{entry.definition}")
    return '\n'.join(lines)


def get_term_anchor(term: str) -> str:
    """生成术语的 Markdown 锚点 ID"""
    # 简单处理：取术语并生成安全的锚点
    safe = re.sub(r'[^\w一-鿿]+', '-', term).strip('-').lower()
    return safe if safe else 'term'
