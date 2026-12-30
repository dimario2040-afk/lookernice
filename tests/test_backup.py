"""Тесты KV-бэкапа MOG: снапшот SQLite, восстановление, флаги."""
from __future__ import annotations

import asyncio
import gzip
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game import backup, config  # noqa: E402


def _make_db(path: Path, name: str = "Test") -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, first_name TEXT)")
    con.execute("INSERT OR REPLACE INTO users (id, first_name) VALUES (1, ?)", (name,))
    con.commit()
    con.close()


def test_snapshot_is_valid_gzip_sqlite(tmp_path):
    db = tmp_path / "src.db"
    _make_db(db, "Alice")
    blob = backup._make_snapshot_bytes(str(db))
    assert blob[:2] == b"\x1f\x8b"
    raw = gzip.decompress(blob)
    assert raw.startswith(b"SQLite format 3\x00")
    out = tmp_path / "restored.db"
    out.write_bytes(raw)
    con = sqlite3.connect(out)
    assert con.execute("SELECT first_name FROM users WHERE id=1").fetchone()[0] == "Alice"
    con.close()


def test_restore_from_kv_when_local_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("MOG_BACKUP_ENABLED", "1")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("MOG_BACKUP_CF_NAMESPACE", "test-ns")

    src = tmp_path / "src.db"
    _make_db(src, "Bob")
    blob = backup._make_snapshot_bytes(str(src))

    dst = tmp_path / "new" / "mog.db"
    monkeypatch.setattr(config, "DB_PATH", str(dst))
    calls = []

    async def fake_get(key=None):
        calls.append(key)
        return blob

    monkeypatch.setattr(backup, "kv_get", fake_get)

    res = asyncio.run(backup.restore_if_needed())
    assert res["restored"] is True
    assert dst.exists()
    assert backup.local_has_data(str(dst)) is True
    con = sqlite3.connect(dst)
    assert con.execute("SELECT first_name FROM users WHERE id=1").fetchone()[0] == "Bob"
    con.close()

    # Локальная база уже с данными — повторное восстановление не перезаписывает.
    res2 = asyncio.run(backup.restore_if_needed())
    assert res2 == {"restored": False, "reason": "local_has_data"}
    assert len(calls) == 1


def test_restore_no_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("MOG_BACKUP_ENABLED", "1")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    dst = tmp_path / "empty" / "mog.db"
    monkeypatch.setattr(config, "DB_PATH", str(dst))

    async def fake_get(key=None):
        return None

    monkeypatch.setattr(backup, "kv_get", fake_get)
    res = asyncio.run(backup.restore_if_needed())
    assert res == {"restored": False, "reason": "no_snapshot"}
    assert not dst.exists()


def test_restore_rejects_garbage(tmp_path, monkeypatch):
    monkeypatch.setenv("MOG_BACKUP_ENABLED", "1")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    dst = tmp_path / "mog.db"
    monkeypatch.setattr(config, "DB_PATH", str(dst))

    async def fake_get(key=None):
        return gzip.compress(b"not a sqlite file")

    monkeypatch.setattr(backup, "kv_get", fake_get)
    res = asyncio.run(backup.restore_if_needed())
    assert res["restored"] is False
    assert res["reason"].startswith("bad_snapshot")
    assert not dst.exists()


def test_snapshot_now_uploads_bytes(tmp_path, monkeypatch):
    monkeypatch.setenv("MOG_BACKUP_ENABLED", "1")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    monkeypatch.setenv("MOG_BACKUP_CF_KEY", "unit-test-key.gz")
    db = tmp_path / "mog.db"
    _make_db(db, "Carol")
    monkeypatch.setattr(config, "DB_PATH", str(db))

    calls = []

    async def fake_put(data, key=None):
        calls.append((data, key))

    monkeypatch.setattr(backup, "kv_put", fake_put)
    backup._state["last_ok"] = 0.0
    backup._state["last_err"] = ""
    backup._state["last_hash"] = ""
    res = asyncio.run(backup.snapshot_now("test"))
    assert res["ok"] is True
    assert len(calls) == 1
    data1, key1 = calls[-1]
    assert key1 == "unit-test-key.gz"
    raw = gzip.decompress(data1)
    assert raw.startswith(b"SQLite format 3\x00")
    assert backup.status()["last_size"] == len(data1)
    assert backup.status()["last_err"] == ""

    # Та же база — повторно в KV не пишем (экономим лимит 1000 записей/сутки).
    res2 = asyncio.run(backup.snapshot_now("again"))
    assert res2["ok"] is True and res2.get("unchanged") is True
    assert len(calls) == 1

    # Данные изменились — снова пишем.
    con = sqlite3.connect(db)
    con.execute("INSERT INTO users (id, first_name) VALUES (2, 'Dave')")
    con.commit()
    con.close()
    res3 = asyncio.run(backup.snapshot_now("changed"))
    assert res3["ok"] is True and not res3.get("unchanged")
    assert len(calls) == 2

    # Ручной /backup (force=True) пишет даже без изменений.
    res4 = asyncio.run(backup.snapshot_now("manual", force=True))
    assert res4["ok"] is True and not res4.get("unchanged")
    assert len(calls) == 3


def test_disabled_locally_without_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("MOG_BACKUP_ENABLED", raising=False)
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    assert backup.enabled() is False
    res = asyncio.run(backup.snapshot_now("test"))
    assert res == {"ok": False, "skipped": "disabled"}
