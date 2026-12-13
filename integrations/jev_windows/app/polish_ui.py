# -*- coding: utf-8 -*-
"""润色：只管把用户自己写的一句话修对（错别字、漏字、病句、标点），不改口吻也不加内容。

跟「更像我一点」的区别：那个只改写模型生成的候选；这个处理的是用户亲手打的话，
常见场景是「想这么说但怕打错了」。网络调用丢后台线程，界面用队列 + QTimer 收结果。
"""
from __future__ import annotations

import queue
import threading
import traceback

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QVBoxLayout

from qfluentwidgets import BodyLabel, PlainTextEdit, PrimaryPushButton, PushButton


class PolishDialog(QDialog):
    """run(text) -> 润色后的文本（阻塞，会在后台线程里跑）。"""

    def __init__(self, parent, run, on_fill=None):
        super().__init__(parent)
        self._run = run
        self._on_fill = on_fill
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._result = ""

        self.setWindowTitle("润色我写的")
        self.resize(520, 470)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        layout.addWidget(BodyLabel("我打算这么说（可以直接粘贴）"))
        self.editor = PlainTextEdit()
        self.editor.setPlaceholderText("例：他说周末有空吗 我回 有吧 你想干嘛")
        self.editor.setFixedHeight(110)
        layout.addWidget(self.editor)

        row = QHBoxLayout()
        self.polishButton = PrimaryPushButton("润色")
        self.polishButton.clicked.connect(self._start)
        row.addWidget(self.polishButton)
        self.status = BodyLabel("")
        row.addWidget(self.status, 1)
        layout.addLayout(row)

        layout.addWidget(BodyLabel("润色结果"))
        self.output = PlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("点「润色」后结果显示在这里")
        self.output.setFixedHeight(110)
        layout.addWidget(self.output)

        buttons = QHBoxLayout()
        self.copyButton = PushButton("复制")
        self.copyButton.clicked.connect(self._copy)
        buttons.addWidget(self.copyButton)
        self.fillButton = PushButton("填入微信")
        self.fillButton.setEnabled(False)
        self.fillButton.clicked.connect(self._fill)
        buttons.addWidget(self.fillButton)
        buttons.addStretch(1)
        close = PushButton("关闭")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    # ---- 后台调用 ----
    def _start(self):
        text = self.editor.toPlainText().strip()
        if not text:
            self.status.setText("先写点内容")
            return
        if self._busy:
            return
        self._busy = True
        self.polishButton.setEnabled(False)
        self.status.setText("润色中…")
        threading.Thread(target=self._work, args=(text,), daemon=True).start()

    def _work(self, text):
        try:
            self._queue.put(("ok", self._run(text)))
        except Exception as exc:  # 线程里漏异常会静默吞掉，按钮就永远停在禁用态
            self._queue.put(("err", " ".join(traceback.format_exc().split())[-200:] or
                             f"{type(exc).__name__}: {exc}"))

    def _poll(self):
        try:
            kind, payload = self._queue.get_nowait()
        except queue.Empty:
            return
        self._busy = False
        self.polishButton.setEnabled(True)
        if kind == "ok":
            self._result = payload or ""
            self.output.setPlainText(self._result)
            self.status.setText("完成" if self._result else "模型返回为空，再试一次")
            self.fillButton.setEnabled(bool(self._result) and self._on_fill is not None)
        else:
            self.status.setText("润色失败")
            self.output.setPlainText(payload)

    # ---- 结果处理 ----
    def _copy(self):
        if not self._result:
            self.status.setText("还没有结果")
            return
        QApplication.clipboard().setText(self._result)
        self.status.setText("已复制")

    def _fill(self):
        if not self._result or self._on_fill is None:
            return
        try:
            self._on_fill(self._result)
        except Exception as exc:
            self.status.setText(f"填入失败：{exc}")
            return
        self.status.setText("已填入，确认后自己发送")

class PersonaDialog(QDialog):
    """把口语化的自我描述，生成能直接用的「人格设定」和「说话风格」。

    run(text) -> {"persona": ..., "style": ...}，阻塞调用，跑在后台线程。
    on_apply(persona, style) 由调用方负责写回设置页的输入框。
    """

    def __init__(self, parent, run, on_apply=None, initial=""):
        super().__init__(parent)
        self._run = run
        self._on_apply = on_apply
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._persona = ""
        self._style = ""
        self._samples = ""

        self.setWindowTitle("帮我写设定")
        self.resize(560, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(8)

        layout.addWidget(BodyLabel("用大白话描述你平时的样子，越具体越好"))
        self.editor = PlainTextEdit()
        self.editor.setPlaceholderText(
            "例：我平时话不多，脑子里想得多但说不出来；她生气我就慌，"
            "容易一直解释；其实很在意她，但不太会说软话，也不爱发消息")
        self.editor.setFixedHeight(120)
        self.editor.setPlainText(initial or "")
        layout.addWidget(self.editor)

        row = QHBoxLayout()
        self.runButton = PrimaryPushButton("帮我写")
        self.runButton.clicked.connect(self._start)
        row.addWidget(self.runButton)
        self.status = BodyLabel("")
        row.addWidget(self.status, 1)
        layout.addLayout(row)

        layout.addWidget(BodyLabel("人格设定（会写进系统提示词）"))
        self.personaOut = PlainTextEdit()
        self.personaOut.setReadOnly(True)
        self.personaOut.setFixedHeight(130)
        layout.addWidget(self.personaOut)

        layout.addWidget(BodyLabel("说话风格（口吻细节）"))
        self.styleOut = PlainTextEdit()
        self.styleOut.setReadOnly(True)
        self.styleOut.setFixedHeight(80)
        layout.addWidget(self.styleOut)

        layout.addWidget(BodyLabel("示例原话（模型照着这些句子学语气）"))
        self.samplesOut = PlainTextEdit()
        self.samplesOut.setReadOnly(True)
        self.samplesOut.setFixedHeight(100)
        layout.addWidget(self.samplesOut)

        buttons = QHBoxLayout()
        self.applyButton = PushButton("应用到设置")
        self.applyButton.setEnabled(False)
        self.applyButton.clicked.connect(self._apply)
        buttons.addWidget(self.applyButton)
        buttons.addStretch(1)
        close = PushButton("关闭")
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def _start(self):
        text = self.editor.toPlainText().strip()
        if not text:
            self.status.setText("先写几句")
            return
        if self._busy:
            return
        self._busy = True
        self.runButton.setEnabled(False)
        self.status.setText("生成中…")
        threading.Thread(target=self._work, args=(text,), daemon=True).start()

    def _work(self, text):
        try:
            self._queue.put(("ok", self._run(text)))
        except Exception as exc:
            self._queue.put(("err", " ".join(traceback.format_exc().split())[-200:] or
                             f"{type(exc).__name__}: {exc}"))

    def _poll(self):
        try:
            kind, payload = self._queue.get_nowait()
        except queue.Empty:
            return
        self._busy = False
        self.runButton.setEnabled(True)
        if kind == "ok":
            self._persona = payload.get("persona", "")
            self._style = payload.get("style", "")
            self.personaOut.setPlainText(self._persona)
            self.styleOut.setPlainText(self._style)
            self.status.setText("生成完成，可以改完再应用")
            self.applyButton.setEnabled(self._on_apply is not None)
        else:
            self.status.setText("生成失败")
            self.personaOut.setPlainText(payload)

    def _apply(self):
        if self._on_apply is None:
            return
        self._on_apply(self.personaOut.toPlainText().strip(),
                        self.styleOut.toPlainText().strip(),
                        self.samplesOut.toPlainText().strip())
        self.accept()
