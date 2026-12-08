"""SQLite 存储：只保存已发的卡（以及老师编辑中的草稿）。

版本约定：每张卡用 slug 标识；
  * status='draft'  老师编辑中的新稿，退回修改不影响学生；
  * status='published' 已发版本，学生页始终读取最新已发版本；
  再次发卡会把旧的 published 行置为 superseded，历史保留可追溯。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .engine import CardError, validate_card

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    slug          TEXT NOT NULL,
    version       INTEGER NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('draft','published','superseded')),
    title         TEXT NOT NULL,
    content_json  TEXT NOT NULL,
    report_json   TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE (slug, version)
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ #
    def save_draft(self, slug: str, content: dict, report: dict | None = None) -> dict:
        """保存/覆盖草稿。结构必须先通过 validate_card。"""
        content = validate_card(content)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM cards WHERE slug=? AND status='draft'", (slug,)
            ).fetchone()
            payload = json.dumps(content, ensure_ascii=False)
            report_payload = json.dumps(report, ensure_ascii=False) if report else None
            if row:
                conn.execute(
                    "UPDATE cards SET title=?, content_json=?, report_json=?, created_at=? "
                    "WHERE id=?",
                    (content["title"], payload, report_payload, _now(), row["id"]),
                )
                card_id = row["id"]
                version = conn.execute(
                    "SELECT version FROM cards WHERE id=?", (card_id,)
                ).fetchone()["version"]
            else:
                version = (
                    conn.execute(
                        "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM cards WHERE slug=?",
                        (slug,),
                    ).fetchone()["v"]
                )
                cur = conn.execute(
                    "INSERT INTO cards (slug, version, status, title, content_json, "
                    "report_json, created_at) VALUES (?,?,'draft',?,?,?,?)",
                    (slug, version, content["title"], payload, report_payload, _now()),
                )
                card_id = cur.lastrowid
        return self.get_card_by_id(card_id)

    def publish(self, slug: str, content: dict, report: dict) -> dict:
        """新稿通过核查后发卡：旧已发版本作废，写入新已发版本。"""
        content = validate_card(content)
        if not report.get("ok"):
            raise CardError(["核查未通过，不能发卡"])
        with self._connect() as conn:
            conn.execute(
                "UPDATE cards SET status='superseded' "
                "WHERE slug=? AND status='published'",
                (slug,),
            )
            # 草稿若存在，先删（它的内容由本次 published 行承载）
            conn.execute(
                "DELETE FROM cards WHERE slug=? AND status='draft'", (slug,)
            )
            version = (
                conn.execute(
                    "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM cards WHERE slug=?",
                    (slug,),
                ).fetchone()["v"]
            )
            cur = conn.execute(
                "INSERT INTO cards (slug, version, status, title, content_json, "
                "report_json, created_at) VALUES (?,?,'published',?,?,?,?)",
                (
                    slug,
                    version,
                    content["title"],
                    json.dumps(content, ensure_ascii=False),
                    json.dumps(report, ensure_ascii=False),
                    _now(),
                ),
            )
            card_id = cur.lastrowid
        return self.get_card_by_id(card_id)

    def get_draft(self, slug: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM cards WHERE slug=? AND status='draft'", (slug,)
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def get_published(self, slug: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM cards WHERE slug=? AND status='published' "
                "ORDER BY version DESC LIMIT 1",
                (slug,),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def get_card_by_id(self, card_id: int) -> dict:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
        if not row:
            raise KeyError(card_id)
        return self._row_to_dict(row)

    def list_cards(self) -> list[dict]:
        """汇总每张卡的草稿与已发版本，供首页展示。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cards ORDER BY slug, version DESC"
            ).fetchall()
        grouped: dict[str, dict] = {}
        for row in rows:
            item = grouped.setdefault(
                row["slug"],
                {"slug": row["slug"], "draft": None, "published": None,
                 "published_versions": 0},
            )
            d = self._row_to_dict(row)
            if row["status"] == "draft":
                item["draft"] = d
            elif row["status"] == "published":
                item["published_versions"] += 1
                if item["published"] is None:
                    item["published"] = d
        return sorted(grouped.values(), key=lambda x: x["slug"])

    def seed_if_empty(self, slug: str, content: dict) -> None:
        """首次启动写入样卡草稿（不自动发卡，需老师核查后发布）。"""
        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) AS n FROM cards").fetchone()["n"]
        if count == 0:
            self.save_draft(slug, content, report=None)

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "slug": row["slug"],
            "version": row["version"],
            "status": row["status"],
            "title": row["title"],
            "content": json.loads(row["content_json"]),
            "report": json.loads(row["report_json"]) if row["report_json"] else None,
            "created_at": row["created_at"],
        }
