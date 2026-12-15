"""
deep.network.daemon
~~~~~~~~~~~~~~~~~~~~~~~
Deep Distributed Daemon using asyncio.

Handles push/fetch requests via PKT-LINE and packfiles.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

from deep.core.constants import DEEP_DIR
from deep.network.local import list_refs, receive_ref
from deep.network.negotiation import check_complete, objects_to_send
from deep.network.protocol import AsyncPktLineStream, AsyncSidebandStream
from deep.storage import odb
from deep.storage.objects import get_reachable_objects
from deep.storage.pack import create_pack, unpack


class DeepDaemon:
    """Async TCP server for Deep remote operations."""

    def __init__(self, repo_root: Path, host: str = "127.0.0.1", port: int = 8888):
        self.repo_root = repo_root
        self.dg_dir = repo_root / DEEP_DIR
        self.host = host
        self.port = port
        self.server: Optional[asyncio.AbstractServer] = None

    async def start(self):
        """Start the TCP server."""
        self.server = await asyncio.start_server(
            self.handle_client, self.host, self.port
        )
        addr = self.server.sockets[0].getsockname()
        print(f"Deep Daemon listening on {addr}", flush=True)
        try:
            async with self.server:
                await self.server.serve_forever()
        except (asyncio.CancelledError, KeyboardInterrupt):
            pass
        except Exception as e:
            # On Windows, shutdown can cause noisy AttributeError/RuntimeError in asyncio internals
            if "NoneType" not in str(e) and "stopped" not in str(e):
                raise

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """Handle an incoming client connection."""
        stream = AsyncPktLineStream(reader, writer)
        try:
            # 1. Handshake
            await stream.write(b"deep v1")
            await stream.write(b"capabilities: push fetch packfile-v1 auth select sideband-v2")
            await stream.flush()

            # 2. Auth & Protocol Stage
            current_user = "anonymous"
            dg_dir = self.dg_dir # Default
            
            from deep.core.user import UserManager
            from deep.core.access import AccessManager
            user_manager = UserManager(self.dg_dir) # Use root dg_dir for user storage
            
            # command_loop
            while True:
                line = await stream.read_pkt()
                if line is None: # Flush packet
                    continue
                if not line: # Empty packet or EOF (IncompleteReadError will be raised for real EOF)
                    continue
                
                parts = line.decode("utf-8").split()
                if not parts: continue
                cmd = parts[0]
                
                if cmd == "select":
                    repo_name = parts[1]
                    # platform support
                    repos_base = (self.repo_root / "repos").resolve()
                    platform_repo = (repos_base / repo_name / DEEP_DIR).resolve()
                    try:
                        platform_repo.relative_to(repos_base)
                    except ValueError:
                        await stream.write(f"error invalid repo path: {repo_name}".encode("utf-8"))
                        await stream.flush()
                        continue
                        
                    if platform_repo.exists():
                        dg_dir = platform_repo
                        await stream.write(f"ok selected: {repo_name}".encode("utf-8"))
                    else:
                        await stream.write(f"error repo not found: {repo_name}".encode("utf-8"))
                    await stream.flush()
                
                elif cmd == "auth":
                    token = parts[1]
                    user = user_manager.authenticate_token(token)
                    if user:
                        current_user = user.username
                        await stream.write(f"ok authenticated as: {current_user}".encode("utf-8"))
                    else:
                        await stream.write(b"error invalid token")
                    await stream.flush()
                
                elif cmd == "push":
                    # Check write permission
                    access = AccessManager(dg_dir)
                    if not access.has_permission(current_user, "write"):
                        await stream.write(f"error permission denied for {current_user}".encode("utf-8"))
                        await stream.flush()
                        await self._discard_rest(reader, writer)
                        break
                    await self.handle_push(stream, dg_dir, parts[1:])
                
                elif cmd == "fetch":
                    # Check read permission
                    access = AccessManager(dg_dir)
                    if not access.has_permission(current_user, "read"):
                        await stream.write(f"error permission denied for {current_user}".encode("utf-8"))
                        await stream.flush()
                        continue
                    await self.handle_fetch(stream, dg_dir, parts[1:])
                
                elif cmd == "ls-refs":
                    if not AccessManager(dg_dir).has_permission(current_user, "read"):
                        await stream.write(f"error permission denied for {current_user}".encode("utf-8"))
                        await stream.flush()
                        continue
                    await self.handle_ls_refs(stream, dg_dir, parts[1:])
                
                elif cmd == "quit":
                    break
                else:
                    await stream.write(f"error unknown command: {cmd}".encode("utf-8"))
                    await stream.flush()

        except (asyncio.IncompleteReadError, ConnectionResetError, ConnectionAbortedError, OSError, asyncio.TimeoutError) as e:
            # Handle common network errors gracefully, especially WinError 64 on Windows
            if isinstance(e, OSError) and getattr(e, "winerror", None) != 64:
                print(f"Daemon Network Error: {e}", file=sys.stderr)
            # Treat as clean disconnect
        except Exception as e:
            # Clean error response for client, full trace for server logs
            import traceback
            print(f"Daemon Error: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            try:
                if not writer.is_closing():
                    await stream.write("error internal server error".encode("utf-8"))
                    await stream.flush()
            except Exception:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except (ConnectionError, OSError, RuntimeError, asyncio.CancelledError):
                # Ignore errors during final closure, especially if event loop is already shut down
                pass

    @staticmethod
    async def _discard_rest(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Let a refused client finish sending, so that it reads why.

        Closing at once would reset the connection, and the client would see a
        broken pipe instead of the answer.
        """
        try:
            if writer.can_write_eof():
                writer.write_eof()
            for _ in range(4096):  # at most 256 MB, and not from a client that stalls
                if not await asyncio.wait_for(reader.read(65536), timeout=5):
                    break
        except (asyncio.TimeoutError, OSError):
            pass

    MAX_PACK_SIZE = 500 * 1024 * 1024 # 500MB Limit

    async def handle_push(self, stream: AsyncPktLineStream, dg_dir: Path, args: list[str]):
        """Handle ``push <ref> <old sha> <new sha>`` followed by a pack."""
        async def refuse(reason: str) -> None:
            await stream.write(f"error {reason}".encode("utf-8"))
            await stream.flush()

        if len(args) < 3:
            return await refuse("invalid push arguments: missing ref, old_sha, or new_sha")
        ref, old_sha, new_sha = args[:3]

        header = await stream.read_pkt()
        while header is None:  # some clients flush first
            header = await stream.read_pkt()
        if not header.startswith(b"packfile "):
            return await refuse("expected packfile header")
        try:
            pack_size = int(header[9:])
        except ValueError:
            return await refuse("malformed packfile header")
        if pack_size > self.MAX_PACK_SIZE:
            return await refuse("packfile too large (max 500MB)")

        with tempfile.TemporaryFile() as pack:
            left = pack_size
            while left > 0:
                chunk = await asyncio.wait_for(stream.reader.read(min(left, 65536)), timeout=30.0)
                if not chunk:
                    raise asyncio.IncompleteReadError(b"", left)
                pack.write(chunk)
                left -= len(chunk)
            pack.seek(0)
            try:
                count = await asyncio.to_thread(self._store_push, dg_dir, pack, ref, old_sha, new_sha)
            except Exception as exc:
                print(f"Deep Daemon: push refused: {exc}", file=sys.stderr)
                return await refuse(f"push failed: {exc}")
        await stream.write(f"ok push successful: {count} objects received.{self._start_pipeline(dg_dir, new_sha)}"
                           .encode("utf-8"))
        await stream.flush()

    @staticmethod
    def _store_push(dg_dir: Path, pack, ref: str, old_sha: str, new_sha: str) -> int:
        """Store the objects, check that nothing is missing, move the reference."""
        objects_dir = dg_dir / "objects"
        known = list(list_refs(dg_dir).values())
        count = unpack(pack, objects_dir)
        if new_sha != odb.NULL_SHA:
            check_complete(objects_dir, [new_sha], known)
        receive_ref(dg_dir, ref, old_sha, new_sha)
        return count

    @staticmethod
    def _start_pipeline(dg_dir: Path, sha: str) -> str:
        """Run the repository's own pipeline in the background, if it has one."""
        from deep.core.pipeline import PipelineRunner
        try:
            runner = PipelineRunner(dg_dir)
            run = runner.create_run(sha)
        except Exception as exc:
            print(f"Deep Daemon: pipeline not started: {exc}", file=sys.stderr)
            return " Pipeline not started."
        if not run.jobs:
            return ""
        threading.Thread(target=runner.run_pipeline, args=(run,), daemon=True).start()
        return f" Pipeline run {run.run_id} started."

    async def handle_fetch(self, stream: AsyncPktLineStream, dg_dir: Path, args: list[str]):
        """Handle ``fetch <sha>[,<sha>...] [options]``: send the missing objects."""
        if not args:
            await stream.write(b"error missing fetch sha")
            await stream.flush()
            return
        sideband = AsyncSidebandStream(stream.reader, stream.writer) if "--sideband" in args else None
        options = {name: value for name, value in zip(args[1:], args[2:]) if name.startswith("--")}

        def build() -> bytes:
            objects_dir = dg_dir / "objects"
            wants = [odb.check_sha(sha) for sha in args[0].split(",")]
            depth, since = options.get("--depth"), options.get("--shallow-since")
            spec = options.get("--filter")
            if depth or since or spec:
                shas = get_reachable_objects(objects_dir, wants, int(depth) if depth else None, spec,
                                             int(since) if since else None)
            else:
                haves = options.get("--have", "").split(",")
                shas = objects_to_send(objects_dir, wants, [sha for sha in haves if sha])
            return create_pack(objects_dir, shas)

        try:
            if sideband:
                await sideband.send_progress("Preparing objects...")
            pack_data = await asyncio.to_thread(build)
        except Exception as exc:
            if sideband:
                await sideband.send_error(f"fetch failed: {exc}")
            else:
                await stream.write(f"error fetch failed: {exc}".encode("utf-8"))
                await stream.flush()
            return
        header = f"packfile {len(pack_data)}".encode("ascii")
        if sideband:
            await sideband.send_data(header)
            for i in range(0, len(pack_data), 1 << 20):
                await sideband.send_data(pack_data[i:i + (1 << 20)])
        else:
            await stream.write(header)
            stream.writer.write(pack_data)
            await stream.writer.drain()

    async def handle_ls_refs(self, stream: AsyncPktLineStream, dg_dir: Path, args: list[str]):
        """List HEAD, branches and tags."""
        for name, sha in list_refs(dg_dir).items():
            await stream.write(f"{sha} {name}".encode("utf-8"))
        await stream.flush()
