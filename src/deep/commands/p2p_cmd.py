"""
deep.commands.p2p_cmd
~~~~~~~~~~~~~~~~~~~~~
``deep p2p`` command implementation (experimental).
"""

from __future__ import annotations

import asyncio
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import get_branch
from deep.core.repository import find_repo
from deep.network.client import get_remote_client
from deep.network.daemon import DeepDaemon
from deep.network.local import receive_ref
from deep.network.p2p import P2PEngine
from deep.network.remote import fetch_remote
from deep.storage import odb
from deep.utils.ux import Color

DEFAULT_PORT = 9001


def run(args) -> None:
    """Execute the ``p2p`` command."""
    print(f"{Color.wrap(Color.YELLOW, '[EXPERIMENTAL]')} P2P networking may change or fail.")
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    {"start": _start, "list": _list, "discover": _list, "status": _status, "sync": _sync}[args.p2p_command](
        repo_root, args)


def _start(repo_root: Path, args) -> None:
    """Announce and serve the repository until Ctrl+C."""
    port = args.port or DEFAULT_PORT
    daemon = DeepDaemon(repo_root, host="0.0.0.0", port=port)
    threading.Thread(target=lambda: asyncio.run(daemon.start()), daemon=True).start()
    engine = P2PEngine(repo_root / DEEP_DIR, listen_port=port)
    engine.start()
    print(f"P2P node '{engine.node_id}' listens on port {port}. Press Ctrl+C to stop.")
    try:
        while True:
            print(f"\rPeers: {len(engine.get_peers())}", end="", flush=True)
            time.sleep(2)
    except KeyboardInterrupt:
        engine.stop()
        print("\nP2P node stopped.")


def _list(repo_root: Path, args) -> None:
    print(f"{'Discovering' if args.p2p_command == 'discover' else 'Listing'} peers (5s)...")
    engine = P2PEngine(repo_root / DEEP_DIR)
    engine.start()
    time.sleep(5)
    peers = engine.get_peers()
    engine.stop()
    if not peers:
        print("No peers found.")
        return
    print(f"{'Node ID':<30} {'Address':<22} Last seen")
    for peer in peers:
        print(f"{peer.node_id:<30} {f'{peer.host}:{peer.port}':<22} {int(time.time() - peer.last_seen)}s ago")
        for branch, sha in peer.branches.items():
            print(f"  - {branch}: {sha[:7]}")


def _status(repo_root: Path, args) -> None:
    port = args.port or DEFAULT_PORT
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        active = sock.connect_ex(("127.0.0.1", port)) == 0
    print("P2P Node Status")
    print(f"  - Repository: {repo_root}")
    print(f"  - Listener: {'Active' if active else 'Inactive'} (port {port})")


def _discover(dg_dir: Path) -> List[Dict]:
    """Branches of peers on the network that differ from ours."""
    engine = P2PEngine(dg_dir)
    engine.start()
    time.sleep(6)  # a little more than one beacon interval
    found = engine.discover_conflicts()
    engine.stop()
    return found


def _ask_peer(dg_dir: Path, address: str) -> List[Dict]:
    """The same for one known address."""
    if ":" not in address:
        address = f"{address}:{DEFAULT_PORT}"
    client = get_remote_client(address)
    try:
        refs = client.ls_remote()
    except (DeepError, OSError, ValueError) as exc:
        print(f"Deep: error: cannot reach peer {address}: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    finally:
        client.disconnect()
    branches = {ref[len("refs/heads/"):]: sha for ref, sha in refs.items() if ref.startswith("refs/heads/")}
    return [{"branch": name, "local_sha": get_branch(dg_dir, name), "remote_sha": sha, "peer": address,
             "peer_host": address} for name, sha in branches.items() if get_branch(dg_dir, name) != sha]


def _sync(repo_root: Path, args) -> None:
    """Fast-forward our branches to those of peers."""
    from deep.core.refs import is_ancestor
    dg_dir = repo_root / DEEP_DIR
    peer, target = getattr(args, "peer", None), getattr(args, "target", None)
    print("Discovering remote states...")
    found = _ask_peer(dg_dir, peer) if peer else _discover(dg_dir)
    if target:
        found = [c for c in found if c["peer"] == target]
    if not found:
        print(f"No divergent branches found for target peer '{target}'." if target
              else "All branches up to date with discovered peers.")
        return

    failed = False
    for item in found:
        branch, sha = item["branch"], item["remote_sha"]
        print(f"Branch '{branch}' from {item['peer']} ({item['peer_host']})...")
        client = get_remote_client(item["peer_host"])
        try:
            result = fetch_remote(dg_dir, client, branch=branch)
            print(f"  Fetched {result.objects} objects.")
            sha = result.refs[f"refs/heads/{branch}"]
            local = get_branch(dg_dir, branch)
            if local and is_ancestor(dg_dir / "objects", sha, local):
                print("  Ours is newer.")
            elif local and not is_ancestor(dg_dir / "objects", local, sha):
                print(f"  Diverged: run 'deep merge {sha[:10]}' on '{branch}'.")
            else:
                receive_ref(dg_dir, f"refs/heads/{branch}", local or odb.NULL_SHA, sha)
                print(f"  Fast-forwarded '{branch}' to {sha[:7]}.")
        except (DeepError, OSError, ValueError) as exc:
            print(f"Deep: error: sync of '{branch}' failed: {exc}", file=sys.stderr)
            failed = True
        finally:
            client.disconnect()
    if failed:
        raise DeepCLIException(1)
    print("Sync complete.")
