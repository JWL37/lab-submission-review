import unittest

from examples.lab2.template_demo import DATA, demonstrate


class TemplateDemoTests(unittest.TestCase):
    def test_change_only_config(self):
        runs = demonstrate((DATA / "extended.txt").read_text(encoding="utf-8"))
        for method in ("token", "ast"):
            before, after = runs["before"][method], runs["after"][method]
            self.assertEqual(before["report_version"], after["report_version"])
            self.assertNotEqual(before["config_hash"], after["config_hash"])
            self.assertEqual(before["score"], 1)
            self.assertIsNone(after["score"])
            for side in ("left", "right"):
                self.assertEqual(before[side]["submission_hash"], after[side]["submission_hash"])
                self.assertEqual(before[side]["template"], ((1, 1),))
                self.assertEqual(after[side]["template"], ((1, 4),))
                self.assertEqual(after[side]["size"], 0)
