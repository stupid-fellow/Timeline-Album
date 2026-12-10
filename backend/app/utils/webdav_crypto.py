"""WebDAV 凭据静态加密工具（零外部依赖，Encrypt-then-MAC：SHA-256 CTR + HMAC-SHA256）。"""
import base64
import hashlib
import hmac
import secrets

from app.core.config import settings

_PREFIX = "v1:"
_NONCE_LEN = 16
_TAG_LEN = 32


def _derive_keys() -> tuple[bytes, bytes]:
    master = settings.JWT_SECRET.encode("utf-8")
    enc_key = hmac.new(master, b"footprint-webdav-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"footprint-webdav-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _xor_keystream(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    if not data:
        return b""
    out = bytearray(len(data))
    counter = 0
    pos = 0
    while pos < len(data):
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        take = min(len(block), len(data) - pos)
        for i in range(take):
            out[pos + i] = data[pos + i] ^ block[i]
        pos += take
        counter += 1
    return bytes(out)


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    enc_key, mac_key = _derive_keys()
    nonce = secrets.token_bytes(_NONCE_LEN)
    ciphertext = _xor_keystream(plaintext.encode("utf-8"), enc_key, nonce)
    tag = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    raw = nonce + tag + ciphertext
    return _PREFIX + base64.urlsafe_b64encode(raw).decode("ascii")


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    if not token.startswith(_PREFIX):
        raise ValueError("不支持的密文版本")
    try:
        raw = base64.urlsafe_b64decode(token[len(_PREFIX):].encode("ascii"))
    except Exception as exc:
        raise ValueError("密文格式无效") from exc
    if len(raw) < _NONCE_LEN + _TAG_LEN:
        raise ValueError("密文长度无效")

    nonce = raw[:_NONCE_LEN]
    tag = raw[_NONCE_LEN : _NONCE_LEN + _TAG_LEN]
    ciphertext = raw[_NONCE_LEN + _TAG_LEN :]

    enc_key, mac_key = _derive_keys()
    expected_tag = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("密文完整性校验失败")

    plaintext = _xor_keystream(ciphertext, enc_key, nonce)
    return plaintext.decode("utf-8")
