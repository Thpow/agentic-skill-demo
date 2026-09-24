import unittest

from demo import runner, skills


class TestProfiles(unittest.TestCase):
    def test_profile_isolation(self):
        self.assertEqual(list(runner.ARMS), ["baseline", "lean", "full", "thrifty"])
        self.assertIsNone(runner.ARMS["baseline"])
        self.assertEqual(skills.BASELINE_PRIMING_PROMPTS, [])
        for mode in ("brownfield", "greenfield"):
            for profile in ("lean", "full", "thrifty"):
                entries = skills._profile_entries(mode, profile)
                self.assertEqual(len(entries), len(set(entries)))
                self.assertTrue(all((skills.SKILLS_DIR / entry / "SKILL.md").is_file()
                                    for entry in entries))
        self.assertEqual(skills._profile_entries("brownfield", "thrifty"),
                         ["caveman/caveman", "local/token-thrifty"])
        self.assertIn("caveman/caveman",
                      skills._profile_entries("brownfield", "lean"))
        self.assertEqual(skills.SKILLED_PRIMING_PROMPTS,
                         {"lean": ["/caveman lite", "/ponytail"],
                          "full": [],
                          "thrifty": ["/caveman wenyan-ultra"]})
        self.assertTrue(runner._TESTS_FORBIDDEN.search("Do not run python"))
        self.assertTrue(runner._TESTS_FORBIDDEN.search("Don't run pytest"))
        self.assertFalse(runner._TESTS_FORBIDDEN.search("Do not write tests"))


if __name__ == "__main__":
    unittest.main()
