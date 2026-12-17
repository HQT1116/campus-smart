import os
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]


def migrate(url, *arguments):
    env={**os.environ,"MYSQL_URL":url}
    return subprocess.run([sys.executable,"-s","-m","alembic","-c",str(ROOT/"backend/alembic.ini"),*arguments],
                          cwd=ROOT,env=env,capture_output=True,text=True,check=True)


def test_mysql_offline_schema_and_sqlite_upgrade_downgrade(tmp_path):
    result=migrate("mysql+asyncmy://offline:unused@localhost/campus_test","upgrade","head","--sql")
    assert "LONGTEXT" in result.stdout and "DATETIME(6)" in result.stdout
    assert "FOREIGN KEY(conversation_id, run_id)" in result.stdout
    db=tmp_path/"migration.db"
    migrate(f"sqlite+aiosqlite:///{db}","upgrade","head")
    with sqlite3.connect(db) as conn:
        tables={r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
        assert {"messages","chat_runs","conversations", "knowledge_bases", "knowledge_documents",
                "knowledge_versions", "knowledge_chunks", "tool_calls", "venues", "business_drafts",
                "business_previews", "reservations", "bills", "business_events"}.issubset(tables)
        assert conn.execute('select count(*) from venues').fetchone()[0] == 2
        assert "payload_hash_version" in {r[1] for r in conn.execute("pragma table_info(chat_runs)")}
        assert 'task_id' in {r[1] for r in conn.execute('pragma table_info(tool_calls)')}
        assert 'ix_tool_run_task_created' in {r[1] for r in conn.execute('pragma index_list(tool_calls)')}
    migrate(f"sqlite+aiosqlite:///{db}",'downgrade','0004_business')
    with sqlite3.connect(db) as conn:
        assert 'task_id' not in {r[1] for r in conn.execute('pragma table_info(tool_calls)')}
    migrate(f"sqlite+aiosqlite:///{db}",'upgrade','head')
    migrate(f"sqlite+aiosqlite:///{db}","downgrade","base")
    with sqlite3.connect(db) as conn:
        tables={r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
        assert "messages" not in tables
