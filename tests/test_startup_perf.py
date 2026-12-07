"""启动期减负优化的正确性回归：流式解密、PBKDF2 缓存、配置缓存、启动宽限。"""
from __future__ import annotations

import hashlib
import hmac
import os
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from Crypto.Cipher import AES

from localdigest import settings_store
from localdigest.core.adapters import wechat_decrypt as wd
from localdigest.runtime import collector_loop


KEY = bytes(range(32))


def _make_encrypted_db(path: Path, key: bytes, salt: bytes, pages: int) -> bytes:
    """按微信 4.x 页格式造一份加密库，返回每页的明文 payload（不含 reserve）。"""
    enc_key, auth_key = wd._derive_keys(key, salt)
    payloads = []
    with path.open("wb") as f:
        for p in range(pages):
            # 第一页首 16 字节被 salt 占据，payload 少 16 字节
            plain_len = wd.PAGE_SIZE - wd.RESERVE - (wd.SALT_SIZE if p == 0 else 0)
            plain = bytes((i * 7 + p) & 0xFF for i in range(plain_len))
            payloads.append(plain)
            iv = bytes((i * 3 + p) & 0xFF for i in range(wd.IV_SIZE))
            cipher = AES.new(enc_key, AES.MODE_CBC, iv=iv).encrypt(plain)
            mac = hmac.new(auth_key, cipher + iv + struct.pack("<I", p + 1),
                           hashlib.sha512).digest()
            f.write((salt if p == 0 else b"") + cipher + iv + mac)
    return payloads


@pytest.fixture(autouse=True)
def _fast_pbkdf2(monkeypatch):
    """测试里降低 PBKDF2 轮数，避免每例都跑 25.6 万轮。"""
    monkeypatch.setattr(wd, "ROUND_COUNT", 64)
    wd._derive_keys.cache_clear()
    yield
    wd._derive_keys.cache_clear()


def test_stream_decrypt_matches_reference(tmp_path: Path):
    """流式解密输出必须与旧「整库读入」实现逐字节一致。"""
    salt = bytes(range(wd.SALT_SIZE))
    enc = tmp_path / "message_0.db"
    plain_payloads = _make_encrypted_db(enc, KEY, salt, pages=5)

    out = tmp_path / "msg_0.plain"
    wd.decrypt_wechat(enc, KEY, out)

    raw = out.read_bytes()
    assert len(raw) == 5 * wd.PAGE_SIZE
    # 第一页：salt 位置回填 SQLite 魔数 + 原 payload + 80 字节零
    assert raw[:wd.SALT_SIZE] == wd.SQLITE_MAGIC
    assert raw[wd.SALT_SIZE:wd.PAGE_SIZE - wd.RESERVE] == plain_payloads[0]
    assert raw[wd.PAGE_SIZE - wd.RESERVE:wd.PAGE_SIZE] == b"\x00" * wd.RESERVE
    # 后续页：payload + 80 字节零
    for p in range(1, 5):
        base = p * wd.PAGE_SIZE
        assert raw[base:base + wd.PAGE_SIZE - wd.RESERVE] == plain_payloads[p]
        assert raw[base + wd.PAGE_SIZE - wd.RESERVE:base + wd.PAGE_SIZE] \
            == b"\x00" * wd.RESERVE


def test_stream_decrypt_bad_key_leaves_no_partial_file(tmp_path: Path):
    """HMAC 失败时不留下残缺的明文库（旧语义：失败不留文件）。"""
    salt = bytes(range(wd.SALT_SIZE))
    enc = tmp_path / "message_0.db"
    _make_encrypted_db(enc, KEY, salt, pages=3)
    out = tmp_path / "msg_0.plain"
    with pytest.raises(ValueError, match="HMAC"):
        wd.decrypt_wechat(enc, bytes(reversed(KEY)), out)
    assert not out.exists()


def test_derive_keys_is_cached():
    """同一 (key, salt) 只派生一次；多账号归属校验重复调用是启动热点。"""
    a1 = wd._derive_keys(KEY, b"salt-one!")
    a2 = wd._derive_keys(KEY, b"salt-one!")
    b1 = wd._derive_keys(KEY, b"salt-two!!")
    assert a1 == a2
    assert a1 != b1
    info = wd._derive_keys.cache_info()
    assert info.hits >= 1
    assert info.misses == 2


def test_json_cache_hit_and_external_change(tmp_path: Path):
    """同指纹命中缓存；外部改文件（mtime 变化）后立即失效。"""
    p = tmp_path / "settings.json"
    p.write_text('{"a": 1}', encoding="utf-8")
    assert settings_store._read_json(p) == {"a": 1}
    p.write_text('{"a": 2}', encoding="utf-8")
    assert settings_store._read_json(p) == {"a": 2}


def test_json_cache_returns_deep_copy(tmp_path: Path):
    """缓存对象不可被就地改写：registry()/set_active() 会改返回值。"""
    p = tmp_path / "accounts.json"
    p.write_text('{"active": {}, "known": []}', encoding="utf-8")
    first = settings_store._read_json(p)
    first["active"]["qq"] = "leak"
    first["known"].append({"x": 1})
    second = settings_store._read_json(p)
    assert second["active"] == {}
    assert second["known"] == []


def test_collect_loop_startup_delay(monkeypatch):
    """宽限期内只 sleep，不触发解密/扫描；delay=0 时直接进循环。"""
    import time as real_time

    class _Bail(Exception):
        pass

    delays: list[float] = []

    def fake_sleep(seconds):
        delays.append(seconds)
        raise _Bail()

    monkeypatch.setattr(collector_loop, "time", SimpleNamespace(
        sleep=fake_sleep, time=real_time.time))

    with pytest.raises(_Bail):
        collector_loop.collect_loop(startup_delay=6.0)
    assert delays == [6.0]

    # delay=0 时直接进入循环（首个 sleep 是循环末尾的 interval，不是宽限期）
    delays.clear()
    monkeypatch.setattr(collector_loop, "refresh_snapshot", lambda: None)
    monkeypatch.setattr(collector_loop, "refresh_wechat_snapshot", lambda: None)
    monkeypatch.setattr(collector_loop, "refresh_dingtalk_snapshot", lambda: None)
    monkeypatch.setattr(collector_loop, "run_round", lambda: None)
    monkeypatch.setattr(collector_loop.settings, "get_intervals",
                        lambda: {"scan_interval": 7, "refresh_interval": 999999})
    with pytest.raises(_Bail):
        collector_loop.collect_loop(startup_delay=0)
    assert delays == [7]
