# -*- coding: utf-8 -*-
"""调用 Jwiki 的检索（子进程），把命中的 wiki 页面注入起草提示词。

为什么调子进程而不是自己实现：Jwiki 的检索是 BM25 + 标题加权 + 主题词/别名覆盖 +
错字容错 + 时效衰减 + 拒答阈值，比我之前那套二元组+IDF 复杂得多，重写没有意义。
`query` 命令把结果 JSON 打在 stdout（计时信息走 stderr），解析很干净。

失败一律返回空——知识库是可选的，不能因为它挂掉让起草失败。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

DEFAULT_TOOL = r"C:\AI\goutou\vendor\Jwiki\tools\jwiki\jwiki.mjs"
PAGE_BUDGET = 900   # 每页注入多少字
TOTAL_BUDGET = 2200  # 整块上限，别把对话挤出上下文


def _node() -> str:
    return shutil.which("node") or shutil.which("node.exe") or ""


def available(tool_path: str, kb_dir: str) -> tuple:
    """返回 (能不能用, 原因)。设置页用它给个明确提示。"""
    if not _node():
        return False, "没找到 node（需要 Node ≥ 18）"
    tool = tool_path or DEFAULT_TOOL
    if not os.path.isfile(tool):
        return False, f"没找到 jwiki.mjs：{tool}"
    if not kb_dir or not os.path.isdir(kb_dir):
        return False, "知识库目录不存在"
    if not os.path.isfile(os.path.join(kb_dir, "corpus.json")):
        return False, "目录里没有 corpus.json（不是 Jwiki 知识库？）"
    return True, ""


def query(kb_dir: str, text: str, *, tool_path: str = DEFAULT_TOOL, k: int = 3,
          timeout: float = 25) -> dict | None:
    """跑一次 jwiki query，返回解析后的 JSON；任何失败都返回 None。"""
    ok, _why = available(tool_path, kb_dir)
    if not ok or not str(text or "").strip():
        return None
    cmd = [_node(), tool_path or DEFAULT_TOOL, "query", kb_dir, str(text)[:300],
           "--k", str(max(1, int(k)))]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=timeout,
                              cwd=os.path.dirname(tool_path) or None)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    raw = (done.stdout or b"").decode("utf-8", "replace").strip()
    if not raw.startswith("{"):
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _excerpt(kb_dir: str, relative: str, budget: int = PAGE_BUDGET) -> str:
    """读命中页面正文的开头部分。file 是相对知识库根的路径。"""
    if not relative:
        return ""
    path = os.path.join(kb_dir, str(relative).replace("/", os.sep))
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return ""
    text = text.strip()
    if text.startswith("---"):  # 去掉 frontmatter
        end = text.find("\n---", 3)
        if end > 0:
            text = text[end + 4:].strip()
    if len(text) <= budget:
        return text
    cut = text[:budget]
    for mark in ("\n## ", "\n\n", "\n"):
        pos = cut.rfind(mark)
        if pos > budget * 0.55:
            return cut[:pos].rstrip()
    return cut


def block(kb_dir: str, text: str, *, tool_path: str = DEFAULT_TOOL, k: int = 3,
          timeout: float = 25) -> tuple:
    """返回 (注入文本, 说明, 状态)。

    状态三态很关键：
      ok      —— 命中且够答，正常注入
      refused —— 库里有内容但不够答，注入为空；**不要回退到别的检索**，否则拒答就失去意义
      failed  —— 根本没跑起来（没 node、路径不对、超时），调用方可以回退到别的检索
    """
    data = query(kb_dir, text, tool_path=tool_path, k=k, timeout=timeout)
    if data is None:
        return "", "jwiki 没跑起来", "failed"
    pages = data.get("pages") or []
    if not data.get("sufficient"):
        why = str(data.get("sufficientWhy") or "库里没有足够依据")
        return "", f"拒答：{why}", "refused"
    # 只注入主题词真命中的页面：BM25 会把正文撞词但主题无关的页面也排进来
    # （实测「睡眠质量差」把「上线流程」一起带进来过），那种注入是纯噪声。
    on_topic = [p for p in pages if (p.get("hk") or 0) >= 1 or (p.get("strongHk") or 0) >= 1]
    if not on_topic:
        on_topic = pages[:1]
    parts, used, room = [], [], TOTAL_BUDGET
    for page in on_topic:
        if room <= 150:
            break
        body = _excerpt(kb_dir, page.get("file") or "", min(PAGE_BUDGET, room))
        if not body:
            continue
        title = str(page.get("title") or page.get("id") or "").strip()
        parts.append(f"【{title}】\n{body}")
        used.append(title or page.get("id") or "")
        room -= len(body)
    if not parts:
        return "", "命中了页面但读不到正文", "refused"
    label = "Jwiki:" + ",".join(x for x in used if x)
    return "\n\n".join(parts), label, "ok"


if __name__ == "__main__":
    import sys
    kb = sys.argv[1] if len(sys.argv) > 1 else ""
    print("可用性:", available(DEFAULT_TOOL, kb))
    for q in ("深睡怎么变多", "发酵温度对风味的影响", "股票怎么买"):
        body, label, ok = block(kb, q)
        print("\n问:", q, "| 够答:", ok, "|", label)
        print("   ", (body[:120].replace("\n", " ") + "…") if body else "(不注入)")
