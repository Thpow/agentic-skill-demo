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
                         ["local/token-thrifty"])
        self.assertEqual(skills.SKILLED_PRIMING_PROMPTS,
                         {"lean": ["/ponytail"], "full": [], "thrifty": []})


if __name__ == "__main__":
    unittest.main()
