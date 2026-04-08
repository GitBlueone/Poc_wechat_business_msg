from __future__ import annotations

import base64
import hashlib
import struct
from dataclasses import dataclass
from typing import Iterable

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


class SignatureError(ValueError):
    pass


class DecryptError(ValueError):
    pass


BLOCK_SIZE = 32


@dataclass(slots=True)
class WeComCrypto:
    token: str
    encoding_aes_key: str
    receiver_id: str

    def __post_init__(self) -> None:
        key = self.encoding_aes_key.strip()
        if len(key) != 43:
            raise ValueError("encoding_aes_key must be 43 chars")
        self.aes_key = base64.b64decode(key + "=")
        if len(self.aes_key) != 32:
            raise ValueError("decoded aes key must be 32 bytes")
        self.iv = self.aes_key[:16]

    @staticmethod
    def _sha1(parts: Iterable[str]) -> str:
        data = "".join(sorted(parts)).encode("utf-8")
        return hashlib.sha1(data).hexdigest()

    @staticmethod
    def _pkcs7_unpad(data: bytes) -> bytes:
        if not data:
            raise DecryptError("empty decrypted data")
        pad = data[-1]
        if pad < 1 or pad > BLOCK_SIZE:
            raise DecryptError(f"invalid padding: {pad}")
        return data[:-pad]

    def _aes_decrypt(self, encrypted: bytes) -> bytes:
        cipher = Cipher(algorithms.AES(self.aes_key), modes.CBC(self.iv))
        decryptor = cipher.decryptor()
        padded = decryptor.update(encrypted) + decryptor.finalize()
        return self._pkcs7_unpad(padded)

    def _decode_plaintext(self, decrypted: bytes) -> str:
        if len(decrypted) < 20:
            raise DecryptError("decrypted payload too short")
        content = decrypted[16:]
        xml_len = struct.unpack("!I", content[:4])[0]
        xml_bytes = content[4 : 4 + xml_len]
        receiver = content[4 + xml_len :].decode("utf-8")
        if receiver != self.receiver_id:
            raise DecryptError(f"receiver mismatch: {receiver}")
        return xml_bytes.decode("utf-8")

    def verify_url(self, msg_signature: str, timestamp: str, nonce: str, echostr: str) -> str:
        expected = self._sha1([self.token, timestamp, nonce, echostr])
        if expected != msg_signature:
            raise SignatureError("url verification signature mismatch")
        decrypted = self._aes_decrypt(base64.b64decode(echostr))
        return self._decode_plaintext(decrypted)

    def decrypt_message(self, signature: str, timestamp: str, nonce: str, encrypt: str) -> str:
        expected = self._sha1([self.token, timestamp, nonce, encrypt])
        if expected != signature:
            raise SignatureError("message signature mismatch")
        decrypted = self._aes_decrypt(base64.b64decode(encrypt))
        return self._decode_plaintext(decrypted)
