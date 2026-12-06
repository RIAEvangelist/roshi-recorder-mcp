"""Local secret encryption for Google Recorder session cookies.

Uses native Windows DPAPI (CryptProtectData / CryptUnprotectData via stdlib ctypes)
on Windows so cookies are cryptographically bound to the current OS user profile with
zero third-party dependencies. On macOS/Linux (or when DPAPI is unavailable), uses
PBKDF2-HMAC-SHA256 + HMAC-SHA256 authenticated stream encryption backed by an owner-only
(0600) machine key in `~/.roshi-recorder-mcp/.vault_key`.

SECURITY CONTRACT:
- Never log, print, or include decrypted cookies in exception messages or return dicts.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from typing import Any


class SecretCryptoError(RuntimeError):
    """Raised when encrypting or decrypting local Recorder secrets fails."""


_DPAPI_ENTROPY = b"roshi-recorder-mcp-v1"


def _tighten_permissions(path: Path, *, is_dir: bool = False) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o700 if is_dir else 0o600)
    except OSError:
        pass


if sys.platform == "win32":

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.c_uint32),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_wchar_p,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = ctypes.c_bool
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = ctypes.c_bool
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p


def _dpapi_protect(plaintext: bytes) -> bytes:
    if sys.platform != "win32":
        raise SecretCryptoError("DPAPI is only available on Windows")
    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    ent_buf = ctypes.create_string_buffer(_DPAPI_ENTROPY, len(_DPAPI_ENTROPY))
    in_blob = _DATA_BLOB(len(plaintext), in_buf)
    ent_blob = _DATA_BLOB(len(_DPAPI_ENTROPY), ent_buf)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "roshi-recorder-mcp",
        ctypes.byref(ent_blob),
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    )
    if not ok:
        raise SecretCryptoError("Windows DPAPI CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if sys.platform != "win32":
        raise SecretCryptoError("DPAPI is only available on Windows")
    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    ent_buf = ctypes.create_string_buffer(_DPAPI_ENTROPY, len(_DPAPI_ENTROPY))
    in_blob = _DATA_BLOB(len(ciphertext), in_buf)
    ent_blob = _DATA_BLOB(len(_DPAPI_ENTROPY), ent_buf)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    )
    if not ok:
        raise SecretCryptoError("Windows DPAPI CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def _load_or_create_master_key(config_dir: Path) -> bytes:
    config_dir.mkdir(parents=True, exist_ok=True)
    _tighten_permissions(config_dir, is_dir=True)
    key_path = config_dir / ".vault_key"
    if key_path.exists():
        raw = key_path.read_text(encoding="utf-8").strip()
        try:
            key = base64.urlsafe_b64decode(raw.encode("ascii"))
            if len(key) == 32:
                return key
        except Exception as exc:
            raise SecretCryptoError("Corrupt local vault key") from exc
    key = secrets.token_bytes(32)
    fd, tmp_name = tempfile.mkstemp(prefix=".vault_key.", suffix=".tmp", dir=str(config_dir))
    tmp_path = Path(tmp_name)
    try:
        _tighten_permissions(tmp_path)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(base64.urlsafe_b64encode(key).decode("ascii") + "\n")
        os.replace(tmp_path, key_path)
        _tighten_permissions(key_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _hmac_stream_encrypt(plaintext: bytes, master_key: bytes) -> dict[str, str]:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", master_key, salt, 120_000, dklen=64)
    enc_key, mac_key = derived[:32], derived[32:]
    stream = _keystream(enc_key, nonce, len(plaintext))
    ct = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(mac_key, salt + nonce + ct, hashlib.sha256).digest()
    return {
        "scheme": "pbkdf2-hmac-stream-v1",
        "salt": base64.urlsafe_b64encode(salt).decode("ascii"),
        "nonce": base64.urlsafe_b64encode(nonce).decode("ascii"),
        "ciphertext": base64.urlsafe_b64encode(ct).decode("ascii"),
        "tag": base64.urlsafe_b64encode(tag).decode("ascii"),
    }


def _hmac_stream_decrypt(envelope: dict[str, Any], master_key: bytes) -> bytes:
    salt = base64.urlsafe_b64decode(str(envelope["salt"]).encode("ascii"))
    nonce = base64.urlsafe_b64decode(str(envelope["nonce"]).encode("ascii"))
    ct = base64.urlsafe_b64decode(str(envelope["ciphertext"]).encode("ascii"))
    expected_tag = base64.urlsafe_b64decode(str(envelope["tag"]).encode("ascii"))
    derived = hashlib.pbkdf2_hmac("sha256", master_key, salt, 120_000, dklen=64)
    enc_key, mac_key = derived[:32], derived[32:]
    actual_tag = hmac.new(mac_key, salt + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_tag, actual_tag):
        raise SecretCryptoError("Encrypted payload failed integrity check")
    stream = _keystream(enc_key, nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, stream))


def encrypt_json_file(path: Path, payload: Any, *, config_dir: Path) -> Path:
    """Encrypt JSON-serializable payload atomically to `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _tighten_permissions(path.parent, is_dir=True)
    raw_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    envelope: dict[str, Any]
    if sys.platform == "win32":
        try:
            blob = _dpapi_protect(raw_bytes)
            envelope = {
                "scheme": "win32-dpapi-v1",
                "blob": base64.b64encode(blob).decode("ascii"),
            }
        except SecretCryptoError:
            master = _load_or_create_master_key(config_dir)
            envelope = _hmac_stream_encrypt(raw_bytes, master)
    else:
        master = _load_or_create_master_key(config_dir)
        envelope = _hmac_stream_encrypt(raw_bytes, master)

    serialized = json.dumps(envelope, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        _tighten_permissions(tmp_path)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
        os.replace(tmp_path, path)
        _tighten_permissions(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def decrypt_json_file(path: Path, *, config_dir: Path) -> Any:
    """Decrypt JSON payload from `path` (supports DPAPI, PBKDF2-HMAC, or legacy plaintext)."""
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict) or "scheme" not in data:
        # Legacy plaintext JSON (caller can migrate to encrypted)
        return data
    scheme = str(data.get("scheme", ""))
    if scheme == "win32-dpapi-v1":
        blob = base64.b64decode(str(data["blob"]).encode("ascii"))
        raw = _dpapi_unprotect(blob)
        return json.loads(raw.decode("utf-8"))
    if scheme == "pbkdf2-hmac-stream-v1":
        master = _load_or_create_master_key(config_dir)
        raw = _hmac_stream_decrypt(data, master)
        return json.loads(raw.decode("utf-8"))
    raise SecretCryptoError(f"Unsupported encryption scheme: {scheme!r}")
