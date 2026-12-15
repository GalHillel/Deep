"""Large files that early versions stored in chunks can still be read."""
from deep.storage.objects import Blob, Chunk, ChunkedBlob, read_object


def test_chunked_blob_reads_as_one_blob(tmp_path):
    data = bytes(range(256)) * 1000
    parts = [data[:70000], data[70000:200000], data[200000:]]
    sha = ChunkedBlob(chunk_shas=[Chunk(data=part).write(tmp_path) for part in parts]).write(tmp_path)
    blob = read_object(tmp_path, sha)
    assert isinstance(blob, Blob)
    assert blob.serialize_content() == data
