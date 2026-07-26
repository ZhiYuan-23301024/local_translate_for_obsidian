#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MTranServer <-> OpenAI 兼容 API 转换代理
- 接收 HiWords 发来的 OpenAI Chat Completions 请求
- 从 messages 中提取真正的待翻译文本（剥离 Prompt 指令）
- 转发给 MTranServer 翻译
- 把译文包装成 OpenAI 格式返回
"""
from flask import Flask, request, jsonify
import requests
import os
import re
import logging
import time
from word_lookup import lookup as dict_lookup, fuzzy_lookup, format_result, is_single_word, is_available

# ===== 可配置项 =====
MTRAN_API = "http://127.0.0.1:8080/translate"   # MTranServer 地址
LISTEN_HOST = "127.0.0.1"                        # 只监听本地回环，保证隐私
LISTEN_PORT = 8081                               # 代理端口
MODEL_NAME = "mtranserver-local"                 # 返回给客户端的模型名
REQUEST_TIMEOUT = 15                             # 翻译超时（秒）
# ====================

# 日志配置：同时输出到 stderr（终端调试）和 proxy.log（持久化）
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proxy.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),                          # 终端可见
        logging.FileHandler(LOG_FILE, encoding="utf-8"),  # 写入文件
    ]
)
logger = logging.getLogger("mtran-proxy")

app = Flask(__name__)


def extract_translation_text(raw_content: str) -> str:
    """
    从 HiWords 发来的内容中提取真正的待翻译文本。
    支持三种格式：
      1) 带 {{word}} 占位符： "...文字:{{word}}"  -> 提取占位符后的内容
      2) 带 "文字:" / "Text:" 标记："...文字:hello" -> 提取标记后的内容
      3) 纯文本（无 Prompt）："hello" -> 直接用整个内容
    提取后自动清理末尾的语言后缀（如 \\nzh-CN）。
    """
    if not raw_content:
        return ""

    # 1) 优先匹配 {{word}} 及其后的内容
    m = re.search(
        r"\{\{\s*word\s*\}\}\s*[:：]?\s*(.+)",
        raw_content,
        re.DOTALL
    )
    if m:
        text = m.group(1).strip()

    # 2) 匹配 "文字:" / "Text:" 标记
    else:
        m = re.search(
            r"(?:文字|Text|text)\s*[:：]\s*(.+)",
            raw_content,
            re.DOTALL
        )
        if m:
            text = m.group(1).strip()
        else:
            text = raw_content.strip()

    # 清理末尾的语言后缀，如 "hello\nzh-CN" -> "hello"
    # HiWords 在单词后追加 \\n<语言代码> 用于指定目标语言
    text = re.sub(r"\n[a-z]{2}(-[A-Z]{2})?\s*$", "", text)
    return text.strip()


def build_openai_response(content: str) -> dict:
    """构造符合 OpenAI Chat Completions 规范的响应体"""
    return {
        "id": f"chatcmpl-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": MODEL_NAME,
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": content
            },
            "finish_reason": "stop"
        }],
        "usage": {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0
        }
    }


@app.route("/v1/chat/completions", methods=["POST"])
def chat_completions():
    try:
        req = request.get_json(force=True, silent=True) or {}
        logger.info("收到请求: %s", str(req)[:200])

        messages = req.get("messages", [])
        if not messages:
            logger.warning("请求中没有 messages 字段")
            return jsonify(build_openai_response("")), 200

        # 取最后一条用户消息（HiWords 把待处理内容放在最后一条）
        raw_text = ""
        for msg in reversed(messages):
            content = msg.get("content", "")
            if isinstance(content, str) and content.strip():
                raw_text = content.strip()
                break

        # 关键步骤：剥离 Prompt，只保留待翻译文本
        translation_text = extract_translation_text(raw_text)
        logger.info("提取待翻译文本: %r", translation_text)

        if not translation_text:
            return jsonify(build_openai_response("")), 200

        # 单词走本地词库，句子走 MTranServer
        if is_single_word(translation_text):
            logger.info("[单词检测] %r", translation_text)

            if is_available():
                info = dict_lookup(translation_text)
                if info:
                    result = format_result(info)
                    logger.info("[命中类型=本地词库] %s -> %s", translation_text,
                                result.replace('\n', ' | '))
                    return jsonify(build_openai_response(result)), 200
                else:
                    suggs = fuzzy_lookup(translation_text)
                    if suggs:
                        hint = "未找到该词。您是否要找:\n" + "\n".join(
                            f"  - {s['word']}: {s['translation']}" for s in suggs
                        )
                        logger.info("[命中类型=模糊匹配] %s -> 候选: %s", translation_text,
                                    [s['word'] for s in suggs])
                    else:
                        hint = f"本地词库和模糊匹配均未找到 '{translation_text}'"
                        logger.info("[命中类型=未命中] %s", translation_text)
                    return jsonify(build_openai_response(hint)), 200
            else:
                logger.warning("[命中类型=MTranServer(降级)] 词库不可用，单词: %s", translation_text)

        # 调用 MTranServer
        try:
            resp = requests.post(
                MTRAN_API,
                json={
                    "from": "auto",   # 自动检测源语言
                    "to": "zh",       # 目标语言：中文（改英文填 "en"、日文 "ja"、韩文 "ko"）
                    "text": translation_text
                },
                timeout=REQUEST_TIMEOUT
            )
            resp.raise_for_status()
            translated = resp.json().get("result", "")
            logger.info("[命中类型=MTranServer] %r -> %r", translation_text, translated)
        except requests.exceptions.Timeout:
            logger.error("[命中类型=失败] MTranServer 请求超时: %r", translation_text)
            translated = "[翻译超时]"
        except requests.exceptions.ConnectionError:
            logger.error("[命中类型=失败] 无法连接 MTranServer: %r", translation_text)
            translated = "[翻译服务未运行]"
        except Exception as e:
            logger.error("[命中类型=失败] 翻译异常: %s, 文本: %r", e, translation_text)
            translated = f"[翻译失败: {e}]"

        return jsonify(build_openai_response(translated)), 200

    except Exception as e:
        logger.exception("代理内部错误")
        return jsonify({"error": str(e)}), 500


@app.route("/", methods=["GET"])
def index():
    return "MTranServer OpenAI Proxy is running", 200


if __name__ == "__main__":
    logger.info("启动代理: http://%s:%d/v1/chat/completions", LISTEN_HOST, LISTEN_PORT)
    app.run(host=LISTEN_HOST, port=LISTEN_PORT, debug=False, threaded=False)
