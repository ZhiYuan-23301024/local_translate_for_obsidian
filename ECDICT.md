你的需求很清楚：Python 可调用的本地中文词典，要释义、最好有例句和注解。沿着这个方向，最契合的是 ECDICT（结构化）+ Python 接口，其次是 StarDict/MDX（富文本） 这条路。下面把能跑、能嵌进脚本的方案给你排好。

为什么 PyDictionary 之类的包不适合你

PyDictionary 是靠 WordNet（英文释义）+ Google 翻译 + synonym.com 拼出来的，本质是在线 API 聚合，不是本地词典；遇到网络不稳、翻译质量差，就是你说的"mtranserver 那类问题"。你现在要的是查得到、可复现、可脚本化的本地方案，所以直接排除。

真正能落地的有两条线，我分开讲。

🥇 首选：ECDICT + SQLite + stardict.py

ECDICT 是国内用得最广的开源英汉词库，76 万+ 词条，项目自带 
"stardict.py"，同时提供 
"DictCsv"、
"StarDict"（SQLite）、
"DictMySQL" 三个类，接口完全一致。这是你能找到的最接近"开箱即用 + Python 友好"的组合。

字段覆盖（这是关键）

字段 内容 对你是否有用

"word" 单词 基础

"phonetic" 音标 ✅

"pos" 词性 ✅

"definition" 英文释义 ✅

"translation" 中文释义 ✅ 核心

"collins" 柯林斯星级 ✅ 重要性

"oxford" 是否牛津核心词 ✅

"tag" 四六级/雅思/托福/GRE 标签 ✅

"bnc" / 
"frq" 传统/现代词频 ✅

"exchange" 词形变化 ✅

"detail" 扩展信息 ✅ 可能有例句/注解

"audio" 读音链接 需另配音频

💡 严格来说，ECDICT 的"例句"不是独立字段，而是散落在 
"definition"、
"translation"、
"detail" 里。能否拿到干净例句取决于你选的词典变体和预处理，我会把它作为"尽力提取，没有就降级"来处理，而不是保证一定有。
为什么选 SQLite 而不是 CSV

官方实测：CSV 查询约 80ms，SQLite 约 5ms，差距一个量级。Termux 上是 ARM 小核，这个差距会放大，所以无脑选 SQLite。

落地步骤

# 1. 拉项目
git clone https://gitcode.com/gh_mirrors/ec/ECDICT
cd ECDICT

# 2. （任选其一）拿到 SQLite 版词库
#    方式A：仓库自带 stardict.db
#    方式B：自己从 ecdict.csv 转
python -c "from stardict import StarDict; StarDict.build('ecdict.db', 'ecdict.csv')"

Python 调用示例

from stardict import StarDict

db = StarDict('ecdict.db')          # 指向 SQLite 文件

def lookup(word):
    r = db.query(word)
    if not r:
        # 模糊匹配兜底
        sug = db.match(word, limit=3, fuzzy=True)
        return None, sug
    return {
        'word':       r['word'],
        'phonetic':   r.get('phonetic', ''),
        'pos':        r.get('pos', ''),
        'definition': r.get('definition', ''),
        'translation':r.get('translation', ''),
        'tag':        r.get('tag', ''),
        'detail':     r.get('detail', ''),
    }, None

info, sugg = lookup('serendipity')
print(info)

返回就是一个普通 dict，随便你怎么处理——喂给 obsidian-hiword 的回调、写进笔记、生成 Anki 卡片都行。
"batch_query" 还支持一次查一批词，做生词本批量处理很顺。

踩坑提醒

- 首条查询会有索引加载开销，应用启动时预热一次即可
- 
"detail" 字段可能含 HTML 片段，需要的话自己 strip 一下
- 想筛"雅思核心词"：
"tag LIKE '%ielts%'"；想筛高频词：
"ORDER BY frq ASC"


考虑到你已经有一套 Termux + hiword 的工作流，最小改动路径是这样：

1. 先用 ECDICT + SQLite 把 Python 查词骨架搭起来，写一个 
"lookup.py"，接受命令行参数 
"python lookup.py serendipity" 输出 JSON
2. 让 obsidian-hiword 的回调直接调这个脚本，替换掉原来的 mtranserver 调用
3. 一段时间后如果你觉得释义太干，再叠加 StarDict 词典作为补充数据源，或者在 ECDICT 查不到时 fallback 到 pystardict

这样既能立刻用上，又为以后的富文本扩展留了口子。

