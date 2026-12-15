import unittest
from pathlib import Path
from deep.storage.objects import Tree, TreeEntry, read_object

class TestObjectStorage(unittest.TestCase):
    def test_read_object_validation(self):
        # Test that read_object raises ValueError for invalid SHAs
        with self.assertRaises(ValueError):
            read_object(Path("."), "")
        with self.assertRaises(ValueError):
            read_object(Path("."), None)
        with self.assertRaises(ValueError):
            read_object(Path("."), "short")
        with self.assertRaises(ValueError):
            read_object(Path("."), "a" * 39)
        with self.assertRaises(ValueError):
            read_object(Path("."), "a" * 41)

class TestTreeSerialization(unittest.TestCase):
    def test_binary_format(self):
        # Create a tree with one entry
        sha = "a" * 40
        tree = Tree(entries=[TreeEntry(mode="100644", name="README.md", sha=sha)])
        raw = tree.serialize_content()
        
        # Expected: b"100644 README.md\x00" + b"\xaa\xaa..."
        expected_prefix = b"100644 README.md\x00"
        self.assertTrue(raw.startswith(expected_prefix))
        self.assertEqual(len(raw), len(expected_prefix) + 20)
        self.assertEqual(raw[len(expected_prefix):], bytes.fromhex(sha))

    def test_unsafe_names_are_refused(self):
        for name in ("", ".", "..", "a/b", "nul\0"):
            with self.assertRaises(ValueError):
                Tree(entries=[TreeEntry(mode="100644", name=name, sha="a" * 40)]).serialize_content()


if __name__ == "__main__":
    unittest.main()
