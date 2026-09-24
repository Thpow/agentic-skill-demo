import unittest

from demo import skills


class TestProfiles(unittest.TestCase):
    def test_always_on_first_everywhere(self):
        for mode in ("brownfield", "greenfield"):
            for profile in ("lean", "full"):
                entries = skills._profile_entries(mode, profile)
                self.assertEqual(entries[:2], skills.ALWAYS_ON,
                                 f"{mode}/{profile}")
                self.assertEqual(len(entries), len(set(entries)),
                                 f"{mode}/{profile} has duplicates")

    def test_lean_contents(self):
        self.assertEqual(
            skills._profile_entries("brownfield", "lean"),
            ["caveman/caveman", "ponytail/ponytail",
             "karpathy/karpathy-guidelines",
             "superpowers/verification-before-completion",
             "addyosmani/code-simplification",
             "addyosmani/test-driven-development"])
        self.assertEqual(
            skills._profile_entries("greenfield", "lean"),
            ["caveman/caveman", "ponytail/ponytail",
             "karpathy/karpathy-guidelines",
             "anthropic/frontend-design", "anthropic/algorithmic-art"])

    def test_priming_prompts_defined(self):
        self.assertEqual(skills.SKILLED_PRIMING_PROMPTS,
                         ["/caveman", "/ponytail"])
        self.assertEqual(len(skills.BASELINE_PRIMING_PROMPTS),
                         len(skills.SKILLED_PRIMING_PROMPTS))


if __name__ == "__main__":
    unittest.main()
