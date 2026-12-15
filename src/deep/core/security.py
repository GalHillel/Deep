"""
deep.core.security
~~~~~~~~~~~~~~~~~~

Signing keys, commit signatures, and isolated script runs.

Signatures are HMAC-SHA256 codes made with a key from ``.deep/keys``. They
prove that a commit was not altered by anyone without that key. They are not
public-key signatures: whoever can check one can also create one, so they
suit one person or a team sharing a key, not proof of identity to others.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from deep.core.errors import DeepError
from deep.utils.utils import AtomicWriter

PASSPHRASE_ENV = "DEEP_KEYRING_PASSPHRASE"
_LEGACY_PASSPHRASE_ENV = "DEEP_PASSPHRASE"
_LEGACY_DEFAULT = "deep_default_insecure_passphrase"
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


class KeyringError(DeepError):
    """The key file cannot be opened."""


# ── Key storage ──────────────────────────────────────────────────────

@dataclass
class SigningKey:
    key_id: str
    secret: bytes  # 32 random bytes
    created_at: float
    status: str = "active"  # "active" or "revoked"
    algorithm: str = "HMAC-SHA256"

    def to_dict(self) -> dict:
        return {"key_id": self.key_id, "secret_hex": self.secret.hex(), "created_at": self.created_at,
                "status": self.status, "algorithm": self.algorithm}

    @classmethod
    def from_dict(cls, d: dict) -> "SigningKey":
        return cls(key_id=d["key_id"], secret=bytes.fromhex(d["secret_hex"]), created_at=d["created_at"],
                   status=d.get("status", "active"), algorithm=d.get("algorithm", "HMAC-SHA256"))


def _keystream_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """HMAC-SHA256 in counter mode."""
    stream = b"".join(hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
                      for i in range((len(data) + 31) // 32))
    return bytes(a ^ b for a, b in zip(data, stream))


def _derive(passphrase: str, salt: bytes) -> Tuple[bytes, bytes]:
    keys = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, dklen=64, **_SCRYPT)
    return keys[:32], keys[32:]


def _seal(passphrase: str, data: bytes) -> bytes:
    """Encrypt, then authenticate. Salt and nonce are new every time."""
    salt, nonce = os.urandom(16), os.urandom(16)
    encryption_key, mac_key = _derive(passphrase, salt)
    ciphertext = _keystream_xor(encryption_key, nonce, data)
    tag = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).hexdigest()
    return json.dumps({"version": 2, "kdf": "scrypt", "salt": salt.hex(), "nonce": nonce.hex(),
                       "data": ciphertext.hex(), "tag": tag}).encode("ascii")


def _open_sealed(passphrase: str, blob: dict) -> bytes:
    salt, nonce, ciphertext = (bytes.fromhex(blob[k]) for k in ("salt", "nonce", "data"))
    encryption_key, mac_key = _derive(passphrase, salt)
    expected = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, blob["tag"]):
        raise KeyringError(f"cannot open the keyring: wrong {PASSPHRASE_ENV}, or the file is damaged")
    return _keystream_xor(encryption_key, nonce, ciphertext)


def _open_legacy(passphrase: str, raw: bytes) -> bytes:
    """Format of early versions; only read, never written."""
    key = hashlib.sha256(passphrase.encode("utf-8")).digest()
    stream = b"".join(hashlib.sha256(key + i.to_bytes(4, "big")).digest() for i in range((len(raw) + 31) // 32))
    return bytes(a ^ b for a, b in zip(raw, stream))


class KeyManager:
    """The signing keys of a repository.

    Keys are encrypted if a passphrase is given or ``DEEP_KEYRING_PASSPHRASE``
    is set (``keyring.enc``). Otherwise they are stored as plain JSON that only
    the owner may read (``keyring.json``), like an SSH key without a passphrase.
    """

    def __init__(self, dg_dir: Path, passphrase: Optional[str] = None):
        self.keys_dir = dg_dir / "keys"
        self.encrypted_path = self.keys_dir / "keyring.enc"
        self.plain_path = self.keys_dir / "keyring.json"
        self.passphrase = (passphrase or os.environ.get(PASSPHRASE_ENV)
                           or os.environ.get(_LEGACY_PASSPHRASE_ENV) or None)
        self._keys: Dict[str, SigningKey] = {}
        self._load()

    @property
    def keyring_path(self) -> Path:
        return self.encrypted_path if self.passphrase else self.plain_path

    def _load(self) -> None:
        if self.encrypted_path.exists():
            raw = self.encrypted_path.read_bytes()
            try:
                blob = json.loads(raw)
            except ValueError:
                blob = None
            if isinstance(blob, dict) and blob.get("version") == 2:
                if not self.passphrase:
                    raise KeyringError(f"the keyring is encrypted: set {PASSPHRASE_ENV}")
                data = _open_sealed(self.passphrase, blob)
            else:
                data = _open_legacy(self.passphrase or _LEGACY_DEFAULT, raw)
        elif self.plain_path.exists():
            data = self.plain_path.read_bytes()
        else:
            return
        try:
            keys = [SigningKey.from_dict(d) for d in json.loads(data.decode("utf-8"))["keys"]]
        except (ValueError, KeyError, TypeError) as e:
            # Never treat this as "no keys": saving would then erase them.
            raise KeyringError(f"cannot read the keyring in {self.keys_dir}: wrong passphrase, "
                               f"or the file is damaged") from e
        self._keys = {key.key_id: key for key in keys}

    def _save(self) -> None:
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"keys": [k.to_dict() for k in self._keys.values()]}, indent=2).encode("utf-8")
        with AtomicWriter(self.keyring_path, mode="wb") as aw:
            aw.write(_seal(self.passphrase, payload) if self.passphrase else payload)
        os.chmod(self.keyring_path, 0o600)
        other = self.plain_path if self.passphrase else self.encrypted_path
        other.unlink(missing_ok=True)

    def generate_key(self, key_id: Optional[str] = None) -> SigningKey:
        key = SigningKey(key_id=key_id or f"key_{int(time.time())}_{os.urandom(4).hex()}",
                         secret=os.urandom(32), created_at=time.time())
        self._keys[key.key_id] = key
        self._save()
        return key

    def get_active_key(self) -> Optional[SigningKey]:
        """The newest key that is not revoked."""
        active = [k for k in self._keys.values() if k.status == "active"]
        return max(active, key=lambda k: k.created_at) if active else None

    def get_key(self, key_id: str) -> Optional[SigningKey]:
        return self._keys.get(key_id)

    def revoke_key(self, key_id: str) -> bool:
        key = self._keys.get(key_id)
        if key is None:
            return False
        key.status = "revoked"
        self._save()
        return True

    def rotate_key(self, old_key_id: Optional[str] = None) -> SigningKey:
        """Revoke a key (default: the active one) and create its successor."""
        active = self.get_active_key()
        old = old_key_id or (active.key_id if active else None)
        if old:
            self.revoke_key(old)
        return self.generate_key()

    def list_keys(self) -> List[SigningKey]:
        return list(self._keys.values())


# ── Signatures ───────────────────────────────────────────────────────

class CommitSigner:
    """Creates and checks HMAC-SHA256 signatures."""

    def __init__(self, key_manager: KeyManager):
        self.key_manager = key_manager

    def sign(self, data: bytes, key_id: Optional[str] = None) -> Tuple[str, str]:
        """Return ``(signature in hex, key ID)``.

        Raises:
            ValueError: There is no usable key.
        """
        key = self.key_manager.get_key(key_id) if key_id else self.key_manager.get_active_key()
        if key is None:
            raise ValueError("No active signing key available")
        if key.status == "revoked":
            raise ValueError(f"Key {key.key_id} has been revoked")
        return hmac.new(key.secret, data, hashlib.sha256).hexdigest(), key.key_id

    def verify(self, data: bytes, signature_hex: str, key_id: str) -> bool:
        """False for a wrong signature and for an unknown or revoked key."""
        key = self.key_manager.get_key(key_id)
        if key is None or key.status == "revoked":
            return False
        expected = hmac.new(key.secret, data, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected.encode(), str(signature_hex).encode("utf-8", "replace"))

    def verify_commit(self, commit_obj: Any) -> bool:
        """Check a commit's ``SIG:<key id>:<hex>`` signature."""
        parts = (commit_obj.signature or "").split(":")
        if len(parts) != 3 or parts[0] != "SIG":
            return False
        import copy
        unsigned = copy.copy(commit_obj)
        unsigned.signature = None
        return self.verify(unsigned.serialize_content(), parts[2], parts[1])


def verify_peer_commit(commit_obj: Any, key_manager: KeyManager) -> bool:
    """Commits from peers count only with a valid signature by a known key."""
    return CommitSigner(key_manager).verify_commit(commit_obj)


# ── Isolated script runs ─────────────────────────────────────────────

@dataclass
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    duration: float
    operations_log: List[str] = field(default_factory=list)
    timed_out: bool = False


class SandboxRunner:
    """Runs a Python script with a minimal environment and a time limit.

    The script gets an empty working directory, a system-only ``PATH`` and
    none of your environment variables (tokens, for example). This avoids
    accidents, but it is **not** a security boundary: the script runs as you
    and can read and write all your files. Do not run untrusted code with it.
    """

    DEFAULT_TIMEOUT = 30  # seconds

    def __init__(self, dg_dir: Path):
        self.dg_dir = dg_dir
        self.operations_log: List[str] = []

    def _log(self, message: str) -> None:
        self.operations_log.append(f"[{time.time():.3f}] {message}")

    @staticmethod
    def _environment() -> Dict[str, str]:
        if os.name == "nt":
            root = os.environ.get("SystemRoot", "C:\\Windows")
            env = {"PATH": os.pathsep.join([os.path.join(root, "System32"), root]), "SYSTEMROOT": root}
        else:
            env = {"PATH": "/usr/local/bin:/usr/bin:/bin"}
        env.update({name: os.environ[name] for name in ("TEMP", "TMP", "TMPDIR") if name in os.environ})
        env["DEEP_SANDBOX"] = "1"
        return env

    def run(self, script_path: Path, args: Optional[List[str]] = None, timeout: Optional[float] = None,
            cwd: Optional[Path] = None) -> SandboxResult:
        """Run a script; without ``cwd``, in a temporary directory."""
        self.operations_log = []
        timeout = timeout or self.DEFAULT_TIMEOUT
        self._log(f"SANDBOX START: {script_path} (timeout {timeout}s)")
        if not script_path.is_file():
            self._log(f"Script not found: {script_path}")
            return SandboxResult(1, "", f"Script not found: {script_path}", 0.0, self.operations_log)

        temporary = None if cwd else tempfile.mkdtemp(prefix="deep_sandbox_")
        command = [sys.executable, str(script_path), *(args or [])]
        self._log(f"EXEC: {command}")
        start, timed_out = time.perf_counter(), False
        try:
            done = subprocess.run(command, cwd=str(cwd or temporary), env=self._environment(),
                                  capture_output=True, text=True, errors="replace", timeout=timeout)
            exit_code, stdout, stderr = done.returncode, done.stdout, done.stderr
        except subprocess.TimeoutExpired:
            timed_out, exit_code, stdout = True, -1, ""
            stderr = f"Timeout: script exceeded {timeout}s limit"
        finally:
            if temporary:
                shutil.rmtree(temporary, ignore_errors=True)
        duration = time.perf_counter() - start
        self._log(f"SANDBOX END: exit_code={exit_code} duration={duration:.3f}s")
        return SandboxResult(exit_code, stdout, stderr, duration, self.operations_log, timed_out)
