"""SQLite 存储：只保存已发的卡（以及老师编辑中的草稿）。

版本约定：每张卡用 slug 标识；
  * status='draft'  老师编辑中的新稿，退回修改不影响学生；
  * status='published' 已发版本，学生页始终读取最新已发版本；
  再次发卡会把旧的 published 行置为 superseded，历史保留可追溯。

并发约定（两个老师页同时改同一张卡）：
  * 每张卡维护一个单调递增的 revision（同 slug 跨草稿/已发版本持续递增，
    永不复用），每次保存草稿都会 +1；
  * 核查写回报告、发卡都必须携带提交时拿到的 base_revision，
    用条件 UPDATE / 事务内复核保证原子性；若期间已有更新的草稿保存，
    旧请求返回 stale（409）：新稿、已发卡都保留，旧报告不挂到新稿上。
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
    revision      INTEGER NOT NULL DEFAULT 1,
    status        TEXT NOT NULL CHECK (status IN ('draft','published','superseded')),
    title         TEXT NOT NULL,
    content_json  TEXT NOT NULL,
    report_json   TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE (slug, status, version)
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
            # 老库平滑升级：补上 revision 列（旧数据统一记为修订 1）
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(cards)")}
            if "revision" not in cols:
                conn.execute("ALTER TABLE cards ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")

    def _next_revision(self, conn: sqlite3.Connection, slug: str) -> int:
        """同 slug 的下一个修订号：跨草稿与已发版本持续递增、不复用。"""
        row = conn.execute(
            "SELECT COALESCE(MAX(revision), 0) + 1 AS r FROM cards WHERE slug=?",
            (slug,),
        ).fetchone()
        return int(row["r"])

    # ------------------------------------------------------------------ #
    def save_draft(self, slug: str, content: dict, report: dict | None = None) -> dict:
        """保存/覆盖草稿。结构必须先通过 validate_card。

        每次保存都把 revision +1，并清掉旧核查报告（report 仅允许由
        attach_report_if_current 按修订号写回，保存路径不接受报告），
        保证「保存即产生新修订，旧报告失效」。
        """
        content = validate_card(content)
        conn = self._connect()
        conn.isolation_level = None  # autocommit：事务边界显式控制
        try:
            # IMMEDIATE 立即加写锁，把并发保存串行化，避免两个延迟事务
            # 交叉提交时互删对方刚写入的草稿行
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id FROM cards WHERE slug=? AND status='draft'", (slug,)
            ).fetchone()
            payload = json.dumps(content, ensure_ascii=False)
            report_payload = json.dumps(report, ensure_ascii=False) if report else None
            revision = self._next_revision(conn, slug)
            if row:
                conn.execute(
                    "UPDATE cards SET title=?, content_json=?, report_json=?, "
                    "revision=?, created_at=? WHERE id=?",
                    (content["title"], payload, report_payload, revision,
                     _now(), row["id"]),
                )
                card_id = row["id"]
            else:
                # 草稿 version 跟随当前最新已发卡：未发卡时为 1；发卡后返工
                # 为最新已发版本号（draft 至多一条，不与其他 draft 撞约束）。
                # version 只在真正发卡时递增；并发单调由 revision 保证。
                row_pub = conn.execute(
                    "SELECT MAX(version) AS v FROM cards "
                    "WHERE slug=? AND status IN ('published','superseded')",
                    (slug,),
                ).fetchone()
                version = int(row_pub["v"]) if row_pub["v"] is not None else 1
                cur = conn.execute(
                    "INSERT INTO cards (slug, version, revision, status, title, "
                    "content_json, report_json, created_at) "
                    "VALUES (?, ?, ?, 'draft', ?, ?, ?, ?)",
                    (slug, version, revision, content["title"], payload,
                     report_payload, _now()),
                )
                card_id = cur.lastrowid
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return self.get_card_by_id(card_id)

    def attach_report_if_current(
        self, slug: str, expected_revision: int, report: dict
    ) -> dict | None:
        """仅当草稿仍停在 expected_revision 时，把核查报告写回该草稿。

        条件 UPDATE 是单条原子语句：另一页在核查期间保存了新稿，
        revision 已前进，本语句影响 0 行 => 返回 None，调用方按 409 处理。
        不触碰 content_json，旧报告永远不会挂到新稿上。
        """
        report_payload = json.dumps(report, ensure_ascii=False)
        conn = self._connect()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE cards SET report_json=?, created_at=? "
                "WHERE slug=? AND status='draft' AND revision=?",
                (report_payload, _now(), slug, expected_revision),
            )
            if cur.rowcount == 0:
                conn.execute("COMMIT")
                return None
            row = conn.execute(
                "SELECT id FROM cards WHERE slug=? AND status='draft' AND revision=?",
                (slug, expected_revision),
            ).fetchone()
            card_id = row["id"]
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return self.get_card_by_id(card_id)

    def publish_if_current(
        self, slug: str, expected_revision: int, content: dict, report: dict
    ) -> tuple[str, dict | None]:
        """按修订号发卡：只发本次核查（expected_revision）通过的稿。

        在单个 IMMEDIATE 事务里复核草稿修订号后再切换 published，
        核查期间有新稿保存则返回 ("stale", None)，已发卡与新草稿原样保留。
        """
        content = validate_card(content)
        if not report.get("ok"):
            raise CardError(["核查未通过，不能发卡"])
        conn = self._connect()
        conn.isolation_level = None  # autocommit：事务边界由下面显式控制
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM cards WHERE slug=? AND status='draft'", (slug,)
            ).fetchone()
            if row is None or row["revision"] != expected_revision:
                conn.execute("ROLLBACK")
                return "stale", None
            # 双保险：落库内容必须就是本次核查通过的提交
            if json.loads(row["content_json"]) != content:
                conn.execute("ROLLBACK")
                return "stale", None
            conn.execute(
                "UPDATE cards SET status='superseded' "
                "WHERE slug=? AND status='published'",
                (slug,),
            )
            # revision 先取号再删草稿，保证修订号跨发卡单调、不复用
            revision = self._next_revision(conn, slug)
            # version 是「已发卡版本号」：首次发卡沿用草稿的 v1；
            # 之后按已发过的卡（published/superseded）计数 +1
            published_count = conn.execute(
                "SELECT COUNT(*) AS n FROM cards "
                "WHERE slug=? AND status IN ('published','superseded')",
                (slug,),
            ).fetchone()["n"]
            version = int(row["version"]) if published_count == 0 else int(published_count) + 1
            # 先删草稿再插入，避免 (slug, version) 唯一约束撞车
            conn.execute(
                "DELETE FROM cards WHERE slug=? AND status='draft'", (slug,)
            )
            cur = conn.execute(
                "INSERT INTO cards (slug, version, revision, status, title, "
                "content_json, report_json, created_at) "
                "VALUES (?, ?, ?, 'published', ?, ?, ?, ?)",
                (
                    slug,
                    version,
                    revision,
                    content["title"],
                    json.dumps(content, ensure_ascii=False),
                    json.dumps(report, ensure_ascii=False),
                    _now(),
                ),
            )
            conn.execute("COMMIT")
            card_id = cur.lastrowid
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return "published", self.get_card_by_id(card_id)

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
            "revision": row["revision"],
            "status": row["status"],
            "title": row["title"],
            "content": json.loads(row["content_json"]),
            "report": json.loads(row["report_json"]) if row["report_json"] else None,
            "created_at": row["created_at"],
        }
