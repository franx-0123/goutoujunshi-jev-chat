# -*- coding: utf-8 -*-
"""润色：把用户自己写的一句话修对（错别字、漏字、病句、标点），不改口吻、不加内容。

和「更像我一点」分工不同：那个改的是模型生成的候选，这个改的是用户亲手打的话。
"""
from __future__ import annotations

import re

try:
    from . import llm, providers
except ImportError:  # 脚本直接跑
    import llm
    import providers

SYSTEM = (
    "你是文字校对和润色，不是改写。用户会给你一句他自己打算发出去的中文消息，"
    "里面可能有错别字、漏字、多字、语病、标点混乱或者断句不清。\n"
    "硬规则：\n"
    "- 只修错别字、漏字、多字、语病、标点和断句；\n"
    "- 保留原意、原口吻、原态度强弱和大致长度，不要写得更文艺、更完整、更礼貌；\n"
    "- 不新增信息，不追加安慰、承诺或解释，不换称呼，不加 emoji（原文有的保留）；\n"
    "- 原文本来就没问题就原样返回，不要为了改而改；\n"
    "- 只输出润色后的那一句话本身：不加引号、不加前缀、不解释、不用 Markdown。"
)


def _clean(text: str) -> str:
    """模型偶尔会加引号、前缀或代码围栏，剥掉。"""
    out = (text or "").strip()
    out = re.sub(r"^```[a-zA-Z]*\n?|```$", "", out, flags=re.MULTILINE).strip()
    out = re.sub(r"^(?:润色后|修改后|改写后)\s*[:：]\s*", "", out)
    return out.strip().strip("\"'“”「」")


def polish(text: str, *, provider: str, model: str, key: str, relationship: str = "",
           style: str = "", persona: str = "", base_url: str | None = None,
           timeout: float = 30) -> str:
    """返回润色后的那一句。provider/model/key 跟起草用同一套配置。"""
    source = (text or "").strip()
    if not source:
        return ""
    spec = providers.DRAFT_PROVIDERS[provider]
    parts = [f"我打算这么说：{source}"]
    if relationship.strip():
        parts.append(f"（关系背景：{relationship.strip()}）")
    if persona.strip():
        parts.append(f"（我是这样的人：{persona.strip()}）")
    if style.strip():
        parts.append(f"（我的口吻习惯：{style.strip()}）")
    raw = llm.chat(spec.protocol, base_url or spec.base, key, model or spec.default,
                   SYSTEM, ["\n".join(parts)], temperature=0.2, max_tokens=400,
                   thinking=False, extra_body=spec.extra(False), timeout=timeout)
    return _clean(raw) or source


if __name__ == "__main__":
    # 不联网，只验清洗逻辑
    assert _clean('"有吧 你想干嘛"') == "有吧 你想干嘛"
    assert _clean("润色后：有吧 你想干嘛") == "有吧 你想干嘛"
    assert _clean('```\n有吧 你想干嘛\n```') == "有吧 你想干嘛"
    assert _clean("  ") == ""
    print("polish clean ok")
