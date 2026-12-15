"""Unknown users get the least access."""
from deep.core.access import AccessManager
from deep.core.repository import DEEP_DIR


def test_auth_default_is_viewer(tmp_path):
    dg_dir = tmp_path / DEEP_DIR
    dg_dir.mkdir(parents=True)
    assert AccessManager(dg_dir).get_role("unknown_user") == "viewer"
