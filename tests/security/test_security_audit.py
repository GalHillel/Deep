"""
tests.test_security_audit
~~~~~~~~~~~~~~~~~~~~~~~~~

Security-focused tests for P2P signing, daemon safety, and encryption.
"""

import json
import time
from pathlib import Path
import pytest

from deep.network.p2p import P2PEngine
from deep.core.security import CommitSigner, KeyManager, KeyringError
from deep.core.repository import init_repo

def test_p2p_signature_verification(tmp_path: Path):
    """Verify that P2PEngine rejects beacons with invalid or missing signatures."""
    dg = init_repo(tmp_path)
    km = KeyManager(dg)
    km.generate_key()
    
    engine = P2PEngine(dg)
    
    # Create a dummy beacon
    beacon_data = {
        "peer_id": "test_peer",
        "node_id": "test_node", # Required by _verify_beacon
        "port": 9090,
        "branches": {}, # Required by _verify_beacon
        "repo_id": "test_repo",
        "timestamp": time.time(),
    }
    
    # 1. Test missing signature
    payload = json.dumps(beacon_data).encode("utf-8")
    assert engine._verify_beacon(payload) is False
    
    # 2. Test invalid signature
    beacon_data["signature"] = "invalid"
    beacon_data["key_id"] = "invalid"
    payload_invalid = json.dumps(beacon_data).encode("utf-8")
    assert engine._verify_beacon(payload_invalid) is False
    
    # 3. Test correct signature
    signer = CommitSigner(km)
    # Filter out sig/key_id just like _verify_beacon does
    plain_payload = json.dumps({k: v for k, v in beacon_data.items() if k not in ("signature", "key_id")}, sort_keys=True).encode("utf-8")
    sig_hex, key_id = signer.sign(plain_payload)
    beacon_data["signature"] = sig_hex
    beacon_data["key_id"] = key_id
    valid_payload = json.dumps(beacon_data).encode("utf-8")
    assert engine._verify_beacon(valid_payload) is True

def test_keyring_encryption_integrity(tmp_path: Path, monkeypatch):
    """The keyring opens with its passphrase only, and a wrong one does not harm it."""
    dg = init_repo(tmp_path)
    monkeypatch.setenv("DEEP_KEYRING_PASSPHRASE", "test-secret")
    km = KeyManager(dg)
    km.generate_key()
    key_id = km.get_active_key().key_id
    assert KeyManager(dg).get_active_key().key_id == key_id
    monkeypatch.setenv("DEEP_KEYRING_PASSPHRASE", "wrong-password")
    with pytest.raises(KeyringError):
        KeyManager(dg).get_active_key()
    monkeypatch.setenv("DEEP_KEYRING_PASSPHRASE", "test-secret")
    assert KeyManager(dg).get_active_key().key_id == key_id
