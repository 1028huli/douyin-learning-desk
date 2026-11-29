import json
import os
import secrets
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
ROOT = Path(
    os.environ.get("FAVORITES_DATA", Path(__file__).resolve().parents[1] / ".local")
)
TEMP = ROOT / "work"
CATEGORIES = ("项目推荐", "技术教程", "经验分享", "其他")
CURSOR_TIME = "single_item_cursor"
TIME_FIELDS = ("collect_time", "collect_timestamp", "favorite_time")
DEFAULTS = {
    "cookie": "",
    "provider": "openai",
    "api_key": "",
    "model": "",
    "base_url": "",
    "github_token": "",
    "asr_mode": "cli",
    "asr_model": "",
    "asr_url": "http://127.0.0.1:8080/v1/audio/transcriptions",
    "asr_service_model": "whisper-1",
    "daily": "07:00",
    "time_field": "",
}
SECRETS = ("cookie", "api_key", "github_token")


class Problem(Exception):
    """A short, safe message suitable for the task log."""


def now():
    return datetime.now(ZONE)


def yesterday():
    return (now().date() - timedelta(days=1)).isoformat()


@contextmanager
def db():
    conn = sqlite3.connect(ROOT / "desk.db", timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def setup():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    TEMP.mkdir(exist_ok=True, mode=0o700)
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS items (
          id TEXT PRIMARY KEY, url TEXT NOT NULL, collected TEXT, summary TEXT, category TEXT,
          state TEXT NOT NULL DEFAULT 'queued', error TEXT);
        CREATE INDEX IF NOT EXISTS items_date ON items(collected);
        CREATE TABLE IF NOT EXISTS projects (
          slug TEXT PRIMARY KEY COLLATE NOCASE, summary TEXT NOT NULL, category TEXT NOT NULL,
          stars INTEGER, forks INTEGER, updated TEXT, opened INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS links (
          item TEXT REFERENCES items(id), slug TEXT COLLATE NOCASE REFERENCES projects(slug),
          PRIMARY KEY(item, slug));
        CREATE TABLE IF NOT EXISTS clues (
          id INTEGER PRIMARY KEY, item TEXT REFERENCES items(id), name TEXT NOT NULL, slug TEXT,
          options TEXT NOT NULL DEFAULT '[]', state TEXT NOT NULL DEFAULT 'lookup', UNIQUE(item,name));
        CREATE TABLE IF NOT EXISTS runs (
          id INTEGER PRIMARY KEY, started TEXT, ended TEXT, state TEXT, message TEXT, indexed INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        """)


def recover():
    # Called only by the process holding the workspace lock.
    for entry in TEMP.iterdir():
        if entry.is_dir() and entry.name.startswith("task-"):
            shutil.rmtree(entry)
    with db() as c:
        c.execute(
            "UPDATE runs SET state='interrupted',message='上次运行中断，将重新扫描',ended=? WHERE state='running'",
            (now().isoformat(),),
        )


def settings():
    with db() as c:
        return {**DEFAULTS, **dict(c.execute("SELECT key,value FROM settings"))}


def records(rows):
    return [dict(row) for row in rows]


def index_items(page):
    with db() as c:
        c.executemany(
            """INSERT INTO items(id,url,collected) VALUES (?,?,?)
            ON CONFLICT(id) DO UPDATE SET url=excluded.url,
            collected=COALESCE(excluded.collected,items.collected)""",
            [(x["id"], x["url"], x["collected"]) for x in page],
        )


def save_analysis(key, result):
    with db() as c:
        c.execute(
            "UPDATE items SET summary=?,category=?,state='done',error=NULL WHERE id=?",
            (result["summary"], result["category"], key),
        )
        for clue in result["projects"]:
            c.execute(
                "INSERT OR IGNORE INTO clues(id,item,name,slug) VALUES(?,?,?,?)",
                (secrets.randbits(62), key, clue["name"], clue["slug"]),
            )


def save_project(clue, project):
    with db() as c:
        claimed = c.execute(
            "DELETE FROM clues WHERE id=? AND item=?", (clue["id"], clue["item"])
        )
        if not claimed.rowcount:
            raise Problem("这条项目线索已处理，请刷新查看结果")
        c.execute(
            """INSERT INTO projects(slug,summary,category,stars,forks,updated) VALUES(?,?,?,?,?,?)
            ON CONFLICT(slug) DO UPDATE SET summary=excluded.summary,category=excluded.category,
            stars=excluded.stars,forks=excluded.forks,updated=excluded.updated""",
            (
                project["slug"],
                project["summary"],
                project["category"],
                project["stars"],
                project["forks"],
                now().isoformat(timespec="seconds"),
            ),
        )
        c.execute(
            "INSERT OR IGNORE INTO links VALUES(?,?)", (clue["item"], project["slug"])
        )


def collection_view(day, category="", tag=""):
    with db() as c:
        params = []
        conditions = []
        if day == "unknown":
            conditions.append("collected IS NULL")
        elif day != "all":
            conditions.append("substr(collected,1,10)=?")
            params.append(day)
        if category in CATEGORIES:
            conditions.append("category=?")
            params.append(category)
        if tag in ("github", "none", "review", "working"):
            conditions.append("tag=?")
            params.append(tag)
        where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        rows = records(
            c.execute(
                """SELECT * FROM (SELECT i.*, CASE
            WHEN EXISTS(SELECT 1 FROM links WHERE item=i.id) THEN 'github'
            WHEN EXISTS(SELECT 1 FROM clues WHERE item=i.id) THEN 'review'
            WHEN state='done' THEN 'none' ELSE 'working' END tag FROM items i)"""
                + where
                + " ORDER BY collected DESC,id DESC",
                params,
            )
        )
        by_id = {r["id"]: r for r in rows}
        for row in rows:
            row.update(projects=[], clues=[])
        if rows:
            for link in c.execute(
                "SELECT item,p.* FROM links JOIN projects p USING(slug)"
            ):
                if link["item"] in by_id:
                    by_id[link["item"]]["projects"].append(dict(link))
            for clue in c.execute("SELECT * FROM clues"):
                if clue["item"] in by_id:
                    by_id[clue["item"]]["clues"].append(
                        {**dict(clue), "options": json.loads(clue["options"])}
                    )
        return rows


def library(category="", opened=""):
    with db() as c:
        rows = records(c.execute("SELECT * FROM projects ORDER BY stars DESC, slug"))
        sources = {}
        for r in c.execute(
            "SELECT l.slug,i.url,i.summary FROM links l JOIN items i ON l.item=i.id"
        ):
            sources.setdefault(r["slug"].lower(), []).append(dict(r))
    return [
        dict(r, sources=sources.get(r["slug"].lower(), []))
        for r in rows
        if (not category or r["category"] == category)
        and (opened not in ("0", "1") or str(r["opened"]) == opened)
    ]
