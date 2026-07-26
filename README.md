# MyTranslate — 本地翻译服务栈

基于 **MTranServer** + **ECDICT 本地词库** 的离线翻译方案，为 [Obsidian](https://obsidian.md/) + [HiWords](https://github.com/luohua123/hiwords) 插件提供翻译与查词能力。

## 架构概览

```
HiWords (划词) → OpenAI API 格式
       ↓
Flask 代理 (port 8081)  ─── 单词 ──→ ECDICT SQLite 本地词库 (音标/释义/词频)
       ↓                   句子
  MTranServer (port 8080) ────→ 句子级翻译 (en→zh 等)
```

- **单词**（纯英文字母，无空格）：走本地 ECDICT 词库，返回音标、词性、中文释义、英文释义、词频等信息
- **句子/短语**：走 MTranServer 翻译引擎
- **本地词库不可用时**（如 `ecdict.db` 缺失）：自动降级，全部走 MTranServer

## 项目文件

| 文件 | 作用 |
|------|------|
| `mtran_proxy.py` | Flask 代理，接收 OpenAI API 请求并智能分流 |
| `word_lookup.py` | ECDICT 本地词库查询模块（精确匹配 + 模糊匹配） |
| `start.sh` | 一键启动脚本（MTranServer + Flask 代理） |
| `ecdict.db` | ECDICT SQLite 词库文件（约 250MB，已 gitignore） |

## 安装与配置

### 前置条件

- **Node.js**（运行 MTranServer）
- **Python 3** + pip（运行 Flask 代理）
- **Git**（拉取 ECDICT 词库）

### 1. 安装 MTranServer

MTranServer 是一个 Node.js 本地翻译引擎，支持多语言互译。

```bash
# 全局安装 MTranServer
npm install -g mtranserver

# 验证安装
npx mtranserver --version
```

首次启动时会自动下载翻译模型，请保持网络畅通。

### 2. 安装 Python 依赖

```bash
pip install flask requests
```

### 3. 获取 ECDICT 本地词库

ECDICT 是开源英汉词典库，包含约 76 万词条，提供音标、词性、释义、词频、考试标签等信息。

```bash
# 克隆 ECDICT 仓库（只需要词库文件，克隆到临时目录）
git clone --depth 1 https://github.com/skywind3000/ECDICT /tmp/ecdict

# 复制预构建的 SQLite 词库到项目目录
cp /tmp/ecdict/stardict.db ./ecdict.db

# 清理临时文件
rm -rf /tmp/ecdict

# 验证
ls -lh ecdict.db
```

如果仓库没有预构建的 `stardict.db`，可以从 CSV 自行构建：

```bash
cd /tmp/ecdict
pip install -r requirements.txt
python -c "from stardict import StarDict; StarDict.build('ecdict.db', 'ecdict.csv')"
cp ecdict.db /path/to/MyTranslate/ecdict.db
```

> `ecdict.db` 约 250MB。如果不需要本地词库功能，可以跳过此步骤，代理会自动降级到 MTranServer。

### 4. 配置

编辑 `mtran_proxy.py` 顶部的可配置项：

```python
MTRAN_API = "http://127.0.0.1:8080/translate"   # MTranServer 地址
LISTEN_HOST = "127.0.0.1"                        # 监听地址（本地回环保证隐私）
LISTEN_PORT = 8081                               # 代理端口
MODEL_NAME = "mtranserver-local"                 # 返回给客户端的模型名
REQUEST_TIMEOUT = 15                             # 翻译超时（秒）
```

如需更改目标语言（默认为 `zh`），编辑 `mtran_proxy.py` 中：

```python
"to": "zh",  # 改英文填 "en"、日文 "ja"、韩文 "ko"
```

## 启动

```bash
# 一键启动 MTranServer + Flask 代理
bash start.sh
```

启动后：
- **MTranServer**: `http://127.0.0.1:8080`
- **Flask 代理**: `http://127.0.0.1:8081/v1/chat/completions`

### 手动启动（分步）

```bash
# 1. 启动 MTranServer（单线程模式，低功耗）
export UV_THREADPOOL_SIZE=1
export MT_TRAN_WORKERS=1
npx mtranserver@latest --host 127.0.0.1 --port 8080 &

# 2. 启动 Flask 代理
python mtran_proxy.py &
```

## 与 HiWords 对接

在 Obsidian HiWords 插件中配置自定义 API：

| 配置项 | 值 |
|--------|-----|
| API 地址 | `http://127.0.0.1:8081/v1/chat/completions` |
| API Key | 任意值（本地代理不校验） |
| Model | `mtranserver-local` |

## 验证

```bash
# 单词查询（走本地词库 — 返回音标/词性/释义）
curl -s -X POST http://127.0.0.1:8081/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"文字:serendipity"}]}'

# 句子查询（走 MTranServer 翻译）
curl -s -X POST http://127.0.0.1:8081/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"文字:how are you"}]}'

# 带拼写错误的单词（触发模糊匹配建议）
curl -s -X POST http://127.0.0.1:8081/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"文字:serendipitty"}]}'
```

## 边界情况

| 场景 | 行为 |
|------|------|
| 纯英文单词，词库命中 | 返回音标/词性/中文释义/英文释义 |
| 纯英文单词，词库未命中 | 返回模糊匹配建议列表 |
| 带连字符单词 (`self-esteem`) | 视为单词，走本地词库 |
| 英文短语/句子 | 走 MTranServer 翻译 |
| 中文/日文/韩文输入 | 走 MTranServer 翻译 |
| 数字+英文混合 (`iPhone15`) | 走 MTranServer 翻译 |
| 空文本 | 返回空响应 |
| `ecdict.db` 文件缺失 | 自动降级，全部走 MTranServer |

## 日志

- **代理日志**：`proxy.log`（请求详情、命中类型、错误信息）
- **MTranServer 日志**：`mtran.log`
- 代理同时输出到终端，方便调试

## 许可证

本项目代码部分仅供参考和学习使用。
- **MTranServer** 有其自身许可证
- **ECDICT** 基于 [CDICT](http://www.pdawiki.com) 的词典数据，使用时请遵守其许可要求
