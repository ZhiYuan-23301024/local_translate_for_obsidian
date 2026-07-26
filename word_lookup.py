#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地 ECDICT 单词查询模块
- 基于 SQLite，查询延迟 ~5ms
- 支持精确匹配 + 模糊匹配兜底
- 包含单词/句子判定逻辑
"""
import sqlite3
import os
import re
import logging
from typing import Optional

logger = logging.getLogger("word-lookup")

DB_PATH = os.path.join(os.path.dirname(__file__), "ecdict.db")

# 单词判定正则：纯英文字母，可含连字符/撇号，不含空格
WORD_PATTERN = re.compile(r"^[a-zA-Z]+(?:[-'][a-zA-Z]+)*$")


def is_single_word(text: str) -> bool:
    """纯英文单词（可含连字符/撇号），不含空格，长度 ≤ 50，则为单词查询"""
    text = text.strip()
    return bool(WORD_PATTERN.match(text)) and len(text) <= 50

# 首次查询预热用的全局连接（线程不安全，但 Flask 单线程足够）
_conn: Optional[sqlite3.Connection] = None
_db_missing: bool = False          # 标记 DB 文件是否缺失


def _get_conn() -> Optional[sqlite3.Connection]:
    global _conn, _db_missing
    if _db_missing:
        return None
    if _conn is None:
        if not os.path.exists(DB_PATH):
            logger.warning("词库文件不存在: %s，将降级到 MTranServer", DB_PATH)
            _db_missing = True
            return None
        _conn = sqlite3.connect(DB_PATH)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA cache_size=-8000")
        _conn.execute("SELECT COUNT(*) FROM stardict")
    return _conn


def is_available() -> bool:
    """检查本地词库是否可用"""
    return os.path.exists(DB_PATH)


def lookup(word: str) -> Optional[dict]:
    """精确查询，命中返回 dict，否则 None（包括 DB 不可用时返回 None）"""
    conn = _get_conn()
    if conn is None:
        return None
    row = conn.execute(
        "SELECT * FROM stardict WHERE word = ?", (word.lower(),)
    ).fetchone()
    if not row:
        return None
    return {
        "word":        row["word"],
        "phonetic":    row["phonetic"] or "",
        "pos":         row["pos"] or "",
        "definition":  row["definition"] or "",
        "translation": row["translation"] or "",
        "tag":         row["tag"] or "",
        "collins":     row["collins"] or "",
        "oxford":      row["oxford"] or "",
        "bnc":         row["bnc"] or "",
        "frq":         row["frq"] or "",
        "exchange":    row["exchange"] or "",
        "detail":      row["detail"] or "",
    }


def fuzzy_lookup(word: str, limit: int = 3) -> list:
    """模糊匹配，返回候选词列表（DB 不可用时返回空列表）"""
    conn = _get_conn()
    if conn is None:
        return []
    rows = conn.execute(
        "SELECT word, translation FROM stardict "
        "WHERE word LIKE ? "
        "ORDER BY frq ASC LIMIT ?",
        (f"{word.lower()}%", limit)
    ).fetchall()
    return [{"word": r["word"], "translation": r["translation"]} for r in rows]


def format_result(info: dict) -> str:
    """将查询结果格式化为 HiWords 可展示的文本"""
    parts = [info["word"]]

    if info["phonetic"]:
        parts.append(f"/{info['phonetic']}/")
    if info["pos"]:
        parts.append(f"<{info['pos']}>")
    if info["tag"]:
        parts.append(f"[{info['tag']}]")

    parts.append("")  # 空行
    parts.append(info["translation"])

    if info["definition"]:
        parts.append(f"\n释义: {info['definition']}")

    return "\n".join(parts)
