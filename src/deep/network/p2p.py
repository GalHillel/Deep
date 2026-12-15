"""
deep.network.p2p
~~~~~~~~~~~~~~~~

Finding other Deep repositories on the local network (experimental).

Every node announces its branches with a small signed UDP multicast packet, a
"beacon". A node only believes beacons signed with a key from its own keyring,
so peers have to share a key first. Objects are then fetched from the peer's
``deep daemon`` like from any other remote.
"""

from __future__ import annotations

import json
import socket
import struct
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

from deep.core.refs import get_branch, list_branches
from deep.utils.logger import get_logger

logger = get_logger("deep.network.p2p")

MULTICAST_GROUP = "239.255.255.250"
MULTICAST_PORT = 5007
BEACON_INTERVAL = 5.0  # seconds
PEER_TIMEOUT = 30.0
MAX_BEACON_AGE = 60.0  # older packets are replays or come from a wrong clock
MAX_BEACON_SIZE = 8192
MAX_PACKETS_PER_SECOND = 10


@dataclass
class PeerNode:
    """Another repository, as described by its last beacon."""
    node_id: str
    host: str
    port: int
    last_seen: float
    branches: Dict[str, str]  # name -> commit
    presence: Dict[str, dict] = field(default_factory=dict)
    repo_name: str = ""


def _signed_part(message: dict) -> bytes:
    return json.dumps({k: v for k, v in message.items() if k not in ("signature", "key_id")},
                      sort_keys=True).encode("utf-8")


class P2PEngine:
    """Sends and receives beacons in two background threads."""

    def __init__(self, dg_dir: Path, listen_port: int = 0):
        self.dg_dir = dg_dir
        self.node_id = f"{socket.gethostname()}_{uuid.uuid4().hex[:8]}"
        self.repo_name = dg_dir.parent.name
        self.listen_port = listen_port
        self.peers: Dict[str, PeerNode] = {}
        self.local_presence: dict = {"user": socket.gethostname(), "file": "", "line": 0}
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self._packets: Dict[str, List[float]] = {}

        self.beacon_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.beacon_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)  # this network only
        self.recv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.recv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if sys.platform == "darwin":  # there it takes both to share a port
            self.recv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self.recv_sock.settimeout(1.0)
        try:
            self.recv_sock.bind(("", MULTICAST_PORT))
            self.recv_sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                      struct.pack("4s4s", socket.inet_aton(MULTICAST_GROUP), b"\0\0\0\0"))
        except OSError as exc:
            logger.warning("Deep: no multicast on this network, peers will not be found: %s", exc)

    def start(self) -> None:
        self._stopped.clear()
        for loop in (self._beacon_loop, self._listen_loop):
            threading.Thread(target=loop, daemon=True).start()

    def stop(self) -> None:
        self._stopped.set()

    def _get_local_state(self) -> Dict[str, str]:
        return {name: str(get_branch(self.dg_dir, name)) for name in list_branches(self.dg_dir)}

    # ── Beacons ──────────────────────────────────────────────────────

    def _beacon_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                self.beacon_sock.sendto(self._make_beacon(), (MULTICAST_GROUP, MULTICAST_PORT))
            except Exception as exc:
                logger.debug("beacon not sent: %s", exc)
            self._stopped.wait(BEACON_INTERVAL)

    def _make_beacon(self) -> bytes:
        from deep.core.security import CommitSigner, KeyManager
        with self._lock:
            presence = dict(self.local_presence)
        message = {"node_id": self.node_id, "repo_name": self.repo_name, "port": self.listen_port,
                   "branches": self._get_local_state(), "presence": presence, "timestamp": time.time()}
        keys = KeyManager(self.dg_dir)
        if keys.get_active_key():
            message["signature"], message["key_id"] = CommitSigner(keys).sign(_signed_part(message))
        return json.dumps(message).encode("utf-8")

    def _verify_beacon(self, data: bytes) -> bool:
        """Whether a packet is well-formed, recent and signed with a known key."""
        from deep.core.security import CommitSigner, KeyManager
        try:
            message = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return False
        if not isinstance(message, dict) or not isinstance(message.get("node_id"), str) \
                or not isinstance(message.get("port"), int) or not isinstance(message.get("branches"), dict):
            return False
        sent = message.get("timestamp")
        if not isinstance(sent, (int, float)) or abs(time.time() - sent) > MAX_BEACON_AGE:
            return False
        signature, key_id = message.get("signature"), message.get("key_id")
        if not signature or not key_id:
            return False
        return CommitSigner(KeyManager(self.dg_dir)).verify(_signed_part(message), signature, key_id)

    def _listen_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                data, (host, _) = self.recv_sock.recvfrom(MAX_BEACON_SIZE)
            except socket.timeout:
                continue
            except OSError:
                self._stopped.wait(1.0)
                continue
            now = time.time()
            recent = [t for t in self._packets.get(host, []) if now - t < 1.0]
            self._packets[host] = recent
            if len(recent) >= MAX_PACKETS_PER_SECOND:
                continue
            recent.append(now)
            try:
                if self._verify_beacon(data):
                    self._remember(json.loads(data.decode("utf-8")), host, now)
            except Exception as exc:
                logger.debug("beacon from %s ignored: %s", host, exc)

    def _remember(self, message: dict, host: str, now: float) -> None:
        node_id = message["node_id"]
        if node_id == self.node_id:
            return
        presence = message.get("presence")
        with self._lock:
            self.peers[node_id] = PeerNode(
                node_id=node_id, host=host, port=message["port"], last_seen=now, branches=message["branches"],
                presence={node_id: presence} if isinstance(presence, dict) else {},
                repo_name=str(message.get("repo_name", "")))

    # ── Peers ────────────────────────────────────────────────────────

    def get_peers(self) -> List[PeerNode]:
        """Peers heard from in the last 30 seconds."""
        now = time.time()
        with self._lock:
            self.peers = {nid: p for nid, p in self.peers.items() if now - p.last_seen < PEER_TIMEOUT}
            return list(self.peers.values())

    def discover_conflicts(self) -> List[Dict]:
        """Branches of peers that differ from ours."""
        local = self._get_local_state()
        return [{"branch": branch, "local_sha": local.get(branch), "remote_sha": sha, "peer": peer.node_id,
                 "peer_host": f"{peer.host}:{peer.port}"}
                for peer in self.get_peers() for branch, sha in peer.branches.items() if local.get(branch) != sha]

    def update_presence(self, file_path: str, line: int) -> None:
        """Set what the next beacons say about the file being edited."""
        with self._lock:
            self.local_presence.update(file=file_path, line=line, ts=time.time())
