#!/usr/bin/env python3
"""Tests for the manifest selectors: @<hunk-id>, #k line splits, and their failures.

Run: python3 tools/test_selectors.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import series  # noqa: E402


MAKEFILE_DIFF = """\
@@ -9,3 +9,5 @@ dtb-$(CONFIG_ARCH_SUNXI) += sun20i-d1-lichee-rv-dock.dtb
 dtb-$(CONFIG_ARCH_SUNXI) += sun20i-d1-mangopi-mq-pro.dtb
 dtb-$(CONFIG_ARCH_SUNXI) += sun20i-d1-lichee-rv.dtb
 dtb-$(CONFIG_ARCH_SUNXI) += sun20i-d1-nezha.dtb
+dtb-$(CONFIG_ARCH_SUNXI) += sun20i-d1-clockworkpi-uconsole.dtb
+dtb-$(CONFIG_ARCH_SUNXI) += sun20i-d1-clockworkpi-uconsole-bt.dtb
"""


def makefile_hunks():
    return series.split_hunks(MAKEFILE_DIFF.splitlines(True))


class LineSplitTest(unittest.TestCase):
    def test_hunk_id_is_stable_and_sensitive(self):
        (header, body), = makefile_hunks()
        first = series.hunk_id(header, body)
        self.assertEqual(first, series.hunk_id(header, list(body)))
        edited = list(body)
        edited[-1] = edited[-1].replace("uconsole-bt", "uconsole-BT")
        self.assertNotEqual(first, series.hunk_id(header, edited))

    def test_two_line_split_reproduces_the_hunk(self):
        """Patch a takes #1, patch b takes #2: 'a' then 'b' is the whole hunk."""
        (header, body), = makefile_hunks()
        base = [l[1:] for l in body if l.startswith(" ")]
        a_header, a_body = series.sub_hunk(header, body, 1, "Makefile", "0018")
        b_header, b_body = series.sub_hunk(header, body, 2, "Makefile", "0019")
        self.assertEqual(a_header, "@@ -9,3 +9,4 @@ dtb-$(CONFIG_ARCH_SUNXI) += "
                         "sun20i-d1-lichee-rv-dock.dtb")
        self.assertEqual(b_header, "@@ -9,4 +9,5 @@ dtb-$(CONFIG_ARCH_SUNXI) += "
                         "sun20i-d1-lichee-rv-dock.dtb")
        after_a = series.apply_hunks(base, [(a_header, a_body)], "Makefile")
        after_ab = series.apply_hunks(after_a, [(b_header, b_body)], "Makefile")
        self.assertEqual(after_ab, base + series.added_lines(body))
        # b alone on the pristine file must not apply: it needs a's line first.
        with self.assertRaises(series.Fatal):
            series.apply_hunks(base, [(b_header, b_body)], "Makefile")

    def test_index_past_the_last_added_line_fails(self):
        (header, body), = makefile_hunks()
        with self.assertRaises(series.Fatal) as caught:
            series.sub_hunk(header, body, 3, "Makefile", "0018")
        self.assertIn("adds only 2 line(s)", str(caught.exception))

    def test_split_of_a_hunk_that_deletes_lines_fails(self):
        diff = ("@@ -1,2 +1,2 @@\n a\n-b\n+c\n")
        (header, body), = series.split_hunks(diff.splitlines(True))
        with self.assertRaises(series.Fatal) as caught:
            series.sub_hunk(header, body, 1, "x.c", "0002")
        self.assertIn("only defined for pure additions", str(caught.exception))


class ClaimTest(unittest.TestCase):
    def rows(self, *selectors):
        return [{"n": f"{i + 1:04d}", "subject": "s", "paths": [("Makefile", s)]}
                for i, s in enumerate(selectors)]

    def inv(self):
        (header, body), = makefile_hunks()
        return {"Makefile": {"hunks": [(header, body)]}}

    def test_selected_lines_must_reproduce_the_hunk(self):
        """Both patches picking #1 leaves #2 unclaimed: the union is not the hunk."""
        hid = series.hunk_id(*makefile_hunks()[0])
        with self.assertRaises(series.Fatal) as caught:
            series.validate_claims(self.rows([(hid, 1)], [(hid, 1)]), self.inv())
        self.assertIn("must reproduce the hunk exactly", str(caught.exception))

    def test_ordered_split_is_accepted(self):
        hid = series.hunk_id(*makefile_hunks()[0])
        series.validate_claims(self.rows([(hid, 1)], [(hid, 2)]), self.inv())

    def test_unknown_hunk_id_fails(self):
        with self.assertRaises(series.Fatal) as caught:
            series.validate_claims(self.rows([("deadbeef", None)]), self.inv())
        self.assertIn("matches no hunk", str(caught.exception))

    def test_whole_path_beats_no_one_and_two_owners_are_rejected(self):
        with self.assertRaises(series.Fatal) as caught:
            series.validate_claims(self.rows(None, None), self.inv())
        self.assertIn("not every row carries", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
