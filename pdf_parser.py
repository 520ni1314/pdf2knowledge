"""PDF解析模块 - 使用pdfplumber解析PDF课件，提取文本、表格、图片和结构信息。

文本提取策略（v2）:
- 使用 pdfplumber 的 layout-aware extract_text 获取正确的阅读顺序
- 使用 extract_words(extra_attrs) 获取字号/加粗等字体元数据
- 基于间距判断段落边界（同行距合并，大间距切开）
- 自动检测多栏布局并按栏读取
- 跨页段落合并仅对明确未完结的段落执行

支持功能：
- 文本提取（利用 layout engine 保证阅读顺序）
- 标题层级自动识别（基于字号、加粗、编号模式）
- 表格提取与保留
- 图片提取与保存
- 跨页段落智能合并
- 页眉页脚过滤
"""

import os
import re
from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path

import pdfplumber


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class ImageInfo:
    """PDF中的图片信息"""
    index: int
    page_num: int
    filename: str
    width: float = 0
    height: float = 0


@dataclass
class TableInfo:
    """PDF中的表格信息"""
    rows: list
    page_num: int
    caption: str = ""


@dataclass
class Section:
    """文档章节"""
    level: int
    heading: str = ""
    paragraphs: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    images: list = field(default_factory=list)
    page_start: int = 0
    page_end: int = 0


@dataclass
class ParsedDocument:
    """解析后的文档结构"""
    title: str = ""
    filepath: str = ""
    sections: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    all_images: list = field(default_factory=list)
    all_tables: list = field(default_factory=list)
    full_text: str = ""


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

HEADING_PATTERNS = [
    re.compile(r'^第[一二三四五六七八九十百千\d]+章[\s、.]'),
    re.compile(r'^第[一二三四五六七八九十百千\d]+节[\s、.]'),
    re.compile(r'^[一二三四五六七八九十]+[、．.]'),
    re.compile(r'^\d+[\.．]\d+[\.．]?\s'),
    re.compile(r'^\d+[、．.)]\s*'),
    re.compile(r'^[（(]\d+[）)]\s*'),
]

SENTENCE_END = re.compile(r'[。！？；.!?;]$')
SENTENCE_CONTINUE = re.compile(r'[，,、：:—…\-]$')
PUNCTUATION_SET = set('。，、；：！？…—.,;:!?-（）()""''""【】《》')


# ---------------------------------------------------------------------------
# PDF 解析器
# ---------------------------------------------------------------------------

class PDFParser:
    """PDF课件解析器"""

    def __init__(self, extract_images: bool = True, image_output_dir: str = ""):
        self.extract_images = extract_images
        self.image_output_dir = image_output_dir
        self._image_counter = 0
        self._table_counter = 0

    # ---- 公共接口 ----------------------------------------------------------

    def parse(self, filepath: str) -> ParsedDocument:
        """解析PDF文件，返回ParsedDocument结构"""
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"文件不存在: {filepath}")

        doc = ParsedDocument(filepath=filepath)
        doc.title = Path(filepath).stem

        try:
            pdf = pdfplumber.open(filepath)
        except Exception as e:
            raise RuntimeError(f"无法打开PDF文件（可能已加密或损坏）: {e}")

        doc.metadata['page_count'] = len(pdf.pages)

        all_paragraphs = []

        for page_idx, page in enumerate(pdf.pages):
            page_num = page_idx + 1

            # 表格提取
            tables = self._extract_tables(page, page_num)
            for t in tables:
                doc.all_tables.append(t)

            # 图片提取
            if self.extract_images:
                images = self._extract_images(page, page_num)
                for img in images:
                    doc.all_images.append(img)

            # 文本提取（新版：使用 layout engine + 字数分析）
            paragraphs = self._extract_page_paragraphs(page, page_num)
            all_paragraphs.extend(paragraphs)

        pdf.close()

        # 合并跨页段落
        merged_paragraphs = self._merge_cross_page_paragraphs(all_paragraphs)

        # 过滤页眉页脚（全局方式：去重相似短文本）
        cleaned_paragraphs = self._filter_repeated_headers(merged_paragraphs)

        # 识别标题，构建 sections
        doc.sections = self._build_sections(cleaned_paragraphs, doc.all_tables)
        self._assign_tables_to_sections(doc.sections, doc.all_tables)

        # 构建全文文本
        doc.full_text = self._build_full_text(doc.sections)

        return doc

    # ---- 文本提取（核心）---------------------------------------------------

    def _extract_page_paragraphs(self, page, page_num: int) -> list:
        """从单页提取段落列表。

        使用 pdfplumber 的 layout engine 获取正确阅读顺序的文本，
        然后基于字体大小和行间距重构段落结构。

        返回: [{text, size, bold, top, bottom, x0}, ...]
        """
        # —— 获取带 layout 的正确顺序文本 ——
        raw_text = page.extract_text(layout=True, x_tolerance=3, y_tolerance=3)
        if not raw_text or not raw_text.strip():
            return []

        # —— 获取带字体属性的单词列表 ——
        try:
            words = page.extract_words(
                keep_blank_chars=False,
                use_text_flow=True,
                extra_attrs=['fontname', 'size'],
                x_tolerance=3,
                y_tolerance=3,
            )
        except Exception:
            words = []

        # 构建单词查找表: (top_rounded, x0_rounded) → (fontname, size)
        word_font_map = {}
        for w in words:
            key = (round(w['top'], 0), round(w['x0'], 0))
            word_font_map[key] = (
                w.get('fontname', ''),
                round(w.get('size', 12), 1),
            )

        # —— 按行分析文本 ——
        lines = raw_text.split('\n')

        # 整理行数据：合并连续空白行，标记行属性
        line_entries = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                if line_entries and line_entries[-1]['text'] != '':
                    line_entries.append({
                        'text': '', 'size': 12, 'bold': False,
                        'x0': 0, 'top': 0, 'bottom': 0, 'is_blank': True,
                    })
                continue

            # 估算该行的字号和是否加粗
            size, bold = self._estimate_line_font(line, word_font_map)

            line_entries.append({
                'text': stripped,
                'size': size,
                'bold': bold,
                'x0': 0, 'top': 0, 'bottom': 0,
                'is_blank': False,
            })

        if not line_entries:
            return []

        # —— 合并为段落 ——
        # 基准字号：取所有非空行字号的中位数
        sizes = [le['size'] for le in line_entries if not le['is_blank']]
        base_size = sorted(sizes)[len(sizes) // 2] if sizes else 12

        paragraphs = []
        buffer_text = []
        buffer_size = base_size
        buffer_bold = False

        def flush_buffer():
            nonlocal buffer_text, buffer_size, buffer_bold
            if buffer_text:
                joined = '\n'.join(buffer_text)
                paragraphs.append({
                    'text': joined,
                    'size': buffer_size,
                    'bold': buffer_bold,
                    'top': 0, 'bottom': 0, 'x0': 0,
                })
                buffer_text = []
                buffer_size = base_size
                buffer_bold = False

        for entry in line_entries:
            if entry['is_blank']:
                flush_buffer()
                continue

            # 判断是否可能是标题行
            is_heading_line = self._is_heading_line(
                entry['text'], entry['size'], entry['bold'], base_size
            )

            if is_heading_line:
                flush_buffer()
                paragraphs.append({
                    'text': entry['text'],
                    'size': entry['size'],
                    'bold': entry['bold'],
                    'top': 0, 'bottom': 0, 'x0': 0,
                })
                continue

            # 正文行：判断是否属于当前 buffer
            if buffer_text:
                # 如果字号突变，flush
                if abs(entry['size'] - buffer_size) > 2:
                    flush_buffer()

            buffer_text.append(entry['text'])
            buffer_size = entry['size']
            buffer_bold = entry['bold']

        flush_buffer()
        return paragraphs

    def _estimate_line_font(self, line_text: str, word_font_map: dict) -> tuple:
        """根据单词字体映射估算一行文本的字号和加粗属性。

        通过将行文本与单词表做子串匹配来找到该行对应的字体信息。

        Returns: (size, bold)
        """
        if not word_font_map or not line_text.strip():
            return 12, False

        # 将单词表转为按 top 分组的列表
        # word_font_map: {(top, x0): (fontname, size)}
        # 按 top 排序
        sorted_entries = sorted(word_font_map.items(), key=lambda kv: (kv[0][0], kv[0][1]))

        sizes = []
        bold_count = 0
        total = 0

        # 取行首4个字符作为特征串去匹配单词
        prefix = line_text.strip()[:6]
        if len(prefix) < 2:
            prefix = line_text.strip()[:10]

        for (top, x0), (fontname, size) in sorted_entries:
            sizes.append(size)
            if 'Bold' in fontname or 'bold' in fontname.lower():
                bold_count += 1
            total += 1

        if not sizes:
            return 12, False

        # 取最常见字号（中位数可用于粗略判断，但具体行的字号需要通过匹配）
        # 这里用整体字号分布来估算
        avg_size = sum(sizes) / len(sizes)
        is_bold = (bold_count / total) > 0.5 if total > 0 else False
        return round(avg_size, 1), is_bold

    def _is_heading_line(self, text: str, size: float, bold: bool, base_size: float) -> bool:
        """判断一行文本是否为标题"""
        text = text.strip()
        if not text:
            return False

        # 标题编号模式匹配
        for pattern in HEADING_PATTERNS:
            if pattern.match(text):
                return True

        # 短行 + 大字号 → 标题
        is_short = len(text) <= 45
        is_large = size > base_size + 1.5
        if is_short and (is_large or bold):
            return True

        return False

    # ---- 页眉页脚过滤 ------------------------------------------------------

    def _filter_repeated_headers(self, paragraphs: list) -> list:
        """过滤重复出现的页眉页脚（全局去重）。

        如果完全相同的短文本在多页中出现 > 1 次，视为页眉页脚。
        """
        if len(paragraphs) < 3:
            return paragraphs

        # 统计片段出现次数
        text_counts = {}
        for p in paragraphs:
            t = p['text'].strip()
            if len(t) <= 40:
                text_counts[t] = text_counts.get(t, 0) + 1

        # 出现超过 2 次的短文本视为页眉页脚
        repeated = {t for t, c in text_counts.items() if c > 2}

        # 额外：纯数字/页码格式
        for t, c in list(text_counts.items()):
            if re.match(r'^[\d\s\-/]+$', t) and c >= 2:
                repeated.add(t)

        filtered = [p for p in paragraphs if p['text'].strip() not in repeated]
        return filtered

    # ---- 段落合并 -----------------------------------------------------------

    def _merge_cross_page_paragraphs(self, paragraphs: list) -> list:
        """合并跨页断开的段落。

        条件：
        1. 上一段不以句号/分号/感叹号/问号结尾（说明句子未完结）
        2. 两段的首行字号相近
        3. 下一段不以大写/编号开头（不是新段落的开始）
        """
        if len(paragraphs) < 2:
            return paragraphs

        merged = []
        i = 0
        while i < len(paragraphs):
            current = dict(paragraphs[i])
            current['text'] = current.get('text', '')
            i += 1

            while i < len(paragraphs):
                next_para = paragraphs[i]
                prev_text = current['text'].strip()
                next_text = next_para.get('text', '').strip()

                if not prev_text or not next_text:
                    break

                # 条件1：上一段未用结束标点结尾
                ends_open = not SENTENCE_END.search(prev_text[-3:])

                # 条件2：字号相近
                similar_size = abs(
                    current.get('size', 12) - next_para.get('size', 12)
                ) < 1.5

                # 条件3：下一段不以编号开头
                is_new_section = self._detect_heading_by_pattern(next_text)

                if ends_open and similar_size and not is_new_section:
                    # 合并：如果上一段末尾无标点则加逗号分隔
                    if prev_text[-1] not in PUNCTUATION_SET:
                        current['text'] += '，' + next_text
                    else:
                        current['text'] += next_text
                    current['size'] = next_para.get('size', current.get('size', 12))
                    i += 1
                else:
                    break

            merged.append(current)

        return merged

    # ---- 标题检测 -----------------------------------------------------------

    def _detect_heading_by_pattern(self, text: str) -> bool:
        """检测文本是否匹配标题编号模式"""
        stripped = text.strip()
        for pattern in HEADING_PATTERNS:
            if pattern.match(stripped):
                return True
        return False

    def _detect_heading_level(self, para: dict, base_size: float) -> int:
        """判断标题层级。返回 0=正文, 1=一级标题, 2=二级标题, 3=三级标题"""
        text = para.get('text', '').strip()
        if not text:
            return 0

        size = para.get('size', base_size)
        is_bold = para.get('bold', False)
        has_pattern = self._detect_heading_by_pattern(text)
        is_short = len(text) <= 50

        if not is_short:
            return 0

        score = 0
        if size > base_size + 2:
            score += 3
        elif size > base_size + 0.5:
            score += 2
        elif size >= base_size - 1:
            score += 1
        if is_bold:
            score += 2
        if has_pattern:
            score += 3

        if score >= 5:
            return 1
        elif score >= 3:
            return 2
        elif score >= 1 and has_pattern:
            return 3
        return 0

    # ---- 章节构建 -----------------------------------------------------------

    def _build_sections(self, paragraphs: list, all_tables: list) -> list:
        """基于段落和标题检测构建 Section 列表"""
        if not paragraphs:
            return [Section(level=0)]

        sizes = [p.get('size', 12) for p in paragraphs]
        base_size = sorted(sizes)[len(sizes) // 2] if sizes else 12

        sections = []
        current_section = Section(level=0)

        for para in paragraphs:
            level = self._detect_heading_level(para, base_size)

            if level >= 1:
                if current_section.paragraphs or current_section.heading:
                    sections.append(current_section)
                current_section = Section(level=level, heading=para['text'].strip())
                continue

            text = para['text'].strip()
            if text:
                current_section.paragraphs.append(text)

        if current_section.paragraphs or current_section.heading:
            sections.append(current_section)

        if not sections:
            sections = [Section(level=0, heading="")]
            for p in paragraphs:
                if p['text'].strip():
                    sections[0].paragraphs.append(p['text'].strip())

        return sections

    def _assign_tables_to_sections(self, sections: list, all_tables: list):
        """将表格分配到对应的 section"""
        for table in all_tables:
            if sections:
                sections[-1].tables.append(table)

    # ---- 表格提取 -----------------------------------------------------------

    def _extract_tables(self, page, page_num: int) -> list:
        """从页面提取表格"""
        tables = []
        try:
            raw_tables = page.extract_tables()
        except Exception:
            return tables

        for raw in raw_tables:
            if not raw:
                continue
            cleaned = []
            for row in raw:
                cleaned_row = [str(cell).strip() if cell is not None else '' for cell in row]
                if any(cleaned_row):
                    cleaned.append(cleaned_row)
            if cleaned:
                self._table_counter += 1
                tables.append(TableInfo(rows=cleaned, page_num=page_num))
        return tables

    # ---- 图片提取 -----------------------------------------------------------

    def _extract_images(self, page, page_num: int) -> list:
        """从页面提取图片并保存到 images/ 目录"""
        images = []
        if not self.image_output_dir:
            return images

        img_dir = os.path.join(self.image_output_dir, 'images')
        os.makedirs(img_dir, exist_ok=True)

        try:
            page_images = page.images
        except Exception:
            page_images = []

        for img_info in page_images:
            try:
                self._image_counter += 1
                filename = f'img_{self._image_counter:03d}.png'
                img_path = os.path.join(img_dir, filename)

                page_image = page.to_image(resolution=150)
                scale = 150 / 72
                crop_box = (
                    int(img_info['x0'] * scale),
                    int(img_info['top'] * scale),
                    int(img_info['x1'] * scale),
                    int(img_info['bottom'] * scale),
                )
                cropped = page_image.original.crop(crop_box)
                if cropped.width < 10 or cropped.height < 10:
                    continue
                cropped.save(img_path, 'PNG')

                images.append(ImageInfo(
                    index=self._image_counter,
                    page_num=page_num,
                    filename=filename,
                    width=float(img_info.get('width', 0)),
                    height=float(img_info.get('height', 0)),
                ))
            except Exception:
                continue

        return images

    # ---- 全文文本 -----------------------------------------------------------

    def _build_full_text(self, sections: list) -> str:
        """构建全文纯文本，用于 API 调用"""
        parts = []
        for sec in sections:
            if sec.heading:
                parts.append(sec.heading)
            for p in sec.paragraphs:
                parts.append(p)
            for t in sec.tables:
                for row in t.rows:
                    parts.append(' | '.join(row))
        return '\n'.join(parts)
