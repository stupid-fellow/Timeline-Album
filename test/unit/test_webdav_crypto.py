"""单元测试 — WebDAV 凭据静态加密（Encrypt-then-MAC）。"""
import pytest

from app.utils.webdav_crypto import decrypt_secret, encrypt_secret


@pytest.mark.unit
class TestWebDavCrypto:
    def test_encrypt_decrypt_roundtrip_and_random_nonce(self):
        plain = "app-specific-webdav-pass-123!@#"
        c1 = encrypt_secret(plain)
        c2 = encrypt_secret(plain)

        assert c1 != plain
        assert c1 != c2  # 每次随机 nonce，密文不可预测
        assert decrypt_secret(c1) == plain
        assert decrypt_secret(c2) == plain

    def test_tampered_ciphertext_raises_value_error(self):
        token = encrypt_secret("my-secret")
        tampered = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
        with pytest.raises(ValueError):
            decrypt_secret(tampered)
