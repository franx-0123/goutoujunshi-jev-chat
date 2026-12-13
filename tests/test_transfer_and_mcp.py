# -*- coding: utf-8 -*-
"""传文件与 MCP 工具的离线测试：不联网、不依赖 GUI。"""
import base64
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

# 测试不要污染真实流水：在导入前把日志指到临时目录
os.environ.setdefault("GOUTOU_TRANSFER_LOG",
                      os.path.join(tempfile.gettempdir(), "goutou-test-transfer.jsonl"))

from integrations.jev_windows.core.transfer import TransferError, recent, transfer  # noqa: E402

ROOT = Path(__file__).resolve().parents[1] / "integrations/jev_windows"


def load_mcp():
    spec = importlib.util.spec_from_file_location("_mcp_under_test", ROOT / "mcp_server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.out = os.path.join(self.root, "out")
        self.src = os.path.join(self.root, "note.txt")
        with open(self.src, "w", encoding="utf-8") as handle:
            handle.write("hello")

    def tearDown(self):
        self.tmp.cleanup()

    def test_copies_and_reports_digest(self):
        got = transfer(self.src, target_dir=self.out)
        self.assertTrue(got["ok"])
        self.assertTrue(os.path.isfile(got["target"]))
        self.assertEqual(got["bytes"], os.path.getsize(got["target"]))
        self.assertEqual(len(got["sha256"]), 64)
        self.assertEqual(got["mode"], "new")

    def test_same_name_gets_timestamp_not_overwrite(self):
        first = transfer(self.src, target_dir=self.out)
        second = transfer(self.src, target_dir=self.out)
        self.assertNotEqual(first["target"], second["target"])
        self.assertEqual(second["mode"], "timestamp")
        self.assertTrue(os.path.isfile(first["target"]))
        self.assertIn("-", os.path.basename(second["target"]))

    def test_missing_source(self):
        with self.assertRaises(TransferError) as ctx:
            transfer(os.path.join(self.root, "nope.txt"), target_dir=self.out)
        self.assertEqual(ctx.exception.code, "not_found")

    def test_directory_source_rejected(self):
        with self.assertRaises(TransferError) as ctx:
            transfer(self.root, target_dir=self.out)
        self.assertEqual(ctx.exception.code, "bad_input")

    def test_two_sources_rejected(self):
        with self.assertRaises(TransferError) as ctx:
            transfer(self.src, content="x", target_dir=self.out)
        self.assertEqual(ctx.exception.code, "bad_input")

    def test_too_large(self):
        with self.assertRaises(TransferError) as ctx:
            transfer(self.src, target_dir=self.out, max_bytes=2)
        self.assertEqual(ctx.exception.code, "too_large")
        self.assertIn("超过上限", ctx.exception.message)

    def test_type_not_allowed(self):
        with self.assertRaises(TransferError) as ctx:
            transfer(self.src, target_dir=self.out, allowed_ext=[".md"])
        self.assertEqual(ctx.exception.code, "type_not_allowed")

    def test_content_requires_filename(self):
        with self.assertRaises(TransferError) as ctx:
            transfer(content="abc", target_dir=self.out)
        self.assertEqual(ctx.exception.code, "bad_input")

    def test_content_writes_bytes(self):
        got = transfer(content="你好", filename="a.txt", target_dir=self.out)
        with open(got["target"], "rb") as handle:
            self.assertEqual(handle.read().decode("utf-8"), "你好")

    def test_base64_roundtrip(self):
        payload = base64.b64encode(b"\x00\x01binary").decode()
        got = transfer(content_base64=payload, filename="b.bin", target_dir=self.out)
        with open(got["target"], "rb") as handle:
            self.assertEqual(handle.read(), b"\x00\x01binary")

    def test_failure_is_logged(self):
        with self.assertRaises(TransferError):
            transfer(os.path.join(self.root, "nope.txt"), target_dir=self.out)
        latest = recent(1)[0]
        self.assertFalse(latest["ok"])
        self.assertEqual(latest["code"], "not_found")

    def test_bad_base64(self):
        with self.assertRaises(TransferError) as ctx:
            transfer(content_base64="!!!not-base64!!!", filename="b.bin", target_dir=self.out)
        self.assertEqual(ctx.exception.code, "bad_input")


class McpProtocolTests(unittest.TestCase):
    def setUp(self):
        self.mcp = load_mcp()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.out = os.path.join(self.root, "out")
        self.src = os.path.join(self.root, "note.txt")
        with open(self.src, "w", encoding="utf-8") as handle:
            handle.write("hello")
        self.mcp._config = lambda: {"enabled": True, "dir": self.out,
                                    "max_bytes": 1024 * 1024, "allowed_ext": []}

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, message):
        buf = io.StringIO()
        old = sys.stdout
        sys.stdout = buf
        try:
            self.mcp.handle(message)
        finally:
            sys.stdout = old
        text = buf.getvalue().strip()
        return json.loads(text) if text else None

    def test_initialize(self):
        got = self.call({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"protocolVersion": "2024-11-05"}})
        self.assertEqual(got["result"]["protocolVersion"], "2024-11-05")
        self.assertIn("tools", got["result"]["capabilities"])

    def test_notification_gets_no_reply(self):
        self.assertIsNone(self.call({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_tools_list(self):
        got = self.call({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [tool["name"] for tool in got["result"]["tools"]]
        self.assertEqual(names, ["transfer_file", "send_file", "list_transfers"])
        schema = got["result"]["tools"][0]["inputSchema"]
        self.assertIn("source_path", schema["properties"])
        self.assertTrue(schema["anyOf"])

    def test_call_success(self):
        got = self.call({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                         "params": {"name": "transfer_file",
                                    "arguments": {"source_path": self.src}}})
        self.assertFalse(got["result"]["isError"])
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertTrue(os.path.isfile(payload["target"]))

    def test_call_missing_file_is_error(self):
        got = self.call({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                         "params": {"name": "transfer_file",
                                    "arguments": {"source_path": os.path.join(self.root, "x.txt")}}})
        self.assertTrue(got["result"]["isError"])
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertEqual(payload["code"], "not_found")

    def test_call_unknown_tool(self):
        got = self.call({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                         "params": {"name": "nope", "arguments": {}}})
        self.assertTrue(got["result"]["isError"])

    def test_disabled_refuses(self):
        self.mcp._config = lambda: {"enabled": False, "dir": self.out,
                                    "max_bytes": 1024, "allowed_ext": []}
        got = self.call({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                         "params": {"name": "transfer_file",
                                    "arguments": {"source_path": self.src}}})
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertEqual(payload["code"], "disabled")

    def test_list_transfers_after_upload(self):
        self.call({"jsonrpc": "2.0", "id": 20, "method": "tools/call",
                   "params": {"name": "transfer_file",
                              "arguments": {"source_path": self.src}}})
        got = self.call({"jsonrpc": "2.0", "id": 21, "method": "tools/call",
                         "params": {"name": "list_transfers", "arguments": {"limit": 5}}})
        self.assertFalse(got["result"]["isError"])
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(payload["count"], 1)
        self.assertTrue(payload["items"][0]["target"].endswith(".txt"))
        self.assertTrue(payload["items"][0]["ok"])

    def test_list_transfers_rejects_bad_limit(self):
        got = self.call({"jsonrpc": "2.0", "id": 22, "method": "tools/call",
                         "params": {"name": "list_transfers", "arguments": {"limit": 9999}}})
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertEqual(payload["code"], "bad_input")

    def test_send_file_disabled_by_default(self):
        self.mcp._config = lambda: {"enabled": True, "wechat": False, "dir": self.out,
                                    "max_bytes": 1024 * 1024, "allowed_ext": []}
        got = self.call({"jsonrpc": "2.0", "id": 30, "method": "tools/call",
                         "params": {"name": "send_file",
                                    "arguments": {"source_path": self.src}}})
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertEqual(payload["code"], "disabled")

    def test_send_file_archives_and_calls_sender(self):
        self.mcp._config = lambda: {"enabled": True, "wechat": True, "dir": self.out,
                                    "max_bytes": 1024 * 1024, "allowed_ext": []}
        fake = Mock(return_value={"ok": True, "sent": True, "dry_run": False,
                                  "path": "x", "bytes": 1})
        self.mcp._send_mod = Mock(send_file=fake)
        got = self.call({"jsonrpc": "2.0", "id": 31, "method": "tools/call",
                         "params": {"name": "send_file",
                                    "arguments": {"source_path": self.src}}})
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertTrue(payload["sent"])
        self.assertTrue(os.path.isfile(payload["archived"]))
        fake.assert_called_once()

    def test_send_file_missing_source(self):
        self.mcp._config = lambda: {"enabled": True, "wechat": True, "dir": self.out,
                                    "max_bytes": 1024 * 1024, "allowed_ext": []}
        got = self.call({"jsonrpc": "2.0", "id": 32, "method": "tools/call",
                         "params": {"name": "send_file",
                                    "arguments": {"source_path": os.path.join(self.root, "no.txt")}}})
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertEqual(payload["code"], "not_found")

    def test_unknown_method(self):
        got = self.call({"jsonrpc": "2.0", "id": 7, "method": "no/such"})
        self.assertEqual(got["error"]["code"], -32601)

    def test_ping(self):
        got = self.call({"jsonrpc": "2.0", "id": 8, "method": "ping"})
        self.assertEqual(got["result"], {})


if __name__ == "__main__":
    unittest.main()
