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

    def test_b_wins_repairs_lost_exec_bit_on_a(self):
        """A 上脚本早就丢成了 600/700，b-wins 时应以 B 的权限为准修好，而不是原样写回。"""
        before_a = {"a.sh": "600", "b.sh": "700", "same.txt": "644"}
        before_b = {"a.sh": "764", "b.sh": "775", "same.txt": "644", "only_b.sh": "755"}
        restore_a, restore_b = sync_core.plan_bisync_mode_restore(
            before_a, before_b, prefer="b"
        )
        self.assertEqual(restore_a["a.sh"], "764")
        self.assertEqual(restore_a["b.sh"], "775")
        self.assertEqual(restore_b["a.sh"], "764")
        self.assertEqual(restore_a["only_b.sh"], "755")

    def test_a_wins_uses_a_mode(self):
        restore_a, restore_b = sync_core.plan_bisync_mode_restore(
            {"x.sh": "755"}, {"x.sh": "644"}, prefer="a"
        )
        self.assertEqual((restore_a["x.sh"], restore_b["x.sh"]), ("755", "755"))

    def test_no_prefer_never_loses_exec_bit(self):
        """newer / keep-both：一边有 x、另一边没有，取有 x 的，避免丢可执行位。"""
        restore_a, restore_b = sync_core.plan_bisync_mode_restore(
            {"x.sh": "600", "y.sh": "644"}, {"x.sh": "755", "y.sh": "600"}
        )
        self.assertEqual((restore_a["x.sh"], restore_b["x.sh"]), ("755", "755"))
        self.assertEqual((restore_a["y.sh"], restore_b["y.sh"]), ("644", "600"))


if __name__ == "__main__":
    unittest.main()
