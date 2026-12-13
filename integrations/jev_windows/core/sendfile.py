# -*- coding: utf-8 -*-
r"""通过微信把文件发给当前会话对象。

和 core/transfer.py 的分工：
- transfer 只负责「把文件落到本机目录」（暂存/归档），不发送；
- 本模块负责「发送」：模拟人工点「文件」图标 → 在「选择文件」对话框里粘贴路径 →
  确认 → 回车发送。

为什么不用拖拽或剪贴板 CF_HDROP：对话框方案能明确看到每一步的窗口状态，
失败点可定位；拖拽则完全黑盒，出错只能说"没成功"。

**坐标是窗口相对的**（默认 415 / 底边往上 54 像素），微信换版本或改缩放时需要调，
放在 config.json 的 wechat_file_button_x / wechat_file_button_y_offset。

dry_run=True 时只走到"文件已选中、还没按发送"，用于在不打扰对方的前提下验证链路。
"""
from __future__ import annotations

import ctypes
import io
import json
import os
import re
import sys
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# 64 位下这些 API 返回/接收的是指针，不声明 argtypes/restype 会被按 int 截断，
# 表现为「access violation writing 0x0」。
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
user32.OpenClipboard.restype = wintypes.BOOL
user32.OpenClipboard.argtypes = [ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
user32.EmptyClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
VK_RETURN = 0x0D
VK_CONTROL = 0x11
VK_V = 0x56
VK_ESCAPE = 0x1B
KEYEVENTF_KEYUP = 0x0002

BTN_X = 415          # 「文件」图标相对窗口左边的 x
BTN_Y_OFFSET = 54    # 距离窗口底边的像素
DIALOG_CLASS = "#32770"
DIALOG_TITLES = ("选择文件", "打开")


SEND_LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'send.log.jsonl')


def _log_send(record: dict) -> None:
    """追加一条发送记录。日志失败不影响发送——整段吞异常。"""
    try:
        with io.open(SEND_LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
    except Exception:
        pass


class SendFileError(Exception):
    """带机器可读 code 的发送错误。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ----------------------------------------------------------------- 窗口工具
def _windows():
    out = []

    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            length = user32.GetWindowTextLengthW(hwnd)
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            out.append((hwnd, cls.value, title.value,
                        (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    user32.EnumWindows(
        ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(callback), 0)
    return out


def find_wechat() -> int:
    """找微信主窗口句柄。找不到抛错。"""
    for hwnd, cls, title, _rect in _windows():
        if "微信" in title and "Qt" in cls:
            return hwnd
    raise SendFileError("no_window", "没找到微信主窗口，先打开微信")


def _find_dialog(timeout: float) -> int:
    """等「选择文件」对话框出现。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for hwnd, cls, title, _rect in _windows():
            if cls == DIALOG_CLASS and any(word in title for word in DIALOG_TITLES):
                return hwnd
        time.sleep(0.2)
    return 0


# ----------------------------------------------------------------- 输入工具
def _click(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.15)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.05)
    user32.mouse_event(0x0004, 0, 0, 0, 0)


def _key(vk: int) -> None:
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def _set_clipboard(text: str) -> None:
    """把文本放进剪贴板（Unicode）。"""
    if not user32.OpenClipboard(None):
        raise SendFileError("clipboard_failed", "打不开剪贴板（被别的程序占用？）")
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise SendFileError("clipboard_failed", "分配剪贴板内存失败")
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        user32.SetClipboardData(CF_UNICODETEXT, handle)
    finally:
        user32.CloseClipboard()


def _rect(hwnd: int) -> tuple:
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def _force_foreground(hwnd: int) -> bool:
    """把窗口强制提到前台。

    普通 SetForegroundWindow 会被 Windows 的「前台锁」拒绝（后台进程不能抢前台），
    结果点击落在上层窗口上（实测：微信被 Codex 盖住，点「文件」点进了 Codex）。
    这里用 AttachThreadInput 把当前线程挂到前台线程上绕过限制，再顶到最上层恢复。
    """
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    SWP_NOMOVE, SWP_NOSIZE = 0x0002, 0x0001
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.4)
        fg = user32.GetForegroundWindow()
        if fg == hwnd:
            return True
        tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        if fg_tid and fg_tid != tid:
            attached = bool(user32.AttachThreadInput(tid, fg_tid, True))
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
        try:
            user32.SetActiveWindow(hwnd)
        except Exception:
            pass
        if attached:
            user32.AttachThreadInput(tid, fg_tid, False)
        time.sleep(0.4)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False


def _is_minimized(hwnd: int) -> bool:
    return bool(user32.IsIconic(hwnd))


def _dpi_scale(hwnd: int) -> float:
    """窗口所在显示器的缩放比例（96 DPI = 1.0）。

    BTN_X / BTN_Y_OFFSET 是按 96 DPI 标的；窗口跑到 125%/150% 的屏上时，
    按钮的实际像素位置会等比放大，不换算就点不中（表现为 dialog_timeout）。
    """
    try:
        getter = getattr(user32, "GetDpiForWindow", None)
        if getter:
            getter.restype = ctypes.c_uint
            getter.argtypes = [wintypes.HWND]
            dpi = getter(wintypes.HWND(hwnd))
            if dpi:
                return dpi / 96.0
    except Exception:
        pass
    return 1.0


# ----------------------------------------------------------------- 收件人校验
def _norm_name(name: str) -> str:
    """会话名归一化：去掉群人数后缀与所有空白，便于比对。"""
    text = str(name or "").strip()
    text = re.sub(r"[（(]\d+[)）]\s*$", "", text)
    return re.sub(r"\s+", "", text)


def current_chat_title(hwnd: int | None = None, timeout: float = 6.0) -> str:
    """OCR 读「当前打开的会话」标题；读不到返回 ""（不抛错，由调用方决定怎么办）。

    复用 app.capture 的窗口采集 + app.ocr 的标题识别——和主程序采消息用的是同一套，
    所以微信换版本时只会在一个地方需要调。
    """
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        from app import capture, ocr, profiles
    except Exception:
        return ""
    target = hwnd or find_wechat()
    try:
        cap = capture.Capture(target)
    except Exception:
        return ""
    frame = None
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            got = cap.settled()
            if got is not None:
                frame = got
                break
            time.sleep(0.1)
    finally:
        try:
            cap.ctl.stop()
            cap.ctl.wait()
        except Exception:
            pass
    if frame is None:
        return ""
    area = capture.chat_area(frame, "wechat")
    if area is None:
        return ""
    return ocr.read_chat_title(frame, area, profiles.WECHAT)


# ------------------------------------------------- 文件按钮坐标（运行时自校准）
CAL_KEY = 'wechat_file_button'
# 96 DPI 基准起点；真正生效的是 config.json 里按当前窗口尺寸/DPI 存下的标定
BTN_CANDIDATES = [(405, 54), (415, 54), (370, 54), (450, 54), (405, 60), (405, 48), (324, 43)]


def _calibration_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config.json')


def _load_calibration() -> dict:
    try:
        with io.open(_calibration_path(), encoding='utf-8') as f:
            return (json.load(f) or {}).get(CAL_KEY) or {}
    except Exception:
        return {}


def _save_calibration(data: dict) -> None:
    path = _calibration_path()
    try:
        with io.open(path, encoding='utf-8') as f:
            cfg = json.load(f) or {}
    except Exception:
        cfg = {}
    cfg[CAL_KEY] = data
    try:
        with io.open(path, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _open_file_dialog(hwnd: int, timeout: float = 8.0) -> int:
    """点开微信的「发送文件」对话框，返回对话框 hwnd（0 = 失败）。

    坐标不写死：config.json 存过标定且窗口尺寸/DPI 一致就直接用；不一致就用
    「对话框有没有弹出来」当信号重测一遍，量的结果写回 config，下次直接复用。
    微信的「文件」图标横坐标随会话列表宽度变化、纵坐标随 DPI 缩放变化，写死必然漂。
    """
    left, top, right, bottom = _rect(hwnd)
    dpi = int(round(_dpi_scale(hwnd) * 96))
    width, height = right - left, bottom - top
    cal = _load_calibration()
    if cal.get('dpi') == dpi and cal.get('w') == width and cal.get('h') == height:
        _force_foreground(hwnd)
        time.sleep(0.3)
        _click(left + int(cal['x']), bottom - int(cal['y_from_bottom']))
        found = _find_dialog(timeout)
        if found:
            return found

    for x, y_from_bottom in BTN_CANDIDATES:
        _force_foreground(hwnd)
        time.sleep(0.3)
        _click(left + x, bottom - y_from_bottom)
        dlg = _find_dialog(3.0)
        if dlg:
            user32.SetForegroundWindow(dlg)
            time.sleep(0.3)
            _key(VK_ESCAPE)
            time.sleep(0.6)
            _save_calibration({'dpi': dpi, 'w': width, 'h': height, 'x': x,
                               'y_from_bottom': y_from_bottom,
                               'calibrated_at': time.strftime('%Y-%m-%d %H:%M:%S')})
            _force_foreground(hwnd)
            time.sleep(0.3)
            _click(left + x, bottom - y_from_bottom)
            return _find_dialog(timeout)
        _key(VK_ESCAPE)   # 误点了别的图标就把面板收掉
        time.sleep(0.4)
    return 0


# ----------------------------------------------------------------- 主流程
def _send_file_impl(path: str, *, hwnd: int | None = None, dry_run: bool = False,
              button_x: int = BTN_X, button_y_offset: int = BTN_Y_OFFSET,
              dialog_timeout: float = 8.0, settle: float = 1.2,
              max_bytes: int | None = None,
              contact: str | None = None, verify_title: bool = True) -> dict:
    """把 path 发到微信当前会话。给了 contact 就先校验会话标题，不一致直接拒绝。

    失败抛 SendFileError（code: not_found / too_large / dialog_timeout /
    title_mismatch / title_unreadable）。
    """
    source = os.path.abspath(str(path or "").strip())
    if not source or not os.path.isfile(source):
        raise SendFileError("not_found", f"文件不存在：{source}")
    size = os.path.getsize(source)
    if max_bytes and size > max_bytes:
        raise SendFileError("too_large", f"文件 {size} 字节，超过上限 {max_bytes} 字节")

    target = hwnd or find_wechat()
    if not _force_foreground(target):
        raise SendFileError('no_foreground',
                            '微信窗口提不到前台（被其他窗口挡住或前台锁拒绝），已中止发送')

    # 收件人校验：先把微信切到前台再读标题，避免读到被遮挡时的旧帧
    chat_title = ""
    if verify_title:
        chat_title = current_chat_title(target)
        if contact:
            if not chat_title:
                raise SendFileError(
                    "title_unreadable",
                    f"读不到当前会话标题，无法确认收件人是不是「{contact}」；已中止发送")
            if _norm_name(chat_title) != _norm_name(contact):
                raise SendFileError(
                    "title_mismatch",
                    f"当前会话是「{chat_title}」，不是「{contact}」；已中止发送")

    dialog = _open_file_dialog(target, dialog_timeout)
    if not dialog:
        raise SendFileError("dialog_timeout",
                            f"点了「文件」图标后 {dialog_timeout:.0f} 秒内没出现"
                            "「选择文件」对话框（微信版本或坐标可能变了）")

    try:
        _set_clipboard(source)
        user32.SetForegroundWindow(dialog)
        time.sleep(0.4)
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        _key(VK_V)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.6)

        if dry_run:
            return {"ok": True, "dry_run": True, "sent": False,
                    "path": source, "bytes": size, "chat": chat_title,
                    "note": "已选中文件，未按发送"}

        _key(VK_RETURN)          # 确认「打开」
        # 附件挂到输入框需要时间：0.18MB 的图 1.2s 够；27MB 视频实测 1.2s 时第二次 Enter 会丢，
        # 文件卡留在输入框里没发出去，调用方却拿到 sent=true（2026-12-03 尾盘片踩过）。
        # 按体积给 settle 兜底，最多再加 5s。
        settle = max(settle, 1.2 + min(5.0, size / (8 * 1024 * 1024)))
        time.sleep(settle)       # 等附件上传/渲染
        _key(VK_RETURN)          # 发送
        time.sleep(0.8)
        if size > 8 * 1024 * 1024:
            # 大文件兜底：Enter 偶尔被「选择文件」关窗时的焦点切换吃掉 → 再点一次「发送」。
            # 已发出时输入框是空的，这一下点不到东西，不会重复发送。
            left2, top2, right2, bottom2 = _rect(target)
            _click(right2 - 67, bottom2 - 53)
            time.sleep(0.6)
    finally:
        # 万一对话框还开着，别把微信卡在模态里
        if _find_dialog(0.5):
            user32.SetForegroundWindow(dialog)
            _key(VK_ESCAPE)

    return {"ok": True, "sent": True, "dry_run": False,
            "path": source, "bytes": size, "chat": chat_title, "dpi_scale": round(_dpi_scale(target), 2), "sha_note": "见 transfer 流水"}


def send_file(path: str, **kwargs) -> dict:
    """对外入口：发送并把结果（含失败原因）写进 send.log.jsonl。

    以前失败没有任何磁盘痕迹，排查只能猜是坐标、前台还是会话校验的问题。
    """
    started = time.strftime('%Y-%m-%d %H:%M:%S')
    t0 = time.time()
    try:
        result = _send_file_impl(path, **kwargs)
    except SendFileError as exc:
        _log_send({'ts': started, 'ok': False, 'code': exc.code, 'message': exc.message,
                   'path': str(path), 'dry_run': bool(kwargs.get('dry_run')),
                   'contact': kwargs.get('contact'), 'seconds': round(time.time() - t0, 1)})
        raise
    except Exception as exc:  # noqa: BLE001
        _log_send({'ts': started, 'ok': False, 'code': 'internal',
                   'message': f'{type(exc).__name__}: {exc}', 'path': str(path),
                   'dry_run': bool(kwargs.get('dry_run')),
                   'contact': kwargs.get('contact'), 'seconds': round(time.time() - t0, 1)})
        raise
    _log_send({'ts': started, 'ok': True,
               'code': 'dry_run' if result.get('dry_run') else 'sent',
               'path': str(path), 'bytes': result.get('bytes'), 'chat': result.get('chat'),
               'dry_run': bool(result.get('dry_run')), 'contact': kwargs.get('contact'),
               'seconds': round(time.time() - t0, 1)})
    return result


def verify_no_dialog(timeout: float = 1.0) -> bool:
    """确认没有残留的「选择文件」对话框。"""
    return _find_dialog(timeout) == 0


if __name__ == "__main__":
    # 只做窗口探测，不发任何东西
    hwnd = find_wechat()
    print("微信句柄:", hwnd, " 窗口:", _rect(hwnd), " 最小化:", _is_minimized(hwnd))
    print("无残留对话框:", verify_no_dialog(0.1))
    print("sendfile ok")





