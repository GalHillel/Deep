from deep.core.gc import collect_garbage
from deep.core.repository import DEEP_DIR
from deep.storage.objects import Blob, read_object, write_object


def test_packfile_compaction(tmp_path):
    dg_dir = tmp_path / DEEP_DIR
    dg_dir.mkdir()
    objects_dir = dg_dir / "objects"
    objects_dir.mkdir()
    (dg_dir / "refs" / "heads").mkdir(parents=True)
    (dg_dir / "refs" / "tags").mkdir(parents=True)
    
    # 1. Create some loose objects
    blob_content = b"Object 1 content"
    sha1 = write_object(objects_dir, Blob(blob_content))
    
    # 2. Make it "reachable" by creating a branch head
    head_path = dg_dir / "refs" / "heads" / "main"
    head_path.write_text(sha1)
    (dg_dir / "HEAD").write_text("ref: refs/heads/main")
    
    # Verify it is loose
    from deep.storage.objects import _object_path
    loose_path = _object_path(objects_dir, sha1)
    assert loose_path.exists()
    
    # 3. Run GC logic directly
    unreachable, total = collect_garbage(tmp_path, dry_run=False, verbose=True)
    
    # 4. Verify loose are gone and pack exists
    assert not loose_path.exists()
    pack_dir = objects_dir / "pack"
    assert pack_dir.exists()
    packs = list(pack_dir.glob("*.pack"))
    assert len(packs) > 0
    
    # 5. Verify we can still read them (this tests PackReader integration in objects.py)
    data1 = read_object(objects_dir, sha1).serialize_content()
    assert data1 == blob_content
    
