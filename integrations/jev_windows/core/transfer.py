# -*- coding: utf-8 -*-
"""传文件：把文件安全落到目标目录。

契约（MCP 工具与界面共用同一套，别写两份）：
- 来源三选一：source_path（本机路径）/ content（文本）/ content_base64（二进制）
- 同名不覆盖：按 `名字-YYYYMMDD-HHMMSS.ext` 新建；同一秒内重名再补 -1、-2
- 落盘原子：先写 `.tmp` 再 os.replace，中途失败不会留半个文件
- 失败必须抛 TransferError（带 code），不允许静默丢弃

大小上限与允许类型来自 config.json，默认 50MB、任意类型。
"""
from __future__ import annotations

import base64
import binascii
import datetime as _dt
import json
import hashlib
import os
import re
import shutil

DEFAULT_DIR = r"C:\AI\goutou\上传"
DEFAULT_MAX_BYTES = 50 * 1024 * 1024  # 50 MB
CHUNK = 1024 * 1024

_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

# 传输流水：一行一条 JSON（JSONL）。放应用目录而不是上传目录，避免污染对方要用的文件夹。
LOG_PATH = os.environ.get("GOUTOU_TRANSFER_LOG") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "transfer.log.jsonl")


class TransferError(Exception):
    """带机器可读 code 的传输错误。调用方靠 code 分支，靠 message 给人看。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _safe_name(name: str) -> str:
    """只留文件名部分，去掉 Windows 非法字符和路径分隔符。"""
    base = os.path.basename(str(name or "").replace("\\", "/").strip())
    base = _BAD_NAME.sub("_", base).strip(" .")
    if not base:
        raise TransferError("bad_input", "文件名无效（为空或全是非法字符）")
    if len(base) > 180:
        stem, ext = os.path.splitext(base)
        base = stem[:170] + ext[:9]
    return base


def _free_path(directory: str, name: str) -> tuple:
    """返回 (可用路径, 是否改过名)。同名时按时间戳新建，不做覆盖。"""
    path = os.path.join(directory, name)
    if not os.path.exists(path):
        return path, False
    stem, ext = os.path.splitext(name)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = os.path.join(directory, f"{stem}-{stamp}{ext}")
    serial = 1
    while os.path.exists(candidate):
        candidate = os.path.join(directory, f"{stem}-{stamp}-{serial}{ext}")
        serial += 1
        if serial > 999:
            raise TransferError("collision", f"同一秒内重名超过 999 次：{name}")
    return candidate, True


def _allowed(name: str, allowed_ext) -> bool:
    """allowed_ext 为空表示放行任意类型（大小仍然受限）。"""
    if not allowed_ext:
        return True
    ext = os.path.splitext(name)[1].lower()
    return ext in {str(x).lower() if str(x).startswith(".") else "." + str(x).lower()
                   for x in allowed_ext}


def _digest(path: str) -> tuple:
    sha, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        while True:
            block = handle.read(CHUNK)
            if not block:
                break
            sha.update(block)
            size += len(block)
    return sha.hexdigest(), size


def _human(size: int) -> str:
    """给人看的大小：小于 1MB 用字节，避免出现「0.0MB > 0.0MB」这种没用的信息。"""
    return f"{size} 字节" if size < 1048576 else f"{size / 1048576:.1f}MB"


def _transfer(source_path: str | None = None, *, content: str | None = None,
             content_base64: str | None = None, filename: str | None = None,
             target_dir: str | None = None, max_bytes: int | None = None,
             allowed_ext=None) -> dict:
    """执行一次传输。成功返回结果字典；任何失败都抛 TransferError。"""
    directory = str(target_dir or DEFAULT_DIR).strip()
    limit = int(max_bytes if max_bytes is not None else DEFAULT_MAX_BYTES)
    if limit <= 0:
        raise TransferError("bad_config", "大小上限配置无效（必须为正数）")

    given = [x is not None for x in (source_path, content, content_base64)]
    if sum(given) != 1:
        raise TransferError("bad_input",
                            "source_path / content / content_base64 必须且只能给一个")

    # ① 来源解析：data 为内存内容，src 为待复制的本机文件
    data = None
    src = None
    if source_path is not None:
        src = os.path.abspath(str(source_path))
        if not os.path.exists(src):
            raise TransferError("not_found", f"源文件不存在：{src}")
        if os.path.isdir(src):
            raise TransferError("bad_input", f"源是一个目录，不是文件：{src}")
        size = os.path.getsize(src)
        if size > limit:
            raise TransferError("too_large",
                                f"文件 {_human(size)}，超过上限 {_human(limit)}")
        name = _safe_name(filename or os.path.basename(src))
    elif content is not None:
        data = str(content).encode("utf-8")
        if len(data) > limit:
            raise TransferError("too_large",
                                f"内容 {_human(len(data))}，超过上限 {_human(limit)}")
        if not filename:
            raise TransferError("bad_input", "用 content 时必须给 filename（决定落盘文件名）")
        name = _safe_name(filename)
    else:
        try:
            data = base64.b64decode(str(content_base64), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TransferError("bad_input", f"content_base64 解码失败：{exc}") from exc
        if len(data) > limit:
            raise TransferError("too_large",
                                f"内容 {_human(len(data))}，超过上限 {_human(limit)}")
        if not filename:
            raise TransferError("bad_input", "用 content_base64 时必须给 filename")
        name = _safe_name(filename)

    if not _allowed(name, allowed_ext):
        raise TransferError("type_not_allowed",
                            f"不允许的文件类型：{name}（允许：{', '.join(allowed_ext)}）")

    # ② 落盘
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        raise TransferError("permission", f"无法创建目标目录 {directory}：{exc}") from exc

    final, renamed = _free_path(directory, name)
    tmp = final + ".tmp"
    try:
        if data is not None:
            with open(tmp, "wb") as handle:
                handle.write(data)
        else:
            shutil.copyfile(src, tmp)
        os.replace(tmp, final)
    except OSError as exc:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise TransferError("write_failed", f"写入 {final} 失败：{exc}") from exc

    sha, size = _digest(final)
    return {
        "ok": True,
        "source": src or f"<memory:{len(data or b'')}B>",
        "target": final,
        "filename": os.path.basename(final),
        "renamed": renamed,
        "mode": "timestamp" if renamed else "new",
        "bytes": size,
        "sha256": sha,
        "target_dir": directory,
        "finished_at": _dt.datetime.now().isoformat(timespec="seconds"),
    }


def _append(record: dict) -> None:
    """追加一条流水。日志失败绝不能让传输失败——所以整段吞掉异常。"""
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def transfer(source_path: str | None = None, **kwargs) -> dict:
    """对外入口：跑一次传输，成功或失败都记流水，然后把结果/异常原样交回去。"""
    try:
        result = _transfer(source_path, **kwargs)
    except TransferError as exc:
        _append({"ts": _dt.datetime.now().isoformat(timespec="seconds"),
                 "ok": False, "code": exc.code, "message": exc.message,
                 "source": str(source_path or ""),
                 "filename": str(kwargs.get("filename") or "")})
        raise
    _append({"ts": result["finished_at"], **result})
    return result


def recent(limit: int = 20) -> list:
    """最近 limit 条传输记录，最新的在前。文件不存在就返回空列表。"""
    if not os.path.isfile(LOG_PATH):
        return []
    count = max(1, min(int(limit or 20), 500))
    try:
        with open(LOG_PATH, encoding="utf-8") as handle:
            lines = handle.readlines()[-count:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


if __name__ == "__main__":
    # 自检：成功、重名、超限、来源冲突四种
    import tempfile

    root = tempfile.mkdtemp()
    src = os.path.join(root, "note.txt")
    with open(src, "w", encoding="utf-8") as fh:
        fh.write("hello\n")

    first = transfer(src, target_dir=os.path.join(root, "out"))
    second = transfer(src, target_dir=os.path.join(root, "out"))
    assert first["mode"] == "new" and second["mode"] == "timestamp", (first, second)
    # Windows 文本模式会把 \n 写成 \r\n，所以别断言固定字节数，只校验与落盘文件一致
    assert first["bytes"] == os.path.getsize(first["target"]) > 0
    assert len(first["sha256"]) == 64

    for kwargs, code in (
        ({"source_path": os.path.join(root, "missing.txt")}, "not_found"),
        ({"content": "x"}, "bad_input"),                       # 缺 filename
        ({"source_path": src, "content": "x"}, "bad_input"),   # 两个都给了
        ({"content": "x" * 10, "filename": "a.txt"}, "too_large"),
    ):
        try:
            transfer(**kwargs, target_dir=os.path.join(root, "out"), max_bytes=4)
            raise SystemExit(f"应当报错：{kwargs}")
        except TransferError as exc:
            assert exc.code == code, (exc.code, code)

    logged = recent(20)
    assert logged, "流水为空"
    # 自检最后一步是失败的 too_large，所以最新一条应当是失败记录
    assert logged[0]["ok"] is False and logged[0]["code"] == "too_large", logged[0]
    assert any(item.get("ok") is True for item in logged), "没有成功记录"
    print("transfer ok（流水 %d 条，最新：%s [%s]）"
          % (len(logged), logged[0].get("filename") or "-", logged[0].get("code") or "ok"))
