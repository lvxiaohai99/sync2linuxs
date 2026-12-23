#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连接报错翻译成中文原因的单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import sync as sync_core  # noqa: E402


class ExplainConnectErrorTest(unittest.TestCase):
    def test_wrong_password(self):
        raw = (
            "Failed to create file system: NewFs: couldn't connect SSH: ssh: handshake failed: "
            "ssh: unable to authenticate, attempted methods [none password], no supported methods remain"
        )
        self.assertIn("用户名、密码或私钥不对", sync_core.explain_connect_error(raw))

    def test_timeout(self):
        raw = "dial tcp 10.255.10.38:22: i/o timeout"
        self.assertIn("连接超时", sync_core.explain_connect_error(raw))

    def test_refused(self):
        raw = "dial tcp 10.0.0.1:22: connectex: No connection could be made... connection refused"
        self.assertIn("拒绝连接", sync_core.explain_connect_error(raw))

    def test_missing_sync_dir(self):
        raw = "ERROR : : error listing: directory not found"
        self.assertIn("没有同步目录", sync_core.explain_connect_error(raw))

    def test_unknown_returns_empty(self):
        self.assertEqual(sync_core.explain_connect_error("something odd"), "")


if __name__ == "__main__":
    unittest.main()
