# -*- coding: utf-8 -*-
"""把用户口语化的自我描述，改写成两条能直接喂给模型的设定。

用户的痛点是自己不会写提示词：写「温柔体贴」等于没写。这里让模型把口语描述
翻成行为约定——「人格设定」进系统提示词，「说话风格」进口吻那一行。
"""
from __future__ import annotations

import json
import re

try:
    from . import llm, providers
except ImportError:  # 脚本直接跑
    import llm
    import providers

SYSTEM = (
    "你负责把用户对『我自己是个什么样的人、平时怎么说话』的口语描述，"
    "改写成能直接放进提示词的设定。用户通常不擅长写提示词，描述会很粗糙。\n"
    "你的任务不是写一份『好男友行为守则』，而是让模型读完就知道**这个人长什么样**——"
    "换一个陌生人读了，也能认出他说话的样子。\n"
    "要求：\n"
    "- 只输出 JSON 对象，三个字段：persona、style、samples；\n"
    "- persona：第一人称『我』，写这个人的底色，必须覆盖：\n"
    "  ① 性格底色（嘴硬心软／直球／怂／爱贫嘴／慢半拍 这类，选最像的一个，别写『温柔体贴』）；\n"
    "  ② 最在意什么、什么情况下会炸；\n"
    "  ③ 三条以上行为约定，写『我会怎么做』，要具体到动作；\n"
    "- style：2到4条口吻规则——句长、标点、称呼、语气词、口头禅、禁用词；\n"
    "- samples：3到5句『我在某个场景下真的会这么说』的原话，每句 30 字以内，"
    "必须带场景前缀，例如『她说累的时候：那你先躺会儿，剩下的我来』。"
    "这些句子是让模型模仿语气用的，要像随手打的微信，不要书面语；\n"
    "- 全部第一人称；persona 不超过 300 字，style 不超过 120 字；\n"
    "- 不要堆抽象形容词（温柔、体贴、成熟）。每个判断都要能落到一句具体的话或动作上；\n"
    "- 不要编造用户没说过的身份、职业、经历；描述里没有的就留空不写；\n"
    "- 不要输出除 JSON 以外的任何文字。"
)


def _parse(raw: str) -> dict:
    text = (raw or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回可用的 JSON")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型返回的不是 JSON 对象")
    out = {}
    for key in ("persona", "style", "samples"):
        value = data.get(key)
        if isinstance(value, list):
            value = "\n".join(str(v).strip() for v in value if str(v).strip())
        out[key] = re.sub(r"\n{3,}", "\n\n", str(value or "")).strip()[:800]
    if not out["persona"] and not out["style"] and not out["samples"]:
        raise ValueError("模型返回的三段设定都是空的")
    return out


def compose(description: str, *, provider: str, model: str, key: str,
            base_url: str | None = None, relationship: str = "",
            timeout: float = 45) -> dict:
    """description: 用户口语化的自我描述。返回 {"persona": ..., "style": ...}。"""
    source = (description or "").strip()
    if not source:
        raise ValueError("先写几句你平时的样子")
    spec = providers.DRAFT_PROVIDERS[provider]
    parts = [f"我的描述：{source}"]
    if relationship.strip():
        parts.append(f"（我面对的关系：{relationship.strip()}）")
    raw = llm.chat(spec.protocol, base_url or spec.base, key, model or spec.default,
                   SYSTEM, ["\n".join(parts)], temperature=0.5, max_tokens=700,
                   thinking=False, extra_body=spec.extra(False), timeout=timeout)
    return _parse(raw)


if __name__ == "__main__":
    # 不联网，只验解析
    assert _parse('{"persona": "我话少", "style": "不用标点"}')["style"] == "不用标点"
    assert _parse('```json\n{"persona": "甲", "style": ["乙", "丙"], "samples": ["丁"]}\n```')["style"] == "乙\n丙"
    for bad in ("", "没有 json", '{"persona": "", "style": "", "samples": []}'):
        try:
            _parse(bad)
            raise SystemExit("应当报错: %r" % bad)
        except ValueError:
            pass
    print("persona_writer parse ok")
