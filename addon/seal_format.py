"""Pure-stdlib .ankiseal challenge file format.

Provides honest anti-peek sealing and tamper verification with zero external
dependencies so friends only need to install the Anki add-on itself.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
import zlib
from dataclasses import dataclass, asdict
from typing import Any, Dict, Tuple

MAGIC = b"ANKISEAL\x01"
SALT_LEN = 16
TAG_LEN = 32
FORMAT_PEPPER = b"sealed-art-anki/v1/anti-peek-envelope"

VALID_GOAL_TYPES = ("reviews", "due_zero_days", "mature_cards")
VALID_REVEAL_MODES = ("anti_spoiler", "quadtree", "plaster")


class SealFormatError(ValueError):
    """Raised when a .ankiseal file is invalid, corrupted, or tampered with."""


@dataclass
class ChallengeHeader:
    challenge_id: str
    sender: str
    hint: str
    goal_type: str
    goal_target: int
    deck_filter: str
    reveal_mode: str
    kintsugi: bool
    image_mime: str
    image_w: int
    image_h: int
    seed: int
    created_at: int
    version: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChallengeHeader":
        try:
            goal_type = str(data["goal_type"])
            if goal_type not in VALID_GOAL_TYPES:
                raise SealFormatError(f"Unsupported goal_type: {goal_type}")

            reveal_mode = str(data.get("reveal_mode", "anti_spoiler"))
            if reveal_mode not in VALID_REVEAL_MODES:
                reveal_mode = "anti_spoiler"

            goal_target = int(data["goal_target"])
            if goal_target < 1:
                raise SealFormatError("goal_target must be at least 1")

            return cls(
                challenge_id=str(data["challenge_id"]),
                sender=str(data.get("sender", "A Friend")).strip() or "A Friend",
                hint=str(data.get("hint", "")).strip(),
                goal_type=goal_type,
                goal_target=goal_target,
                deck_filter=str(data.get("deck_filter", "")).strip(),
                reveal_mode=reveal_mode,
                kintsugi=bool(data.get("kintsugi", True)),
                image_mime=str(data.get("image_mime", "image/jpeg")),
                image_w=int(data.get("image_w", 0)),
                image_h=int(data.get("image_h", 0)),
                seed=int(data.get("seed", 1)),
                created_at=int(data.get("created_at", int(time.time()))),
                version=int(data.get("version", 1)),
            )
        except KeyError as exc:
            raise SealFormatError(f"Missing header field: {exc}") from exc


def _derive_keys(salt: bytes) -> Tuple[bytes, bytes]:
    enc_key = hashlib.sha256(FORMAT_PEPPER + b"|enc|" + salt).digest()
    mac_key = hashlib.sha256(FORMAT_PEPPER + b"|mac|" + salt).digest()
    return enc_key, mac_key


def _xor_keystream(data: bytes, key: bytes, salt: bytes) -> bytes:
    """Fast SHA-256 counter-mode XOR using only Python stdlib."""
    out = bytearray(len(data))
    block_size = 32
    total = len(data)
    counter = 0
    offset = 0
    base = key + salt
    while offset < total:
        stream = hashlib.sha256(base + struct.pack(">Q", counter)).digest()
        end = min(offset + block_size, total)
        for i in range(offset, end):
            out[i] = data[i] ^ stream[i - offset]
        offset = end
        counter += 1
    return bytes(out)


def seal_challenge(
    *,
    image_bytes: bytes,
    image_mime: str = "image/jpeg",
    image_w: int = 0,
    image_h: int = 0,
    sender: str = "A Friend",
    hint: str = "",
    secret_message: str = "",
    goal_type: str = "reviews",
    goal_target: int = 500,
    deck_filter: str = "AnKing",
    reveal_mode: str = "anti_spoiler",
    kintsugi: bool = True,
    seed: int | None = None,
) -> Tuple[bytes, ChallengeHeader]:
    """Encode an image and secret note into an unreadable .ankiseal blob."""
    if not image_bytes:
        raise ValueError("image_bytes cannot be empty")
    if goal_type not in VALID_GOAL_TYPES:
        raise ValueError(f"goal_type must be one of {VALID_GOAL_TYPES}")
    if reveal_mode not in VALID_REVEAL_MODES:
        raise ValueError(f"reveal_mode must be one of {VALID_REVEAL_MODES}")
    if goal_target < 1:
        raise ValueError("goal_target must be >= 1")

    challenge_seed = seed if seed is not None else secrets.randbelow(2**31 - 1) + 1
    header = ChallengeHeader(
        challenge_id=secrets.token_hex(8),
        sender=sender.strip() or "A Friend",
        hint=hint.strip(),
        goal_type=goal_type,
        goal_target=int(goal_target),
        deck_filter=deck_filter.strip(),
        reveal_mode=reveal_mode,
        kintsugi=bool(kintsugi),
        image_mime=image_mime,
        image_w=int(image_w),
        image_h=int(image_h),
        seed=int(challenge_seed),
        created_at=int(time.time()),
    )

    header_bytes = json.dumps(header.to_dict(), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload_obj = {
        "secret_message": secret_message.strip(),
        "image_b64": base64.b64encode(image_bytes).decode("ascii"),
    }
    raw_payload = json.dumps(payload_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(raw_payload, level=6)

    salt = secrets.token_bytes(SALT_LEN)
    enc_key, mac_key = _derive_keys(salt)
    ciphertext = _xor_keystream(compressed, enc_key, salt)

    body = MAGIC + salt + struct.pack(">I", len(header_bytes)) + header_bytes + ciphertext
    tag = hmac.new(mac_key, body, hashlib.sha256).digest()
    return body + tag, header


def read_header(blob: bytes) -> ChallengeHeader:
    """Validate signature and parse only the public metadata header."""
    min_len = len(MAGIC) + SALT_LEN + 4 + TAG_LEN
    if len(blob) < min_len or not blob.startswith(MAGIC):
        raise SealFormatError("Not a valid .ankiseal file.")

    body = blob[:-TAG_LEN]
    tag = blob[-TAG_LEN:]
    salt_start = len(MAGIC)
    salt = body[salt_start : salt_start + SALT_LEN]
    _, mac_key = _derive_keys(salt)
    expected_tag = hmac.new(mac_key, body, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise SealFormatError("This .ankiseal file appears corrupted or modified.")

    len_start = salt_start + SALT_LEN
    (header_len,) = struct.unpack(">I", body[len_start : len_start + 4])
    hdr_start = len_start + 4
    hdr_end = hdr_start + header_len
    if hdr_end > len(body):
        raise SealFormatError("Invalid .ankiseal header length.")

    try:
        header_dict = json.loads(body[hdr_start:hdr_end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SealFormatError("Malformed .ankiseal header JSON.") from exc

    return ChallengeHeader.from_dict(header_dict)


def unseal_challenge(blob: bytes) -> Tuple[ChallengeHeader, bytes, str]:
    """Verify and decode a .ankiseal blob into (header, image_bytes, secret_message)."""
    header = read_header(blob)

    body = blob[:-TAG_LEN]
    salt_start = len(MAGIC)
    salt = body[salt_start : salt_start + SALT_LEN]
    len_start = salt_start + SALT_LEN
    (header_len,) = struct.unpack(">I", body[len_start : len_start + 4])
    ciphertext = body[len_start + 4 + header_len :]

    enc_key, _ = _derive_keys(salt)
    try:
        compressed = _xor_keystream(ciphertext, enc_key, salt)
        raw_payload = zlib.decompress(compressed)
        payload = json.loads(raw_payload.decode("utf-8"))
        image_bytes = base64.b64decode(payload["image_b64"].encode("ascii"))
        secret_message = str(payload.get("secret_message", ""))
    except Exception as exc:
        raise SealFormatError("Could not decode .ankiseal payload.") from exc

    return header, image_bytes, secret_message
