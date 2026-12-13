# -*- coding: utf-8 -*-
r"""MCP 服务（stdio 传输）：把「传文件」暴露成工具给外部客户端调用。

为什么是手写而不是官方 SDK：本机 venv 里没装 `mcp`，装它要拉一堆依赖；
MCP 的 stdio 传输就是「一行一个 JSON-RPC 2.0 消息」，协议面前只有 initialize /
tools/list / tools/call 三个请求，手写反而更可控、零安装。

铁律：**stdout 只允许出现 JSON-RPC 消息**。任何日志走 stderr，否则客户端解析会炸。

启动：
    <venv>\python.exe mcp_server.py

开关（config.json）：
    upload_enabled    false = 工具连上也会拒绝（默认关）
    upload_dir        落盘目录
    upload_max_bytes  单文件上限
    upload_allowed_ext 允许的扩展名，空数组 = 任意类型
"""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")


def _load_transfer():
    """按文件路径加载 core/transfer.py。

    故意不用 `from core.transfer import ...`：MCP 服务是个独立进程，但测试里
    `core` 可能被桩替换过（sys.modules 里是个非包对象），按路径加载才稳。
    """
    path = os.path.join(HERE, "core", "transfer.py")
    spec = importlib.util.spec_from_file_location("_goutou_transfer", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_module(name: str):
    """按路径加载 core/<name>.py（理由同 _load_transfer）。"""
    path = os.path.join(HERE, "core", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"_goutou_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_transfer_mod = _load_transfer()
_send_mod = _load_module("sendfile")
SendFileError = _send_mod.SendFileError
DEFAULT_DIR = _transfer_mod.DEFAULT_DIR
DEFAULT_MAX_BYTES = _transfer_mod.DEFAULT_MAX_BYTES
TransferError = _transfer_mod.TransferError
transfer = _transfer_mod.transfer
recent = _transfer_mod.recent

PROTOCOL = "2024-11-05"
SUPPORTED = {"2024-11-05", "2025-03-26", "2025-06-18"}
SERVER = {"name": "goutou-upload", "version": "1.1.0"}

TRANSFER_TOOL = {
    "name": "transfer_file",
    "description": (
        "把文件传送到本机目标目录。来源三选一：source_path（本机绝对路径）、"
        "content（文本内容，需同时给 filename）、content_base64（二进制，需 filename）。"
        "同名不覆盖，按时间戳新建。超过大小上限或类型不允许会明确报错。"
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "source_path": {"type": "string", "description": "本机文件的绝对路径"},
            "content": {"type": "string", "description": "文本内容（UTF-8）"},
            "content_base64": {"type": "string", "description": "二进制内容的 base64"},
            "filename": {"type": "string", "description": "落盘文件名；用 content/*_base64 时必填"},
            "target_dir": {"type": "string", "description": "覆盖默认目标目录（可选）"},
        },
        "anyOf": [{"required": ["source_path"]},
                  {"required": ["content", "filename"]},
                  {"required": ["content_base64", "filename"]}],
        "additionalProperties": False,
    },
}

LIST_TOOL = {
    "name": "list_transfers",
    "description": (
        "列出最近的传输记录（成功和失败都在内），最新的在前。"
        "用于确认上一次传输落到哪里、失败原因是什么。"
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "minimum": 1, "maximum": 500,
                      "description": "返回几条，默认 20"},
        },
        "additionalProperties": False,
    },
}

SEND_TOOL = {
    "name": "send_file",
    "description": (
        "把文件发到微信当前打开的会话（真的发给对方，不是本地保存）。"
        "会先把文件归档到本地目录，再模拟点击「文件」→ 选中 → 发送。"
        "dry_run=true 只做到「已选中文件」不发送，用于验证链路而不打扰对方。"
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "source_path": {"type": "string", "description": "要发送的本机文件绝对路径"},
            "dry_run": {"type": "boolean", "description": "只选中不发送，默认 false"},
            "contact": {"type": "string",
                        "description": "目标会话名（如「清水」）。给了就 OCR 校验当前会话标题，"
                                       "不一致直接拒绝，避免发错人"},
            "verify_title": {"type": "boolean",
                             "description": "是否校验会话标题，默认 true；关掉就发到当前会话"},
        },
        "required": ["source_path"],
        "additionalProperties": False,
    },
}

TOOLS = [TRANSFER_TOOL, SEND_TOOL, LIST_TOOL]


def _config() -> dict:
    """直接读 config.json：MCP 是独立进程，不为它引入 app.settings 的依赖链。"""
    try:
        with open(CONFIG, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    try:
        max_bytes = int(data.get("upload_max_bytes") or DEFAULT_MAX_BYTES)
    except (TypeError, ValueError):
        max_bytes = DEFAULT_MAX_BYTES
    exts = data.get("upload_allowed_ext") or []
    if isinstance(exts, str):
        exts = [x for x in exts.replace(",", " ").split() if x]
    if not isinstance(exts, list):
        exts = []
    return {
        "enabled": bool(data.get("upload_enabled", False)),
        "wechat": bool(data.get("wechat_send_enabled", False)),
        "dir": str(data.get("upload_dir") or DEFAULT_DIR),
        "max_bytes": max_bytes if max_bytes > 0 else DEFAULT_MAX_BYTES,
        "allowed_ext": [str(x) if str(x).startswith(".") else "." + str(x)
                        for x in exts if str(x).strip()],
    }


def _log(message: str) -> None:
    sys.stderr.write(f"[mcp] {message}\n")
    sys.stderr.flush()


def _reply(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _error(mid, code: int, message: str, data=None) -> None:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    _reply({"jsonrpc": "2.0", "id": mid, "error": err})


def _result(mid, payload: dict) -> None:
    _reply({"jsonrpc": "2.0", "id": mid, "result": payload})


def _fail(mid, code: str, message: str) -> None:
    _result(mid, {"content": [{"type": "text",
                               "text": json.dumps({"ok": False, "code": code,
                                                   "message": message},
                                                  ensure_ascii=False)}],
                  "isError": True})


def _ok(mid, payload) -> None:
    _result(mid, {"content": [{"type": "text",
                               "text": json.dumps(payload, ensure_ascii=False)}],
                  "isError": False})


def _do_transfer(args: dict, cfg: dict):
    return transfer(
        args.get("source_path"),
        content=args.get("content"),
        content_base64=args.get("content_base64"),
        filename=args.get("filename"),
        target_dir=args.get("target_dir") or cfg["dir"],
        max_bytes=cfg["max_bytes"],
        allowed_ext=cfg["allowed_ext"],
    )


def _do_list(args: dict, _cfg: dict):
    try:
        limit = int(args.get("limit") or 20)
    except (TypeError, ValueError):
        raise TransferError("bad_input", "limit 必须是整数") from None
    if not 1 <= limit <= 500:
        raise TransferError("bad_input", "limit 必须在 1~500 之间")
    items = recent(limit)
    return {"ok": True, "count": len(items), "items": items}


def _do_send(args: dict, cfg: dict):
    if not cfg.get("wechat"):
        raise TransferError("disabled",
                            "微信发送未启用：请在 config.json 设 wechat_send_enabled=true")
    source = str(args.get("source_path") or "").strip()
    if not source:
        raise TransferError("bad_input", "需要 source_path")
    # 已经在归档目录里的文件不必再复制一遍，否则会叠出两层时间戳
    if os.path.normcase(os.path.dirname(os.path.abspath(source))) == os.path.normcase(
            os.path.abspath(cfg["dir"])):
        name = os.path.basename(source)
        if not os.path.isfile(source):
            raise TransferError("not_found", f"文件不存在：{source}")
        size = os.path.getsize(source)
        if size > cfg["max_bytes"]:
            raise TransferError("too_large", f"文件 {size} 字节，超过上限 {cfg['max_bytes']} 字节")
        archived = {"target": os.path.abspath(source), "bytes": size,
                    "sha256": _transfer_mod._digest(source)[0], "filename": name}
    else:
        archived = transfer(source, target_dir=cfg["dir"], max_bytes=cfg["max_bytes"],
                            allowed_ext=cfg["allowed_ext"])
    try:
        outcome = _send_mod.send_file(
            archived["target"],
            dry_run=bool(args.get("dry_run")),
            max_bytes=cfg["max_bytes"],
            contact=(str(args.get("contact") or "").strip() or None),
            verify_title=bool(args.get("verify_title", True)),
        )
    except SendFileError as exc:
        raise TransferError(exc.code, f"{exc.message}（文件已归档：{archived['target']}）") from exc
    return {"ok": True, "sent": bool(outcome.get("sent")),
            "dry_run": bool(outcome.get("dry_run")),
            "chat": outcome.get("chat") or "",          # 发前 OCR 校验过的会话名，回执留证
            "contact": str(args.get("contact") or "").strip() or None,
            "archived": archived["target"], "bytes": archived["bytes"],
            "sha256": archived["sha256"], "source": source}


HANDLERS = {"transfer_file": _do_transfer, "send_file": _do_send,
            "list_transfers": _do_list}


def _call_tool(mid, params: dict) -> None:
    name = str(params.get("name") or "")
    args = params.get("arguments") or {}
    handler = HANDLERS.get(name)
    if handler is None:
        _fail(mid, "unknown_tool", f"未知工具：{name}（可用：{', '.join(HANDLERS)}）")
        return

    cfg = _config()
    if not cfg["enabled"]:
        _fail(mid, "disabled", "传文件功能未启用：请在 config.json 设 upload_enabled=true")
        return

    try:
        payload = handler(args, cfg)
    except TransferError as exc:
        _log(f"{exc.code}: {exc.message}")
        _fail(mid, exc.code, exc.message)
        return
    except Exception as exc:  # noqa: BLE001 —— 兜底也要回给客户端，不能静默
        _log(traceback.format_exc())
        _fail(mid, "internal", f"{type(exc).__name__}: {exc}")
        return

    if name == "transfer_file":
        _log(f"已传输 {payload['bytes']}B -> {payload['target']}")
    _ok(mid, payload)


def handle(message) -> None:
    """处理一条 JSON-RPC 消息。通知（无 id）不回。"""
    if not isinstance(message, dict):
        _error(None, -32600, "消息必须是 JSON 对象")
        return
    mid = message.get("id")
    method = str(message.get("method") or "")
    params = message.get("params") or {}
    is_notification = "id" not in message

    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in SUPPORTED else PROTOCOL
        _result(mid, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER,
        })
    elif method in ("notifications/initialized", "initialized"):
        pass  # 通知，不回
    elif method == "ping":
        _result(mid, {})
    elif method == "tools/list":
        _result(mid, {"tools": TOOLS})
    elif method == "tools/call":
        _call_tool(mid, params)
    else:
        if is_notification:
            return
        _error(mid, -32601, f"不支持的方法：{method}")


def main() -> int:
    _log("stdio 就绪，工具 " + ", ".join(t["name"] for t in TOOLS) + f"；配置：{_config()}")
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError as exc:
            _error(None, -32700, f"JSON 解析失败：{exc}")
            continue
        try:
            handle(message)
        except Exception:  # noqa: BLE001
            _log(traceback.format_exc())
            _error(message.get("id") if isinstance(message, dict) else None,
                   -32603, "服务器内部错误")
    return 0


if __name__ == "__main__":
    sys.exit(main())
