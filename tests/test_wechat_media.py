"""微信 4.x 图片解密 / 定位 / md5 提取单测（纯合成样本，不依赖真实微信库）。"""
from __future__ import annotations

import struct

from localdigest.media import wechat_media as wm


JPEG = b"\xff\xd8\xff\xe0" + b"JFIF\x00" + b"x" * 40 + b"\xff\xd9"


def _v2_bytes(plaintext: bytes, aes_key: bytes, xor_key: int) -> bytes:
    """按实测格式合成 V2 .dat：magic + aes_size + xor_size + flag + AES头 + 16分隔 + XOR尾。"""
    from Crypto.Cipher import AES
    aes_size = 16
    head, tail = plaintext[:aes_size], plaintext[aes_size:]
    enc_head = AES.new(aes_key, AES.MODE_ECB).encrypt(head)
    enc_tail = bytes(b ^ xor_key for b in tail)
    sep = b"\xa2\xb3\x82\xa8\x39\x4d\xfe\x19\xeb\x92\x6c\x16\xb3\x71\x9f\x7e"
    return (_V2_MAGIC + struct.pack("<II", aes_size, len(enc_tail))
            + b"\x01" + enc_head + sep + enc_tail)


_V2_MAGIC = b"\x07\x08V2\x08\x07"


def test_derive_media_keys_ascii_hex():
    """AES key 是 hex 字符串前 16 个 ASCII 字节，不是 8 字节二进制。"""
    key, xor = wm.derive_media_keys(123456789, "wxid_demo_b_1234")
    assert len(key) == 16
    assert key == key.encode("ascii") if isinstance(key, str) else True
    assert all(c in b"0123456789abcdef" for c in key)
    assert xor == 123456789 & 0xFF
    # wxid 清洗：带不带后缀派生结果应一致
    assert wm.derive_media_keys(123456789, "wxid_demo")[0] == key


def test_decrypt_v2_roundtrip():
    key, xor = wm.derive_media_keys(42, "wxid_demo")
    data = _v2_bytes(JPEG, key, xor)
    out, ver = wm.decrypt_dat(data, [(key, xor)])
    assert ver == "v2"
    assert out == JPEG


def test_decrypt_v2_total_length_check():
    """总长不符必须拒绝（防错误 key / 损坏文件蒙混）。"""
    key, xor = wm.derive_media_keys(1, "wxid_a")
    data = _v2_bytes(JPEG, key, xor) + b"junk"
    out, _ = wm.decrypt_dat(data, [(key, xor)])
    assert out is None


def test_decrypt_v0_xor():
    xor = 0x37
    data = bytes(b ^ xor for b in JPEG)
    out, ver = wm.decrypt_dat(data, [])
    assert ver == "v0"
    assert out == JPEG


def test_decrypt_wrong_key_returns_none():
    _, _ = wm.derive_media_keys(1, "wxid_a")
    data = _v2_bytes(JPEG, wm.derive_media_keys(9, "wxid_b")[0], 9 & 0xFF)
    out, ver = wm.decrypt_dat(data, [wm.derive_media_keys(1, "wxid_a")])
    assert out is None and "key_mismatch" in ver


def test_extract_md5_candidates_from_protobuf():
    md5 = "a" * 32
    packed = b"\x08\x01\x12\x22" + md5.encode() + b"\x1a\x03abc"
    got = wm.extract_md5_candidates([b"", packed])
    assert md5 in got
    assert len(got) <= 8


def test_extract_md5_dedup_and_uppercase():
    a, b = "b" * 32, "c" * 32
    got = wm.extract_md5_candidates([a.upper().encode(), a.encode(), b.encode()])
    assert got == [a, b]  # 大写转小写、去重、保序


def test_clean_wxid():
    assert wm.clean_wxid("wxid_abcd_b_1234") == "wxid_abcd"
    assert wm.clean_wxid("wxid_abcd") == "wxid_abcd"


def test_parse_wechat_image_message_carries_md5():
    """图片消息即使正文误解码，也以 local_type 为准识别并带上 md5 候选。"""
    import datetime
    from localdigest.core.parsers.wechat_messages import parse_wechat_message

    md5 = "d" * 32
    raw = b"\x28\x2f\x2e\x60" + md5.encode()  # 私有 BLOB，内嵌 32hex
    row = {
        "message_content": raw,
        "local_type": 3,
        "local_id": 7,
        "create_time": int(datetime.datetime(2026, 11, 29).timestamp()),
        "real_sender_id": "wxid_x",
        "packed_info_data": b"\x12\x22" + md5.encode(),
    }
    msg = parse_wechat_message(row, "1234@chatroom")
    assert msg is not None
    assert msg.media_kind == "wechat_image"
    assert md5 in (msg.media_candidates or ())
    assert msg.text == "[微信图片]"


def test_parse_wechat_video_stays_placeholder():
    from localdigest.core.parsers.wechat_messages import parse_wechat_message
    row = {"message_content": b"\x00\x01", "local_type": 43,
           "local_id": 1, "create_time": 1, "real_sender_id": "x"}
    msg = parse_wechat_message(row, "peer")
    assert msg.media_kind == "wechat_media"
    assert msg.text == "[微信视频]"
