import unittest

from demo.difftool import parse_patch

PATCH = """\
diff --git a/src/a.py b/src/a.py
index 1111111..2222222 100644
--- a/src/a.py
+++ b/src/a.py
@@ -1,3 +1,4 @@
 x = 1
-y = 2
+y = 22
+z = 3
 w = 4
diff --git a/new.py b/new.py
new file mode 100644
index 0000000..3333333
--- /dev/null
+++ b/new.py
@@ -0,0 +1,2 @@
+n = 9
+n2 = 10
diff --git a/old.py b/old.py
deleted file mode 100644
index 4444444..0000000
--- a/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-o = 1
-o2 = 2
diff --git a/before.py b/after.py
similarity index 90%
rename from before.py
rename to after.py
index 5555555..6666666 100644
--- a/before.py
+++ b/after.py
@@ -1 +1 @@
-r = 1
+r = 2
"""


class TestParsePatch(unittest.TestCase):
    def setUp(self):
        self.files = {f["path"]: f for f in parse_patch(PATCH)}

    def test_file_list(self):
        self.assertEqual(set(self.files),
                         {"src/a.py", "new.py", "old.py", "after.py"})

    def test_modified(self):
        f = self.files["src/a.py"]
        self.assertEqual(f["status"], "modified")
        h = f["hunks"][0]
        types = [l["type"] for l in h["lines"]]
        self.assertEqual(types, [" ", "-", "+", "+", " "])
        self.assertEqual(h["lines"][1]["old_no"], 2)
        self.assertEqual(h["lines"][2]["new_no"], 2)
        self.assertEqual(h["lines"][3]["new_no"], 3)

    def test_added(self):
        f = self.files["new.py"]
        self.assertEqual(f["status"], "added")
        self.assertEqual([l["type"] for l in f["hunks"][0]["lines"]],
                         ["+", "+"])
        self.assertIsNone(f["hunks"][0]["lines"][0]["old_no"])

    def test_deleted(self):
        f = self.files["old.py"]
        self.assertEqual(f["status"], "deleted")
        self.assertEqual([l["type"] for l in f["hunks"][0]["lines"]],
                         ["-", "-"])

    def test_rename(self):
        f = self.files["after.py"]
        self.assertEqual(f["status"], "renamed")
        self.assertEqual(f["old_path"], "before.py")


if __name__ == "__main__":
    unittest.main()
