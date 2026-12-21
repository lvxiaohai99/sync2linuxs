#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文件权限快照解析的单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import sync as sync_core  # noqa: E402


class ParseModeRecordTest(unittest.TestCase):
    def test_accepts_normal_mode(self):
        self.assertEqual(
            sync_core.parse_mode_record("scripts/install_linux.sh\t755"),
            ("scripts/install_linux.sh", "755"),
        )

    def test_accepts_four_digit_mode(self):
        self.assertEqual(
            sync_core.parse_mode_record("bin/tool\t2755"),
            ("bin/tool", "2755"),
        )

    def test_rejects_bad_mode_and_path(self):
        self.assertIsNone(sync_core.parse_mode_record("scripts/a.sh\trwx"))
        self.assertIsNone(sync_core.parse_mode_record("/abs/path\t755"))
        self.assertIsNone(sync_core.parse_mode_record("../escape\t644"))
        self.assertIsNone(sync_core.parse_mode_record("no-tab"))


class BisyncModeRestoreTest(unittest.TestCase):
    def test_keeps_own_mode_and_fills_new_files_from_other_side(self):
        restore_a, restore_b = sync_core.plan_bisync_mode_restore(
            {"keep.sh": "755", "only_a.txt": "644"},
            {"keep.sh": "775", "only_b.txt": "600"},
        )
        self.assertEqual(restore_a["keep.sh"], "755")
        self.assertEqual(restore_a["only_a.txt"], "644")
        self.assertEqual(restore_a["only_b.txt"], "600")
        self.assertEqual(restore_b["keep.sh"], "775")
        self.assertEqual(restore_b["only_b.txt"], "600")
        self.assertEqual(restore_b["only_a.txt"], "644")


if __name__ == "__main__":
    unittest.main()
