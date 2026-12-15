"""Packs of versions before 0.9: a large file is listed under the ID of its chunk list."""
import hashlib
import struct
import zlib

import pytest

from deep.cli.main import main
from deep.storage import odb
from deep.storage.pack import PackWriter, build_index, get_pack_store


def test_large_file_under_its_old_id(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    objects = tmp_path / ".deep" / "objects"
    content = b"blob 12\0large file\r\n"
    old_id = hashlib.sha1(b"chunked_blob 41\0" + b"a" * 41).hexdigest()
    body = zlib.compress(content)
    pack = b"PACK" + struct.pack(">II", 1, 1) + struct.pack(">BQ", 1, len(body)) + body
    pack += hashlib.sha1(pack).digest()
    name = hashlib.sha1(pack).hexdigest()
    (objects / "pack").mkdir(exist_ok=True)
    (objects / "pack" / f"pack-{name}.pack").write_bytes(pack)
    (objects / "pack" / f"pack-{name}.idx").write_bytes(build_index({old_id: 12}))
    assert odb.read_raw(objects, old_id) == ("blob", b"large file\r\n")

    # It survives packing again, and damage is still noticed.
    PackWriter(tmp_path / ".deep").create_pack([old_id])
    assert odb.read_raw(objects, old_id) == ("blob", b"large file\r\n")
    for path in (objects / "pack").glob("*.pack"):
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.chmod(0o644)
        path.write_bytes(data)
    get_pack_store(objects)._intact.clear()
    with pytest.raises(ValueError):
        odb.read_serialized(objects, old_id)
