"""DeepSeek API 增强模块 — 生成内容摘要和专业名词解释。

支持功能：
- 调用 DeepSeek API 生成文档摘要（200-300字）
- 自动识别电力领域专业术语并生成简要解释
- API调用失败时自动降级（返回空结果，不阻断主流程）
- 重试机制：429限流时等待后重试，JSON解析失败重试
- 调用频率控制（可配置延迟）
"""

import json
import re
import time
import requests


# ---------------------------------------------------------------------------
# 公共接口
# ---------------------------------------------------------------------------

def generate_summary(text: str, api_key: str, length: int = 300, delay_ms: int = 1000) -> str:
    """调用 DeepSeek API 生成文档内容摘要。

    Args:
        text: 文档全文文本（自动截取前5000字符）
        api_key: DeepSeek API Key
        length: 目标摘要字数
        delay_ms: API调用后延迟（毫秒）

    Returns:
        摘要文本，失败时返回空字符串
    """
    if not api_key or not text.strip():
        return ""

    # 截取前 5000 字符用于摘要生成
    truncated = text[:5000]

    system_prompt = "你是一名专业技术文档编辑，擅长提炼电力领域课件内容的核心知识点。"
    user_prompt = (
        f"请为以下课件内容生成一个{length}字左右的摘要，"
        f"要求概括核心知识点、关键概念和学习目标。"
        f"摘要应简洁明了，条理清晰。\n\n{truncated}"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    result = _call_deepseek_api(messages, api_key, temperature=0.3, max_tokens=600, delay_ms=delay_ms)
    if result:
        content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
        return content.strip()
    return ""


def extract_terms(text: str, api_key: str, delay_ms: int = 1000) -> dict:
    """调用 DeepSeek API 从文本中提取专业术语并生成解释。

    Args:
        text: 文档全文
        api_key: DeepSeek API Key
        delay_ms: API调用后延迟（毫秒）

    Returns:
        {术语: 解释} 字典，失败时返回空 dict
    """
    if not api_key or not text.strip():
        return {}

    # 取文档首部、尾部和中间重点段落（减少 token 消耗）
    paragraphs = text.split('\n')
    selected = []

    # 取前 40 行
    selected.extend(paragraphs[:40])

    # 取中间部分（如果有）
    if len(paragraphs) > 80:
        mid = len(paragraphs) // 2
        selected.extend(paragraphs[mid:mid + 20])

    # 取后 20 行
    if len(paragraphs) > 60:
        selected.extend(paragraphs[-20:])

    selected_text = '\n'.join(selected)[:6000]

    system_prompt = (
        "你是一名电力行业技术专家，精通电能计量、装表接电等专业领域。"
        "你的任务是从文本中识别电力领域的专业术语，并为每个术语提供一句话简要解释。"
        "请确保返回合法JSON格式。"
    )
    user_prompt = (
        "从以下文本中提取电力领域的专业术语（如：电能表、互感器、三相三线、业扩报装、"
        "计量柜、接线方式、PT、CT、有功功率、无功功率等），"
        "每个术语用一句话解释其含义或作用。\n\n"
        "要求：\n"
        "1. 只提取确实有专业含义的术语，跳过普通词汇\n"
        "2. 术语数量控制在5-20个之间\n"
        "3. 解释简洁明了，20-50字\n"
        "4. 严格返回JSON格式：{\"术语\": \"解释\", ...}\n\n"
        f"文本内容：\n{selected_text}"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    # 尝试最多 2 次（JSON 解析失败可重试）
    for attempt in range(2):
        result = _call_deepseek_api(
            messages, api_key,
            temperature=0.1, max_tokens=1500,
            delay_ms=delay_ms if attempt == 0 else delay_ms * 2,
        )
        if not result:
            continue

        content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
        terms = _parse_terms_json(content)
        if terms:
            return terms

    return {}


# ---------------------------------------------------------------------------
# 底层 API 调用
# ---------------------------------------------------------------------------

API_URL = "https://api.deepseek.com/v1/chat/completions"


def _call_deepseek_api(
    messages: list,
    api_key: str,
    temperature: float = 0.3,
    max_tokens: int = 1000,
    timeout: int = 90,
    delay_ms: int = 1000,
) -> dict | None:
    """调用 DeepSeek Chat API。

    Args:
        messages: 消息列表 [{"role": "system"|"user", "content": "..."}]
        api_key: API Key
        temperature: 采样温度
        max_tokens: 最大输出 token 数
        timeout: 请求超时（秒）
        delay_ms: 调用后延迟（毫秒），用于频率控制

    Returns:
        API 响应 JSON dict，失败返回 None
    """
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    payload = {
        "model": "deepseek-chat",
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    try:
        resp = requests.post(API_URL, headers=headers, json=payload, timeout=timeout)

        if resp.status_code == 429:
            # 限流 — 等待 5 秒后重试一次
            time.sleep(5)
            resp = requests.post(API_URL, headers=headers, json=payload, timeout=timeout)

        if resp.status_code != 200:
            print(f"[API Error] HTTP {resp.status_code}: {resp.text[:200]}")
            return None

        data = resp.json()
        return data

    except requests.exceptions.Timeout:
        print("[API Error] 请求超时")
        return None
    except requests.exceptions.ConnectionError:
        print("[API Error] 网络连接失败")
        return None
    except json.JSONDecodeError:
        print("[API Error] 响应JSON解析失败")
        return None
    except Exception as e:
        print(f"[API Error] 未知错误: {e}")
        return None
    finally:
        # 频率控制延迟
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)


# ---------------------------------------------------------------------------
# JSON 解析辅助
# ---------------------------------------------------------------------------

def _parse_terms_json(content: str) -> dict:
    """从 API 返回内容中提取术语 JSON 字典。

    API 返回的内容可能在 JSON 前后有额外文本（如 markdown 代码块），
    需要先提取纯 JSON 部分再解析。
    """
    if not content:
        return {}

    # 尝试直接解析
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass

    # 尝试提取 ```json ... ``` 代码块
    code_block = re.search(r'```(?:json)?\s*\n?([\s\S]*?)\n?```', content)
    if code_block:
        try:
            return json.loads(code_block.group(1))
        except json.JSONDecodeError:
            pass

    # 尝试找到最外层 { } 对
    brace_start = content.find('{')
    brace_end = content.rfind('}')
    if brace_start >= 0 and brace_end > brace_start:
        try:
            return json.loads(content[brace_start:brace_end + 1])
        except json.JSONDecodeError:
            pass

    return {}
