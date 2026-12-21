import unittest

from sevenreview.ui.shortcuts import KEYS, caption, key_of, vk


class ShortcutTests(unittest.TestCase):
    def test_upgrade(self):
        self.assertEqual(key_of({}), "R")
        self.assertEqual(key_of({"toggle_key": "?"}), "R")
        self.assertEqual(caption("R"), "Ctrl + Shift + R")

    def test_letters_numbers_legacy(self):
        for key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
            self.assertIn(key, KEYS)
            self.assertEqual(vk(key), ord(key))
        self.assertEqual(vk("F9"), 0x78)

    def test_buttons_only(self):
        self.assertEqual(key_of({"toggle_key": ""}), "")
        self.assertIsNone(vk(""))
        self.assertEqual(caption(""), "ボタンのみ")
