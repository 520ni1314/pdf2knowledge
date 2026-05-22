# PDF课件转知识文档

将 PDF 课件转换为增强型 Word (.docx) 和 Markdown (.md) 知识文档。自动提取内容摘要、专业名词解释，生成术语词汇表。

## 功能特性

- **PDF 解析**：基于 pdfplumber，支持文本、表格、图片提取
- **智能标题识别**：根据字号、加粗、编号模式自动检测标题层级
- **跨页段落合并**：自动合并跨页断开的段落
- **双格式输出**：同时生成 Word (.docx) 和 Markdown (.md) 文档
- **AI 内容增强**（需 DeepSeek API Key）：
  - 自动生成 200-300 字内容摘要
  - 自动识别电力领域专业术语并生成解释
- **术语词汇表**：独立 glossary.md 文件，可单独查阅
- **图片提取**：自动提取 PDF 中的图片到 images/ 文件夹
- **图形界面**：PyQt5 桌面应用，支持单文件和批量处理

## 安装

### 环境要求
- Python 3.9+
- Windows 10/11（Linux/macOS 也可运行）

### 安装依赖

```bash
pip install -r requirements.txt
```

## 使用

### 启动程序

```bash
python main.py
```

### 操作步骤

1. **选择输入**：点击"浏览"选择单个 PDF 文件或包含 PDF 的文件夹
2. **设置输出**：选择输出目录（留空则输出到 PDF 所在目录）
3. **配置 API**（可选）：输入 DeepSeek API Key 以启用内容增强
4. **选择选项**：勾选需要的处理功能
5. **开始转换**：点击"开始转换"按钮

### 输出文件

处理完成后，在输出目录生成：

```
输出目录/
├── 原文件名.docx        # Word 文档（含目录、摘要、术语注释）
├── 原文件名.md          # Markdown 文档（GFM 标准格式）
├── glossary.md          # 术语词汇表（独立文件）
└── images/              # 提取的图片文件夹
    ├── img_001.png
    ├── img_002.png
    └── ...
```

### 术语显示方式

- **脚注标记**：术语后添加 `[注N]` 上标，文档末尾附注释列表
- **术语表锚点链接**：术语链接到文档末尾术语表（Markdown 点击跳转，Word 粗体标注）
- **两者都显示**：同时使用脚注和锚点链接

## 配置说明

配置文件 `config.json` 自动生成（首次运行后），可手动修改：

```json
{
  "api_key": "",
  "summary_enabled": true,
  "term_explanation_enabled": true,
  "glossary_enabled": true,
  "summary_length": 300,
  "term_display_mode": "footnote",
  "extract_images": true,
  "api_delay_ms": 1000
}
```

## 项目结构

```
├── main.py            # 程序入口，PyQt5 图形界面
├── pdf_parser.py      # PDF 解析模块（pdfplumber）
├── doc_generator.py   # Word 文档生成模块（python-docx）
├── md_generator.py    # Markdown 文档生成模块
├── api_enhancer.py    # DeepSeek API 调用模块
├── glossary.py        # 术语表处理模块
├── config.json        # 配置文件
├── requirements.txt   # 依赖清单
└── README.md          # 本文件
```

## 注意事项

1. API Key 使用 base64 混淆存储在本地 config.json，不会上传到任何服务器
2. 未配置 API Key 时程序会跳过内容增强，仅做格式转换
3. 大文件（100页+）建议分批处理
4. 加密 PDF 需要先解密后再处理
5. API 调用带有频率控制（默认 1 秒间隔），避免被限流
