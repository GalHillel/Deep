"""Partial clones fetch the objects they left out when they are needed."""

import pytest

from deep.core.config import Config
from deep.core.repository import init_repo
from deep.storage import odb
from deep.storage.objects import Blob, read_object


@pytest.fixture
def repos(tmp_path):
    full, partial = init_repo(tmp_path / "full"), init_repo(tmp_path / "partial")
    config = Config(tmp_path / "partial")
    config.set_local("remote.origin.url", str(tmp_path / "full"))
    config.set_local("remote.origin.promisor", "true")
    return full / "objects", partial / "objects"


def test_missing_object_is_fetched(repos):
    full, partial = repos
    sha = Blob(data=b"lazy").write(full)
    assert not odb.has_object(partial, sha)
    assert read_object(partial, sha).data == b"lazy"
    assert odb.has_object(partial, sha)


def test_object_that_exists_nowhere(repos):
    with pytest.raises(FileNotFoundError):
        read_object(repos[1], "f" * 40)
