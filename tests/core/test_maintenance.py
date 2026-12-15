import unittest
import shutil
import tempfile
import time
from pathlib import Path
from deep.core.repository import init_repo
from deep.storage.objects import Blob, write_object
from deep.core.maintenance import run_maintenance, count_loose_objects, MAINTENANCE_LOG
from deep.storage.commit_graph import HISTORY_GRAPH_FILE

class TestMaintenance(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp())
        self.repo_path = self.test_dir / "repo"
        self.dg_dir = init_repo(self.repo_path)
        self.objects_dir = self.dg_dir / "objects"

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_auto_repack_and_indexing(self):
        # 1. Create a commit (needed for commit-graph/bitmaps)
        sha1 = write_object(self.objects_dir, Blob(data=b"base"))
        
        from deep.storage.objects import Tree, TreeEntry, Commit
        tree = Tree(entries=[TreeEntry(mode="100644", name="a.txt", sha=sha1)])
        tree_sha = write_object(self.objects_dir, tree)
        
        commit = Commit(tree_sha=tree_sha, parent_shas=[], author="Test", timestamp=int(time.time()), message="Init")
        commit_sha = write_object(self.objects_dir, commit)
        
        # Update HEAD so maintenance finds it
        (self.dg_dir / "refs" / "heads" / "main").write_text(commit_sha)
        (self.dg_dir / "HEAD").write_text("ref: refs/heads/main\n")
        
        # 2. Add many loose blobs
        for i in range(110):
            write_object(self.objects_dir, Blob(data=f"blob {i}".encode()))
        
        initial_count = count_loose_objects(self.dg_dir)
        self.assertGreaterEqual(initial_count, 110)
        
        # 3. Run maintenance
        run_maintenance(self.repo_path, force=True)
        
        # 4. Reachable objects are in a pack; the unreachable blobs are young, so they stay
        self.assertEqual(len(list((self.objects_dir / "pack").glob("*.pack"))), 1)
        self.assertEqual(count_loose_objects(self.dg_dir), 110)
        self.assertTrue((self.dg_dir / HISTORY_GRAPH_FILE).exists())
        self.assertTrue((self.dg_dir / MAINTENANCE_LOG).exists())


if __name__ == "__main__":
    unittest.main()
