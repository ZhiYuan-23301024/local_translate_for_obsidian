# 本地词库 + 代理层智能分流实施方案

## 1. 背景与目标

**当前架构**：Obsidian (HiWords) → Flask 代理 (`:8081`) → MTranServer (`:8080`)

**痛点**：MTranServer 是句子级翻译引擎，对单个单词（尤其是生僻词、专业术语）的翻译准确度不足，缺乏音标、词性、例句等词典级信息。

**目标**：在代理层增加单词/句子识别能力——单词走本地 ECDICT SQLite 词库，句子仍走 MTranServer。

---

## 2. 单词 vs 句子判定规则

```python
import re

WORD_PATTERN = re.compile(r"^[a-zA-Z]+(?:[-'][a-zA-Z]+)*$")

def is_single_word(text: str) -> bool:
    """纯英文单词（可含连字符/撇号），不含空格，则为单词查询"""
    text = text.strip()
    return bool(WORD_PATTERN.match(text)) and len(text) <= 50
```

判定逻辑：输入文本去掉首尾空白后，若匹配 `^[a-zA-Z]+(?:[-'][a-zA-Z]+)*$` 且长度 ≤ 50，视为单词；否则视为句子/短语。

---

## 3. 项目文件结构

```
MyTranslate/
├── mtran_proxy.py          # 主代理（改造）
├── start.sh                # 启动脚本（不变）
├── word_lookup.py          # 新增：ECDICT 单词查询模块
├── ecdict.db               # 新增：ECDICT SQLite 词库文件
├── ECDICT.md               # 已有：方案参考文档
├── mtran.log
└── proxy.log
```

---

## 4. word_lookup.py — ECDICT 本地查词模块

```python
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
```

---

## 5. mtran_proxy.py 改造要点

在 `chat_completions()` 中，`extract_translation_text()` 之后、调用 MTranServer 之前，插入分流逻辑：

```python
from word_lookup import lookup as dict_lookup, fuzzy_lookup, format_result, is_single_word, is_available

# ... 在 chat_completions() 中，拿到 translation_text 之后：

if is_single_word(translation_text):
    logger.info("检测到单词查询: %r", translation_text)

    if is_available():
        info = dict_lookup(translation_text)
        if info:
            result = format_result(info)
            logger.info("本地词库命中: %s", translation_text)
            return jsonify(build_openai_response(result)), 200
        else:
            suggs = fuzzy_lookup(translation_text)
            if suggs:
                hint = "未找到该词。您是否要找:\n" + "\n".join(
                    f"  - {s['word']}: {s['translation']}" for s in suggs
                )
            else:
                hint = f"本地词库和模糊匹配均未找到 '{translation_text}'"
            logger.info("本地词库未命中: %s", translation_text)
            return jsonify(build_openai_response(hint)), 200
    else:
        # 词库文件不存在，降级走 MTranServer（单词翻译质量较差但聊胜于无）
        logger.warning("词库不可用，单词降级到 MTranServer: %s", translation_text)

# 句子/短语（或词库不可用时的单词降级）：继续走原来的 MTranServer 流程（不变）
```

---

## 6. 部署步骤

### Step 1 — 获取 ECDICT SQLite 词库

> 词库文件约 250MB，确保 Termux 有足够空间。

```bash
cd /data/data/com.termux/files/home/MyProject/MyTranslate

# 克隆 ECDICT 仓库（克隆到 /tmp 避免污染项目目录，只需要里面的词库文件）
git clone --depth 1 https://gitcode.com/gh_mirrors/ec/ECDICT /tmp/ecdict

# ECDICT 仓库自带 stardict.db（预构建的 SQLite 词库），直接复制并重命名
if [ -f /tmp/ecdict/stardict.db ]; then
    cp /tmp/ecdict/stardict.db ./ecdict.db
    echo "已从 stardict.db 复制完成"
else
    # 如果仓库没有预构建的 stardict.db，则从 ecdict.csv 自行构建
    echo "未找到 stardict.db，从 ecdict.csv 构建..."
    cd /tmp/ecdict
    python -c "from stardict import StarDict; StarDict.build('ecdict.db', 'ecdict.csv')"
    cp ecdict.db /data/data/com.termux/files/home/MyProject/MyTranslate/ecdict.db
    cd /data/data/com.termux/files/home/MyProject/MyTranslate
fi

# 清理
rm -rf /tmp/ecdict

# 验证
ls -lh ./ecdict.db
```

> 克隆到 `/tmp` 而非项目根目录，是为了只保留 `ecdict.db` 这一个产物文件，避免把整个 ECDICT 仓库（含 CSV、Python 脚本等）混入项目目录。

### Step 2 — 创建 word_lookup.py

将上面第 4 节的代码保存为 `word_lookup.py`，放在项目根目录。

### Step 3 — 修改 mtran_proxy.py

1. 在文件顶部（`from flask import Flask...` 之后）添加导入：
   ```python
   from word_lookup import lookup as dict_lookup, fuzzy_lookup, format_result, is_single_word, is_available
   ```

2. 在 `chat_completions()` 函数中，`logger.info("提取待翻译文本: %r", translation_text)` 之后、`if not translation_text:` 之后、MTranServer 调用之前，插入分流逻辑（见第 5 节）。

### Step 4 — 重启服务

```bash
cd /data/data/com.termux/files/home/MyProject/MyTranslate
pkill -f mtran_proxy.py
bash start.sh
```

### Step 5 — 验证

```bash
# 单词查询应走本地词库（返回含音标、词性、释义的格式化结果）
curl -s -X POST http://127.0.0.1:8081/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"文字:serendipity"}]}' | python -m json.tool

# 句子查询应仍走 MTranServer
curl -s -X POST http://127.0.0.1:8081/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"文字:how are you"}]}' | python -m json.tool
```

---

## 7. 边界情况处理

| 场景 | 行为 |
|------|------|
| 纯英文单词，词库命中 | 返回格式化释义（音标/词性/翻译） |
| 纯英文单词，词库未命中 | 返回模糊匹配建议列表 |
| 带连字符单词 (`self-esteem`) | 视为单词，走本地词库 |
| 英文短语/句子 | 视为句子，走 MTranServer |
| 中文/日文/韩文输入 | 不匹配单词正则，自动走 MTranServer |
| 数字+英文混合 (`iPhone15`) | 不匹配正则，走 MTranServer |
| 空文本 | 返回空响应 |
| SQLite 文件不存在 | 降级：全部走 MTranServer |

---

## 8. 扩展空间（可选后续）

- **MDX/StarDict 富文本词典叠加**：在 ECDICT 查不到或释义较干时 fallback 到 `pystardict`
- **批量查词**：使用 ECDICT 的 `batch_query` 接口一次性查询生词本
- **词频排序**：模糊匹配时按 `frq` 排序，优先展示高频词
- **IELTS/TOEFL 标签筛选**：在格式化输出中显示考试标签，方便备考用户
