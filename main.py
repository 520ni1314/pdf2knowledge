"""PDF课件转知识文档 — 主程序入口 & PyQt5 图形界面。

功能：
- 单文件 / 批量文件夹选择
- DeepSeek API Key 管理（base64 混淆存储）
- 处理选项配置（摘要、术语解释、词汇表、图片提取）
- 后台线程处理（不阻塞 UI）
- 实时进度条和日志输出
"""

import os
import sys
import json
import base64
import time
import traceback
from datetime import datetime
from pathlib import Path

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QGroupBox, QLabel, QLineEdit, QPushButton, QCheckBox,
    QSpinBox, QComboBox, QProgressBar, QPlainTextEdit, QFileDialog,
    QMessageBox, QSplitter,
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QSettings
from PyQt5.QtGui import QFont, QTextCursor, QColor, QIcon

from pdf_parser import PDFParser, ParsedDocument
from api_enhancer import generate_summary, extract_terms
from doc_generator import generate_docx
from md_generator import generate_markdown
from glossary import build_glossary_entries, save_glossary


# ---------------------------------------------------------------------------
# 配置管理
# ---------------------------------------------------------------------------

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')

DEFAULT_CONFIG = {
    "api_key": "",
    "default_output_dir": "",
    "summary_enabled": True,
    "term_explanation_enabled": True,
    "glossary_enabled": True,
    "summary_length": 300,
    "term_display_mode": "footnote",
    "extract_images": True,
    "api_delay_ms": 1000,
    "last_input_dir": "",
    "last_output_dir": "",
}


def _obfuscate(text: str) -> str:
    """Base64 简单混淆（非加密，仅避免明文存储）"""
    if not text:
        return ""
    return base64.b64encode(text.encode('utf-8')).decode('utf-8')


def _deobfuscate(encoded: str) -> str:
    """Base64 解混淆"""
    if not encoded:
        return ""
    try:
        return base64.b64decode(encoded.encode('utf-8')).decode('utf-8')
    except Exception:
        return ""


def load_config() -> dict:
    """加载配置文件"""
    config = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            config.update(loaded)
            # 解密 API Key
            if config.get('api_key'):
                config['api_key'] = _deobfuscate(config['api_key'])
        except (json.JSONDecodeError, OSError):
            pass
    return config


def save_config(config: dict):
    """保存配置文件（API Key 混淆存储）"""
    to_save = dict(config)
    if to_save.get('api_key'):
        to_save['api_key'] = _obfuscate(to_save['api_key'])
    try:
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(to_save, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"无法保存配置: {e}")


# ---------------------------------------------------------------------------
# 后台处理线程
# ---------------------------------------------------------------------------

class WorkerThread(QThread):
    """后台处理线程 — 执行 PDF 解析和文档生成，不阻塞 UI"""

    # 信号定义
    log_signal = pyqtSignal(str)                # 日志消息
    progress_signal = pyqtSignal(int, int)       # 当前进度, 总数
    file_progress_signal = pyqtSignal(str)       # 当前处理文件名
    finished_signal = pyqtSignal(bool, str)      # 成功/失败, 消息
    stopped_signal = pyqtSignal()                # 被用户停止

    def __init__(self, pdf_files: list, output_dir: str, config: dict):
        super().__init__()
        self.pdf_files = pdf_files
        self.output_dir = output_dir
        self.config = config
        self._is_running = True

    def stop(self):
        """请求停止处理"""
        self._is_running = False
        self.log_signal.emit("[用户] 已请求停止处理...")

    def run(self):
        """线程主入口"""
        total = len(self.pdf_files)
        success_count = 0
        fail_count = 0

        self.log_signal.emit(f"共发现 {total} 个 PDF 文件待处理")
        self.progress_signal.emit(0, total)

        for idx, pdf_path in enumerate(self.pdf_files):
            if not self._is_running:
                self.log_signal.emit("[中断] 处理已停止")
                break

            filename = os.path.basename(pdf_path)
            self.file_progress_signal.emit(filename)
            self.log_signal.emit(f"[{idx + 1}/{total}] 开始处理: {filename}")

            try:
                self._process_single(pdf_path)
                success_count += 1
                self.log_signal.emit(f"[完成] {filename} 处理成功")
            except Exception as e:
                fail_count += 1
                self.log_signal.emit(f"[错误] {filename}: {e}")
                traceback.print_exc()

            self.progress_signal.emit(idx + 1, total)

        # 汇总
        msg = f"处理完成: 成功 {success_count} 个, 失败 {fail_count} 个"
        self.log_signal.emit(f"[汇总] {msg}")
        self.finished_signal.emit(fail_count == 0, msg)

    def _process_single(self, pdf_path: str):
        """处理单个 PDF 文件"""
        config = self.config
        api_key = config.get('api_key', '')
        delay_ms = config.get('api_delay_ms', 1000)
        summary_length = config.get('summary_length', 300)

        # 确定输出基础名称和路径
        base_name = Path(pdf_path).stem
        out_dir = self.output_dir or os.path.dirname(pdf_path)
        os.makedirs(out_dir, exist_ok=True)

        # Step 1: PDF 解析
        self.log_signal.emit("  [解析] 正在解析PDF...")
        extract_imgs = config.get('extract_images', True)
        parser = PDFParser(extract_images=extract_imgs, image_output_dir=out_dir)
        parsed_doc = parser.parse(pdf_path)
        self.log_signal.emit(f"  [解析] 完成 ({parsed_doc.metadata.get('page_count', '?')} 页, "
                             f"{len(parsed_doc.sections)} 个章节, "
                             f"{len(parsed_doc.all_tables)} 个表格, "
                             f"{len(parsed_doc.all_images)} 张图片)")

        # Step 2: 内容摘要
        summary = ""
        if config.get('summary_enabled', True) and api_key:
            self.log_signal.emit(f"  [API] 正在生成摘要 (目标{summary_length}字)...")
            summary = generate_summary(parsed_doc.full_text, api_key, summary_length, delay_ms)
            if summary:
                self.log_signal.emit(f"  [API] 摘要生成成功 ({len(summary)}字)")
            else:
                self.log_signal.emit("  [API] 摘要生成失败，跳过增强")
        elif not api_key:
            self.log_signal.emit("  [跳过] 未配置API Key，跳过摘要生成")

        # Step 3: 术语提取
        terms = {}
        if config.get('term_explanation_enabled', True) and api_key:
            self.log_signal.emit("  [API] 正在提取专业术语...")
            terms = extract_terms(parsed_doc.full_text, api_key, delay_ms)
            if terms:
                self.log_signal.emit(f"  [API] 术语提取成功 ({len(terms)} 个术语)")
            else:
                self.log_signal.emit("  [API] 术语提取失败，跳过增强")
        elif not api_key:
            self.log_signal.emit("  [跳过] 未配置API Key，跳过术语提取")

        # Step 4: 生成 Word 文档
        self.log_signal.emit("  [生成] 正在生成Word文档...")
        docx_path = os.path.join(out_dir, f"{base_name}.docx")
        generate_docx(parsed_doc, summary, terms, docx_path, config)
        self.log_signal.emit(f"  [生成] Word文档: {docx_path}")

        # Step 5: 生成 Markdown 文档
        self.log_signal.emit("  [生成] 正在生成Markdown文档...")
        md_path = os.path.join(out_dir, f"{base_name}.md")
        generate_markdown(parsed_doc, summary, terms, md_path, config)
        self.log_signal.emit(f"  [生成] Markdown文档: {md_path}")

        # Step 6: 生成独立词汇表
        if config.get('glossary_enabled', True) and terms:
            self.log_signal.emit("  [生成] 正在生成术语词汇表...")
            entries = build_glossary_entries(terms, parsed_doc.sections)
            save_glossary(entries, out_dir, parsed_doc.title)
            self.log_signal.emit(f"  [生成] 词汇表: {os.path.join(out_dir, 'glossary.md')}")


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    """PDF课件转知识文档 — 主窗口"""

    WINDOW_TITLE = "PDF课件转知识文档 v1.0"
    WINDOW_WIDTH = 820
    WINDOW_HEIGHT = 720

    def __init__(self):
        super().__init__()
        self.config = load_config()
        self.worker = None
        self._init_ui()
        self._restore_state()

    def _init_ui(self):
        """初始化 UI"""
        self.setWindowTitle(self.WINDOW_TITLE)
        self.setMinimumSize(780, 650)
        self.resize(self.WINDOW_WIDTH, self.WINDOW_HEIGHT)

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setSpacing(8)
        main_layout.setContentsMargins(12, 12, 12, 12)

        # ---- 输入文件区域 ----
        input_group = QGroupBox("输入文件")
        input_layout = QVBoxLayout(input_group)

        # 单文件
        file_layout = QHBoxLayout()
        file_layout.addWidget(QLabel("选择PDF:"))
        self.file_edit = QLineEdit()
        self.file_edit.setPlaceholderText("选择单个PDF文件...")
        file_layout.addWidget(self.file_edit)
        btn_file = QPushButton("浏览...")
        btn_file.clicked.connect(self._on_select_file)
        file_layout.addWidget(btn_file)
        input_layout.addLayout(file_layout)

        # 文件夹
        dir_layout = QHBoxLayout()
        dir_layout.addWidget(QLabel("或文件夹:"))
        self.dir_edit = QLineEdit()
        self.dir_edit.setPlaceholderText("选择包含PDF的文件夹（批量处理）...")
        dir_layout.addWidget(self.dir_edit)
        btn_dir = QPushButton("浏览...")
        btn_dir.clicked.connect(self._on_select_dir)
        dir_layout.addWidget(btn_dir)
        input_layout.addLayout(dir_layout)

        main_layout.addWidget(input_group)

        # ---- 输出路径 ----
        out_group = QGroupBox("输出路径")
        out_layout = QHBoxLayout(out_group)
        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText("留空则输出到PDF所在目录...")
        out_layout.addWidget(self.out_edit)
        btn_out = QPushButton("浏览...")
        btn_out.clicked.connect(self._on_select_output)
        out_layout.addWidget(btn_out)
        main_layout.addWidget(out_group)

        # ---- API Key ----
        api_group = QGroupBox("DeepSeek API 设置")
        api_layout = QHBoxLayout(api_group)
        api_layout.addWidget(QLabel("API Key:"))
        self.api_edit = QLineEdit()
        self.api_edit.setEchoMode(QLineEdit.Password)
        self.api_edit.setPlaceholderText("输入 DeepSeek API Key (sk-...)")
        if self.config.get('api_key'):
            self.api_edit.setText(self.config['api_key'])
        api_layout.addWidget(self.api_edit)
        btn_show = QPushButton("显示")
        btn_show.setCheckable(True)
        btn_show.toggled.connect(
            lambda checked: self.api_edit.setEchoMode(
                QLineEdit.Normal if checked else QLineEdit.Password
            )
        )
        api_layout.addWidget(btn_show)
        main_layout.addWidget(api_group)

        # ---- 处理选项 ----
        opt_group = QGroupBox("处理选项")
        opt_layout = QVBoxLayout(opt_group)

        row1 = QHBoxLayout()
        self.chk_summary = QCheckBox("生成内容摘要")
        self.chk_summary.setChecked(self.config.get('summary_enabled', True))
        row1.addWidget(self.chk_summary)

        row1.addWidget(QLabel("摘要长度:"))
        self.spin_length = QSpinBox()
        self.spin_length.setRange(100, 1000)
        self.spin_length.setValue(self.config.get('summary_length', 300))
        self.spin_length.setSuffix(" 字")
        row1.addWidget(self.spin_length)
        row1.addStretch()
        opt_layout.addLayout(row1)

        row2 = QHBoxLayout()
        self.chk_terms = QCheckBox("生成专业名词解释")
        self.chk_terms.setChecked(self.config.get('term_explanation_enabled', True))
        row2.addWidget(self.chk_terms)

        self.chk_glossary = QCheckBox("生成独立词汇表 (glossary.md)")
        self.chk_glossary.setChecked(self.config.get('glossary_enabled', True))
        row2.addWidget(self.chk_glossary)

        self.chk_images = QCheckBox("提取图片文件")
        self.chk_images.setChecked(self.config.get('extract_images', True))
        row2.addWidget(self.chk_images)
        row2.addStretch()
        opt_layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("术语显示方式:"))
        self.combo_mode = QComboBox()
        self.combo_mode.addItem("脚注标记 [注N]", "footnote")
        self.combo_mode.addItem("术语表锚点链接", "glossary_link")
        self.combo_mode.addItem("两者都显示", "both")
        current_mode = self.config.get('term_display_mode', 'footnote')
        for i in range(self.combo_mode.count()):
            if self.combo_mode.itemData(i) == current_mode:
                self.combo_mode.setCurrentIndex(i)
                break
        row3.addWidget(self.combo_mode)
        row3.addStretch()
        opt_layout.addLayout(row3)

        main_layout.addWidget(opt_group)

        # ---- 操作按钮 ----
        btn_layout = QHBoxLayout()
        self.btn_start = QPushButton("▶  开始转换")
        self.btn_start.setMinimumHeight(36)
        self.btn_start.setStyleSheet(
            "QPushButton { background-color: #4CAF50; color: white; font-size: 14px; font-weight: bold; }"
            "QPushButton:hover { background-color: #45a049; }"
            "QPushButton:disabled { background-color: #cccccc; }"
        )
        self.btn_start.clicked.connect(self._on_start)
        btn_layout.addWidget(self.btn_start)

        self.btn_stop = QPushButton("■ 停止")
        self.btn_stop.setMinimumHeight(36)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop)
        btn_layout.addWidget(self.btn_stop)
        main_layout.addLayout(btn_layout)

        # ---- 进度条 ----
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        main_layout.addWidget(self.progress_bar)

        self.status_label = QLabel("就绪")
        main_layout.addWidget(self.status_label)

        # ---- 日志输出 ----
        log_group = QGroupBox("处理日志")
        log_layout = QVBoxLayout(log_group)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Consolas", 9))
        self.log_view.setMaximumBlockCount(2000)  # 限制行数
        log_layout.addWidget(self.log_view)

        # 清除按钮
        log_btn_layout = QHBoxLayout()
        log_btn_layout.addStretch()
        btn_clear = QPushButton("清除日志")
        btn_clear.clicked.connect(self.log_view.clear)
        log_btn_layout.addWidget(btn_clear)
        log_layout.addLayout(log_btn_layout)

        main_layout.addWidget(log_group)

    # ---- 事件处理 ----------------------------------------------------------

    def _on_select_file(self):
        """选择单个 PDF 文件"""
        last_dir = self.config.get('last_input_dir', '')
        filepath, _ = QFileDialog.getOpenFileName(
            self, "选择PDF文件", last_dir, "PDF文件 (*.pdf);;所有文件 (*.*)"
        )
        if filepath:
            self.file_edit.setText(filepath)
            self.dir_edit.clear()
            self.config['last_input_dir'] = os.path.dirname(filepath)

    def _on_select_dir(self):
        """选择包含 PDF 的文件夹"""
        last_dir = self.config.get('last_input_dir', '')
        dirpath = QFileDialog.getExistingDirectory(
            self, "选择PDF文件夹", last_dir
        )
        if dirpath:
            self.dir_edit.setText(dirpath)
            self.file_edit.clear()
            self.config['last_input_dir'] = dirpath

    def _on_select_output(self):
        """选择输出目录"""
        last_dir = self.config.get('last_output_dir', '')
        dirpath = QFileDialog.getExistingDirectory(
            self, "选择输出目录", last_dir
        )
        if dirpath:
            self.out_edit.setText(dirpath)
            self.config['last_output_dir'] = dirpath

    def _on_start(self):
        """开始转换"""
        # 收集 PDF 文件列表
        pdf_files = self._collect_pdf_files()
        if not pdf_files:
            QMessageBox.warning(self, "提示", "请先选择PDF文件或包含PDF的文件夹。")
            return

        # 收集配置
        output_dir = self.out_edit.text().strip() or os.path.dirname(pdf_files[0])
        api_key = self.api_edit.text().strip()

        config = {
            'api_key': api_key,
            'summary_enabled': self.chk_summary.isChecked(),
            'term_explanation_enabled': self.chk_terms.isChecked(),
            'glossary_enabled': self.chk_glossary.isChecked(),
            'extract_images': self.chk_images.isChecked(),
            'summary_length': self.spin_length.value(),
            'term_display_mode': self.combo_mode.currentData(),
            'api_delay_ms': self.config.get('api_delay_ms', 1000),
        }

        # 保存配置
        self.config['api_key'] = api_key
        self.config.update({
            'summary_enabled': config['summary_enabled'],
            'term_explanation_enabled': config['term_explanation_enabled'],
            'glossary_enabled': config['glossary_enabled'],
            'extract_images': config['extract_images'],
            'summary_length': config['summary_length'],
            'term_display_mode': config['term_display_mode'],
        })
        save_config(self.config)

        # 启动后台线程
        self._set_ui_running(True)
        self.log_view.clear()
        self._log(f"开始处理 {len(pdf_files)} 个PDF文件...")
        self._log(f"输出目录: {output_dir}")
        if api_key:
            self._log(f"API Key: {api_key[:8]}...{api_key[-4:] if len(api_key) > 12 else '***'}")
        else:
            self._log("未配置API Key，将跳过内容增强")

        self.worker = WorkerThread(pdf_files, output_dir, config)
        self.worker.log_signal.connect(self._log)
        self.worker.progress_signal.connect(self._on_progress)
        self.worker.file_progress_signal.connect(self._on_file_progress)
        self.worker.finished_signal.connect(self._on_finished)
        self.worker.start()

    def _on_stop(self):
        """停止处理"""
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.btn_stop.setEnabled(False)

    def _on_progress(self, current: int, total: int):
        """更新进度条"""
        if total > 0:
            self.progress_bar.setMaximum(total)
            self.progress_bar.setValue(current)

    def _on_file_progress(self, filename: str):
        """更新当前处理文件名"""
        self.status_label.setText(f"正在处理: {filename}")

    def _on_finished(self, success: bool, message: str):
        """处理完成"""
        self._set_ui_running(False)
        self.status_label.setText(message)
        if success:
            QMessageBox.information(self, "完成", message)
        else:
            QMessageBox.warning(self, "处理完成（有错误）", message)

    # ---- 辅助方法 ----------------------------------------------------------

    def _collect_pdf_files(self) -> list:
        """收集待处理的 PDF 文件列表"""
        single = self.file_edit.text().strip()
        if single:
            if os.path.isfile(single) and single.lower().endswith('.pdf'):
                return [single]

        folder = self.dir_edit.text().strip()
        if folder and os.path.isdir(folder):
            pdfs = []
            for f in sorted(os.listdir(folder)):
                if f.lower().endswith('.pdf'):
                    pdfs.append(os.path.join(folder, f))
            return pdfs

        return []

    def _set_ui_running(self, running: bool):
        """切换 UI 运行/空闲状态"""
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        self.file_edit.setEnabled(not running)
        self.dir_edit.setEnabled(not running)
        self.out_edit.setEnabled(not running)
        self.api_edit.setEnabled(not running)

    def _log(self, message: str):
        """输出日志到界面"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{timestamp}] {message}")
        # 滚动到底部
        cursor = self.log_view.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.log_view.setTextCursor(cursor)

    def _restore_state(self):
        """恢复上次的 UI 状态"""
        if self.config.get('last_input_dir'):
            pass  # 文件选择对话框会使用
        if self.config.get('last_output_dir'):
            self.out_edit.setText(self.config['last_output_dir'])

    def closeEvent(self, event):
        """窗口关闭时保存配置并停止工作线程"""
        # 保存当前 UI 配置
        self.config['api_key'] = self.api_edit.text().strip()
        save_config(self.config)

        # 如果有后台线程在运行，请求停止
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)

        event.accept()


# ---------------------------------------------------------------------------
# 程序入口
# ---------------------------------------------------------------------------

def main():
    """程序主入口"""
    # 高 DPI 适配
    if hasattr(Qt, 'AA_EnableHighDpiScaling'):
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    if hasattr(Qt, 'AA_UseHighDpiPixmaps'):
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setStyle('Fusion')  # 跨平台一致风格

    # 设置应用字体
    font = QFont("Microsoft YaHei", 9)
    app.setFont(font)

    window = MainWindow()
    window.show()

    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
