from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryStore:
    def __init__(self) -> None:
        self.path = os.getenv("MEMORY_DB_PATH", "/data/twin-turbo/memory.sqlite3")
        self.max_chars = int(os.getenv("MEMORY_MAX_CONTEXT_CHARS", "4000"))
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._has_fts = False
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_items (
                    key TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_namespace ON memory_items(namespace)"
            )
            self._connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_kind ON memory_items(kind)"
            )
            try:
                self._connection.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
                    USING fts5(key UNINDEXED, namespace UNINDEXED, kind, content, tags)
                    """
                )
                self._has_fts = True
            except sqlite3.OperationalError:
                self._has_fts = False
            self._connection.commit()

    def put(
        self,
        key: str,
        namespace: str,
        kind: str,
        content: str,
        tags: List[str],
        metadata: Dict[str, Any],
    ) -> Dict[str, Any]:
        now = _utc_now()
        tags_json = json.dumps(tags)
        metadata_json = json.dumps(metadata)
        with self._lock:
            existing = self._connection.execute(
                "SELECT created_at FROM memory_items WHERE key = ?",
                (key,),
            ).fetchone()
            created_at = existing["created_at"] if existing else now
            self._connection.execute(
                """
                INSERT INTO memory_items (
                    key, namespace, kind, content, tags_json, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    namespace = excluded.namespace,
                    kind = excluded.kind,
                    content = excluded.content,
                    tags_json = excluded.tags_json,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                (key, namespace, kind, content, tags_json, metadata_json, created_at, now),
            )
            if self._has_fts:
                self._connection.execute("DELETE FROM memory_fts WHERE key = ?", (key,))
                self._connection.execute(
                    """
                    INSERT INTO memory_fts (key, namespace, kind, content, tags)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (key, namespace, kind, content, " ".join(tags)),
                )
            self._connection.commit()
            return self.get(key) or {}

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM memory_items WHERE key = ?",
                (key,),
            ).fetchone()
        return self._row_to_record(row) if row else None

    def delete(self, key: str) -> bool:
        with self._lock:
            cursor = self._connection.execute("DELETE FROM memory_items WHERE key = ?", (key,))
            if self._has_fts:
                self._connection.execute("DELETE FROM memory_fts WHERE key = ?", (key,))
            self._connection.commit()
            return cursor.rowcount > 0

    def search(
        self,
        query: Optional[str],
        namespace: Optional[str],
        kind: Optional[str],
        limit: int,
    ) -> List[Dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            if query and self._has_fts:
                try:
                    rows = self._search_fts(query, namespace, kind, limit)
                except sqlite3.OperationalError:
                    rows = self._search_basic(query, namespace, kind, limit)
            else:
                rows = self._search_basic(query, namespace, kind, limit)
        return [self._row_to_record(row) for row in rows]

    def context_block(
        self,
        query: Optional[str],
        namespace: Optional[str],
        limit: int,
    ) -> Dict[str, Any]:
        items = self.search(query=query, namespace=namespace, kind=None, limit=limit)
        lines = []
        used = []
        remaining = self.max_chars
        for item in items:
            line = "[{kind}:{key}] {content}".format(
                kind=item["kind"],
                key=item["key"],
                content=item["content"].strip(),
            )
            if not line:
                continue
            if len(line) > remaining:
                continue
            lines.append(line)
            used.append(item["key"])
            remaining -= len(line) + 1
        if not lines:
            return {"text": "", "keys": []}
        return {
            "text": (
                "Relevant cached memory follows. Use it only when it helps satisfy "
                "the current request; do not quote it unless the user asks.\n"
                + "\n".join(lines)
            ),
            "keys": used,
        }

    def _search_fts(
        self,
        query: str,
        namespace: Optional[str],
        kind: Optional[str],
        limit: int,
    ) -> List[sqlite3.Row]:
        terms = " OR ".join('"{}"'.format(part) for part in re.findall(r"[A-Za-z0-9_]+", query))
        if not terms:
            return self._search_basic(None, namespace, kind, limit)
        filters = []
        params: List[Any] = [terms]
        if namespace:
            filters.append("memory_items.namespace = ?")
            params.append(namespace)
        if kind:
            filters.append("memory_items.kind = ?")
            params.append(kind)
        where = " AND " + " AND ".join(filters) if filters else ""
        params.append(limit)
        return self._connection.execute(
            """
            SELECT memory_items.*
            FROM memory_fts
            JOIN memory_items ON memory_items.key = memory_fts.key
            WHERE memory_fts MATCH ?
            {where}
            ORDER BY bm25(memory_fts), memory_items.updated_at DESC
            LIMIT ?
            """.format(where=where),
            params,
        ).fetchall()

    def _search_basic(
        self,
        query: Optional[str],
        namespace: Optional[str],
        kind: Optional[str],
        limit: int,
    ) -> List[sqlite3.Row]:
        filters = []
        params: List[Any] = []
        if query:
            filters.append("(content LIKE ? OR key LIKE ? OR tags_json LIKE ?)")
            like = "%{}%".format(query)
            params.extend([like, like, like])
        if namespace:
            filters.append("namespace = ?")
            params.append(namespace)
        if kind:
            filters.append("kind = ?")
            params.append(kind)
        where = "WHERE " + " AND ".join(filters) if filters else ""
        params.append(limit)
        return self._connection.execute(
            """
            SELECT *
            FROM memory_items
            {where}
            ORDER BY updated_at DESC
            LIMIT ?
            """.format(where=where),
            params,
        ).fetchall()

    def _row_to_record(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "key": row["key"],
            "namespace": row["namespace"],
            "kind": row["kind"],
            "content": row["content"],
            "tags": json.loads(row["tags_json"]),
            "metadata": json.loads(row["metadata_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
