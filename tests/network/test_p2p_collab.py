"""
tests.test_p2p_collab
~~~~~~~~~~~~~~~~~~~~~
Peers find each other and verify signed presence messages.
"""

import socket
import struct
import time

import pytest
from deep.core.repository import init_repo
from deep.network.p2p import P2PEngine


@pytest.fixture
def p2p_repos(tmp_path):
    repo1 = tmp_path / "repo1"
    repo2 = tmp_path / "repo2"
    repo1.mkdir(); repo2.mkdir()
    init_repo(repo1); init_repo(repo2)
    return repo1, repo2


def multicast_works():
    """Some build machines and firewalls do not deliver multicast."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        receiver.settimeout(2)
        try:
            receiver.bind(("", 0))
            receiver.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                struct.pack("4s4s", socket.inet_aton("239.255.255.250"), b"\0\0\0\0"))
            sender.sendto(b"probe", ("239.255.255.250", receiver.getsockname()[1]))
            return receiver.recv(16) == b"probe"
        except OSError:
            return False


def test_p2p_presence_propagation(p2p_repos):
    if not multicast_works():
        pytest.skip("no multicast on this network")
    r1, r2 = p2p_repos
    e1 = P2PEngine(r1 / ".deep")
    e2 = P2PEngine(r2 / ".deep")
    
    # Needs keys to sign and verify beacons
    from deep.core.user import UserManager
    from deep.core.security import KeyManager
    um1 = UserManager(r1 / ".deep")
    um1.add_user("user1", "key1", "user1@deep.local")
    km1 = KeyManager(r1 / ".deep")
    km1.generate_key()
    
    # Copy keyring to r2 so it can verify r1's signatures
    import shutil
    (r2 / ".deep" / "keys").mkdir(parents=True, exist_ok=True)
    shutil.copy2(r1 / ".deep" / "keys" / "keyring.json", r2 / ".deep" / "keys" / "keyring.json")
    
    um2 = UserManager(r2 / ".deep")
    um2.add_user("user2", "key2", "user2@deep.local")
    km2 = KeyManager(r2 / ".deep")
    
    e1.start()
    e2.start()
    
    try:
        # Update presence on e1
        e1.update_presence("main.py", 42)
        
        # Wait for discovery (beaconing)
        timeout = 10
        found = False
        start = time.time()
        while time.time() - start < timeout:
            peers = e2.get_peers()
            for p in peers:
                if p.node_id == e1.node_id:
                    if e1.node_id in p.presence:
                        pres = p.presence[e1.node_id]
                        if isinstance(pres, dict) and pres.get("file") == "main.py":
                            found = True
                            break
            if found: break
            time.sleep(0.5)
            
        assert found, f"Presence from {e1.node_id} not found in {e2.node_id} peers"
    finally:
        e1.stop()
        e2.stop()
