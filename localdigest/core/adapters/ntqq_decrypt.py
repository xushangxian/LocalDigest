"""NTQQ 数据库「统一解密」：剥 1024 字节头 + sqlcipher3 官方 PRAGMA 序列 + 导出明文。

推倒重写（迭代 5）：不再手写 PBKDF2/AES/HMAC（旧 cipher.py 的 derive_qq_keys
含 salt XOR 0x3A 这种非标准变换，是之前 AES 魔数始终对不上的根因），改用
sqlcipher3（内联 SQLCipher C 库）直接 PRAGMA key 解密，参数序列照抄社区
实测通过的两份权威来源：

参考
  - QQDecrypt「统一解密」 https://qqbackup.github.io/QQDecrypt/decrypt/decrypt_db.html
  - QQBackup/nt_msg_db_util  1.decrypt.py（PRAGMA 顺序实测验证，顺序错会导致失败）

关键事实（2026，全平台 NTQQ）
  - .db = 1024 字节 protobuf 自定义头 + SQLCipher 密文页（page_size=4096）。
  - 头里 field2 = key_meta（128 hex = 64 字节），是向服务端换 key 的凭证，本身
    **不是** SQLCipher 密码。
  - SQLCipher 密码 = 16 字节 ASCII 字符串，账号固定，登录后由服务端 OIDB 0xcde 返回
    => Windows/Linux 上「纯离线算 key」不成立，必须运行时取（调试器或 frida hook
    nt_sqlite3_key_v2）。旧 Android 的 md5(md5(nt_uid)+rand) 只覆盖
    9.0.65-9.1.60，且官方标注「近期版本未确认」。
  - 解密参数（官方）：cipher_page_size=4096 -> key -> kdf_iter=4000
    -> cipher_hmac_algorithm=HMAC_SHA1 -> cipher_kdf_algorithm=PBKDF2_HMAC_SHA512
    （gpro 频道库的 HMAC 是 HMAC_SHA512）。
"""

from __future__ import annotations

import pathlib
import shutil
import sqlite3
import tempfile

import sqlcipher3.dbapi2 as sc

NTQQ_HEADER_MAGIC = b"SQLite header 3\x00"
NTQQ_HEADER_SIZE = 1024
BATCH_SIZE = 5000  # 大表分批搬，避免 fetchall 撑爆内存

_INTERNAL_TABLES = {
    "sqlite_sequence",
    "sqlite_stat1",
    "sqlite_stat2",
    "sqlite_stat3",
    "sqlite_stat4",
}


def detect_header_size(db_path: pathlib.Path) -> int:
    """返回自定义头长度（字节）。QQ NT 固定 1024，由头内 [16:18] BE16 声明。

    魔数非 SQLite header 3\x00 时返回 0（无自定义头，例如标准 SQLite / 合成库）。
    """
    with open(db_path, "rb") as f:
        head = f.read(32)
    if head[:16] == NTQQ_HEADER_MAGIC:
        size = int.from_bytes(head[16:18], "big")
        if 0 < size < 4096:
            return size
    return 0


def strip_header(src: pathlib.Path, dst: pathlib.Path) -> pathlib.Path:
    """剥掉前 detect_header_size 字节（QQ NT 实测 1024），写出中间文件。

    幂等：若目标已存在且大小正确则跳过（支持断点重跑）。
    """
    size = detect_header_size(src)
    expected = src.stat().st_size - size
    if dst.exists() and dst.stat().st_size == expected:
        return dst
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        fin.seek(size)
        while chunk := fin.read(64 << 20):  # 64 MiB 分块
            fout.write(chunk)
    if dst.stat().st_size != expected:
        raise RuntimeError(f"剥头写出大小不符：期望 {expected:,}，实际 {dst.stat().st_size:,}")
    return dst


def _key_literal(key: bytes) -> str:
    """把密钥字节转成 PRAGMA key 的 SQL 字面量。

    - 全为可打印 ASCII（社区格式 #8...@uJ 或随机可见串）=> 文本字面量（转义引号）。
    - 含非 ASCII 字节 => 用 x'...' blob 字面量，避免编码/引号问题。
    """
    if key and all(0x20 <= b < 0x7F for b in key):
        return "'" + key.decode("ascii").replace("'", "''") + "'"
    return "x'" + key.hex() + "'"


def open_encrypted(db_path: pathlib.Path, key: bytes,
                   hmac_algorithm: str = "HMAC_SHA1") -> sc.Connection:
    """打开 SQLCipher 密文库并验证 key 正确性。

    PRAGMA 顺序不能变：cipher_page_size 必须在 key 之前；其余在其后
    （1.decrypt.py 实测）。key 错时 SELECT count(*) FROM sqlite_master 抛
    file is not a database / database disk image is malformed。
    """
    conn = sc.connect(str(db_path), isolation_level=None)
    conn.execute("PRAGMA cipher_page_size = 4096;")
    conn.execute(f"PRAGMA key = {_key_literal(key)};")
    conn.execute("PRAGMA kdf_iter = 4000;")
    conn.execute(f"PRAGMA cipher_hmac_algorithm = {hmac_algorithm};")
    conn.execute("PRAGMA cipher_kdf_algorithm = PBKDF2_HMAC_SHA512;")
    conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()  # 触发真实读取以验 key
    return conn


def list_tables(enc: sc.Connection) -> list[str]:
    return [r[0] for r in enc.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]


def export_plain(enc: sc.Connection, out_path: pathlib.Path) -> None:
    """把已打开的密文库内容完整搬到明文 sqlite3（表 + 数据 + 索引）。

    用 fetchmany 分批搬数据，避免大表（消息库动辄百万行）撑爆内存；不做
    页级损坏跳过（社区 1.decrypt.py 有该增强，需要时再补）。
    """
    plain = sqlite3.connect(str(out_path))
    try:
        plain.execute("PRAGMA journal_mode = WAL;")
        plain.execute("PRAGMA synchronous = NORMAL;")

        for table in list_tables(enc):
            if table in _INTERNAL_TABLES:
                continue
            ddl = enc.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not ddl or not ddl[0]:
                continue
            ddl_sql = ddl[0]
            upper = ddl_sql.lstrip().upper()
            if upper.startswith("CREATE TABLE"):
                ddl_sql = "CREATE TABLE IF NOT EXISTS " + ddl_sql[len("CREATE TABLE"):]
            elif upper.startswith("CREATE VIRTUAL TABLE"):
                ddl_sql = "CREATE VIRTUAL TABLE IF NOT EXISTS " + ddl_sql[len("CREATE VIRTUAL TABLE"):]
            plain.execute(ddl_sql)

            cur = enc.execute(f'SELECT * FROM "{table}"')
            ncols = len(cur.description)
            ph = ",".join("?" * ncols)
            while rows := cur.fetchmany(BATCH_SIZE):
                plain.executemany(f'INSERT OR IGNORE INTO "{table}" VALUES ({ph})', rows)
                plain.commit()
            cur.close()

        # 索引（表都建好后统一建，避免先于表报错）
        for (idx_sql,) in enc.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"):
            try:
                plain.execute(idx_sql)
            except sqlite3.Error:
                pass  # 已存在 / 依赖表缺失时跳过
        plain.commit()
    finally:
        plain.close()


def decrypt_ntqq(db_path: pathlib.Path, key: bytes, out_path: pathlib.Path,
                 hmac_algorithm: str = "HMAC_SHA1",
                 keep_clear: bool = False) -> pathlib.Path:
    """一键：剥头 -> sqlcipher3 解密 -> 导出明文 SQLite，返回输出路径。

    若源库旁存在 ``-wal``（QQ 运行中、最新数据尚未 checkpoint 进主库的常见状态），
    连同 ``-wal``/``-shm`` 一起拷到临时目录，剥头后让 sqlcipher3 checkpoint 合并
    WAL 帧，再导出——这样「开着 QQ 也能解到最新数据」，无需反复退出登录。
    """
    db_path = pathlib.Path(db_path)
    out_path = pathlib.Path(out_path)

    if not _stage_with_wal(db_path, key, out_path, hmac_algorithm):
        # 无 WAL：走原路径（剥头后直接解密导出）
        clear = db_path.with_name(db_path.name + ".clear")
        strip_header(db_path, clear)
        enc = open_encrypted(clear, key, hmac_algorithm=hmac_algorithm)
        try:
            export_plain(enc, out_path)
        finally:
            enc.close()
            if not keep_clear and clear.exists():
                clear.unlink(missing_ok=True)
    return out_path


def _stage_with_wal(db_path: pathlib.Path, key: bytes, out_path: pathlib.Path,
                    hmac_algorithm: str) -> bool:
    """有 ``-wal`` 时：拷贝 .db + -wal + -shm 到临时目录并 checkpoint 导出，返回是否命中。

    SQLCipher 的 WAL 帧也是加密的；sqlcipher3 打开主库后能按 WAL 头里的 salt 派生
    WAL 密钥透明解密，``wal_checkpoint(TRUNCATE)`` 会把 WAL 帧并回主库，之后导出即含
    最新数据。返回值 False 表示无 WAL（调用方回退到纯主库路径）。
    """
    wal = pathlib.Path(str(db_path) + "-wal")
    if not wal.exists():
        return False

    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        staged = td / "ntqq_staged.db"
        # 先拷 -wal、后剥头主库：若拷贝中途 QQ 恰好 checkpoint，主库会作为「提交点」
        # 取到较新状态，多余的 WAL 帧会被按 change counter 忽略，避免主库新/WAL 旧的不一致。
        shutil.copy2(wal, td / "ntqq_staged.db-wal")
        strip_header(db_path, staged)
        # 不拷 -shm：它是未加密的 WAL 索引，拷到 QQ 正在写的实时文件反而可能撕裂；
        # SQLite 打开时会按 -wal 头自动重建 -shm。
        enc = open_encrypted(staged, key, hmac_algorithm=hmac_algorithm)
        try:
            enc.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            export_plain(enc, out_path)
        finally:
            enc.close()
    return True
