# -*- coding: utf-8 -*-
"""从仓库自带的参考资料里挑一篇，注入起草提示词。

44 篇、约 300 KB，不可能整篇塞进提示词。这里用一张**意图关键词表**做路由：
当前对话 + 判断结果里出现哪些词，就挑对应的那篇，注入开头一截（默认 1600 字）。
纯本地、不联网、不加依赖；挑中哪篇会写进日志，可解释。

为什么不用向量检索：这 44 篇的主题是很清楚的场景分类（吵架/安慰/邀约/退出…），
关键词表命中率够高，而且不引入 embedding 模型和额外延迟。
"""
from __future__ import annotations

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
PRACTICAL = "references/practical/"
KNOWLEDGE = "references/knowledge/"

BUDGET = 1600  # 注入多少字符：够带出原则和结构，又不至于把对话挤出上下文

# 没有明显命中时的兜底：这篇讲的就是「把目标编成一句能发的话」，对起草最通用
DEFAULT = PRACTICAL + "实战话术编排器：从一句回复到后续分支.md"

# (关键词, 参考资料)。顺序无所谓，命中数最高的那条胜出。
TOPICS = [
    (("生气", "吵架", "强硬", "态度", "敷衍", "冷战", "凶", "指责", "道歉", "冲突", "不满", "抱怨"),
     PRACTICAL + "万能吵架技巧：理性冲突处理指南.md"),
    (("累", "难受", "想哭", "哭了", "情绪", "低落", "烦", "压力大", "安慰", "心疼"),
     PRACTICAL + "为他人提供情绪价值：温暖且有效的回应指南.md"),
    (("约", "见面", "出来", "第一次", "碰面", "一起吃"),
     PRACTICAL + "主动表达、第一次见面与自然接触.md"),
    (("夸", "好看", "厉害", "优秀", "棒"),
     PRACTICAL + "万能夸人的话术技巧：真诚认可的实用指南.md"),
    (("尴尬", "冷场", "接不上", "不会接", "说错话"),
     PRACTICAL + "化解尴尬：轻松救场的实用指南.md"),
    (("表白", "喜欢她", "主动", "追", "推进", "暧昧"),
     PRACTICAL + "聊天化被动为主动：引导互动的实用指南.md"),
    (("分手", "退出", "不想聊", "单方面", "投入", "凉了", "不回了", "已读"),
     PRACTICAL + "关系投入失衡：互惠判断、降级投入与退出决策.md"),
    (("拒绝", "借钱", "不好意思", "推掉", "不想去"),
     PRACTICAL + "高情商拒绝他人：体面护边界的实用指南.md"),
    (("领导", "老板", "同事", "上司", "职场"),
     PRACTICAL + "获得领导青睐：从价值匹配到信任建立的实用指南.md"),
    (("接话", "怎么回", "不会聊", "尬聊", "聊死"),
     PRACTICAL + "巧妙接话技巧：让沟通更流畅的实用指南.md"),
    (("MBTI", "人格", "性格类型"),
     KNOWLEDGE + "04-MBTI人格与匹配.md"),
    (("依恋", "回避型", "焦虑型", "安全感"),
     KNOWLEDGE + "03-依恋理论与情绪调节.md"),
]


def _score(query: str, keywords: tuple) -> int:
    return sum(1 for word in keywords if word in query)


def pick(query: str) -> tuple:
    """返回 (相对路径, 命中次数)。命中 0 次就用兜底那篇。"""
    text = str(query or "")
    best_path, best_score = "", 0
    for keywords, path in TOPICS:
        score = _score(text, keywords)
        if score > best_score:
            best_path, best_score = path, score
    if best_score <= 0:
        return DEFAULT, 0
    return best_path, best_score


def excerpt(relative_path: str, budget: int = BUDGET) -> str:
    """读一篇的开头部分。读不到就返回空串——知识库是可选的，不该让起草失败。"""
    path = os.path.join(ROOT, relative_path.replace("/", os.sep))
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return ""
    text = text.strip()
    if len(text) <= budget:
        return text
    cut = text[:budget]
    for mark in ("\n## ", "\n\n", "\n"):  # 尽量断在段落或小标题之后
        pos = cut.rfind(mark)
        if pos > budget * 0.6:
            return cut[:pos].rstrip()
    return cut


def lookup(query: str, budget: int = BUDGET) -> tuple:
    """返回 (路径, 摘录, 命中次数)。路径为空表示没取到内容。"""
    path, score = pick(query)
    text = excerpt(path, budget)
    return (path if text else ""), text, score


if __name__ == "__main__":
    # 不联网：只验路由挑不挑得对
    cases = [
        ("她生气了 说我说话太强硬", "吵架"),
        ("她说最近很累 我该怎么安慰", "情绪价值"),
        ("怎么约她出来 第一次见面", "见面"),
        ("她说要分手 我想体面退出", "投入失衡"),
        ("不知道怎么接话 老是聊死", "接话"),
        ("我想跟她表白", "被动为主动"),
    ]
    bad = 0
    for query, hint in cases:
        path, score = pick(query)
        ok = hint in path
        bad += 0 if ok else 1
        print("%s %-24s → %-40s 命中 %d" % ("✓" if ok else "✗", query[:22], os.path.basename(path)[:38], score))
    assert bad == 0, f"{bad} 条路由没挑对"
    print("kb routing ok")

# ---------------------------------------------------------------- 自定义知识库
# 用户把自己的专业资料（健康、法律、某个行业…）放进一个目录，这里按关键词检索最相关的段落。
# 中文没有空格，用「二元组 + IDF」打分：出现得越罕见的词命中权重越高，够用且不需要 embedding。

USER_DIR_DEFAULT = r"C:\AI\goutou\知识库"
USER_EXTS = (".md", ".txt")
CHUNK = 700        # 每段大约多少字：够完整表达一个知识点，又不至于太泛
USER_BUDGET = 2000  # 一次注入多少字

_user_cache = {"stamp": None, "chunks": []}


def _bigrams(text: str) -> set:
    """中文二元组集合，去掉空白和标点。"""
    clean = re.sub(r"[\s\W_]+", "", str(text or ""))
    return {clean[i:i + 2] for i in range(len(clean) - 1)} if len(clean) >= 2 else set()


def _split_chunks(text: str, size: int = CHUNK) -> list:
    """按小标题切段（每段带自己的标题），过长再按句号断。

    这段粒度很关键：整篇当一个片段，检索永远命中开头那一段，等于没检索。
    """
    text = re.sub(r"\r\n?", "\n", str(text or "")).strip()
    if not text:
        return []
    sections, head, buf = [], "", []
    for line in text.split("\n"):
        if re.match(r"^#{1,6}\s", line.strip()):
            if "\n".join(buf).strip() or head:
                body = "\n".join(buf).strip()
                if body:
                    sections.append((head + "\n" + body).strip())
            head, buf = line.strip(), []
        else:
            buf.append(line)
    body = "\n".join(buf).strip()
    if body or head:
        sections.append((head + "\n" + body).strip() if head else body)
    sections = [s for s in sections if len(re.sub(r"\s", "", s)) >= 20]

    out = []
    for section in sections:
        if len(section) <= size * 1.6:
            out.append(section)
            continue
        cut = ""
        for sentence in re.split(r"(?<=[。！？；\n])", section):
            if cut and len(cut) + len(sentence) > size:
                out.append(cut.strip())
                cut = ""
            cut += sentence
        if cut.strip():
            out.append(cut.strip())
    return out


def index_user(directory: str) -> list:
    """扫描目录建索引（带 mtime 缓存）。返回 [(相对路径, 段落, 二元组集合)]。"""
    directory = str(directory or "").strip()
    if not directory or not os.path.isdir(directory):
        return []
    files = []
    for base, _dirs, names in os.walk(directory):
        for name in names:
            if name.lower().endswith(USER_EXTS):
                files.append(os.path.join(base, name))
    files.sort()
    stamp = tuple((f, os.path.getmtime(f)) for f in files)
    if _user_cache["stamp"] == stamp:
        return _user_cache["chunks"]
    chunks = []
    for path in files:
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        for piece in _split_chunks(text):
            chunks.append((os.path.relpath(path, directory), piece, _bigrams(piece)))
    _user_cache.update(stamp=stamp, chunks=chunks)
    return chunks


def stats(directory: str) -> tuple:
    """(文件数, 段落数)，设置页用来告诉用户扫到了什么。"""
    chunks = index_user(directory)
    return len({name for name, _t, _g in chunks}), len(chunks)


def search(query: str, directory: str, topk: int = 2,
           min_score: float = 1.0) -> list:
    """检索用户知识库，返回 [(相对路径, 段落, 分数)]，按分数降序。"""
    chunks = index_user(directory)
    grams = _bigrams(query)
    if not chunks or not grams:
        return []
    total = len(chunks)
    df = {}
    for _name, _text, bag in chunks:
        for gram in grams & bag:
            df[gram] = df.get(gram, 0) + 1
    scored = []
    for name, text, bag in chunks:
        shared = grams & bag
        if not shared:
            continue
        # IDF：越冷门的词命中越值钱，压掉「的」「我们」这类高频噪声
        score = sum(1.0 if df[g] <= 1 else 0.6 if df[g] <= 3 else 0.25 for g in shared)
        if score >= min_score:
            scored.append((name, text, round(score, 2)))
    scored.sort(key=lambda row: -row[2])
    return scored[:max(1, int(topk))]


def user_block(query: str, directory: str, topk: int = 2,
               budget: int = USER_BUDGET) -> tuple:
    """拼成一段可注入的文本，返回 (文本, 命中列表)。预算用完就停。"""
    hits = search(query, directory, topk)
    if not hits:
        return "", []
    parts, used = [], []
    room = budget
    for name, text, score in hits:
        piece = text if len(text) <= room else text[:room]
        if not piece.strip():
            break
        parts.append(f"【{name}】\n{piece.strip()}")
        used.append((name, score))
        room -= len(piece)
        if room <= 150:
            break
    return "\n\n".join(parts), used
