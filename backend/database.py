import sqlite3
import os
import json
from typing import Dict, Any, List, Optional

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "helpdesk.db")


class Database:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._init_db()

    def get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                category TEXT NOT NULL,
                priority TEXT NOT NULL,
                summary TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                idempotency_key TEXT UNIQUE
            )
            """)

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                user_id TEXT NOT NULL,
                user_name TEXT NOT NULL,
                department TEXT NOT NULL,
                original_message TEXT NOT NULL,
                redacted_message TEXT NOT NULL,
                was_redacted INTEGER NOT NULL,
                redaction_types TEXT NOT NULL,
                category TEXT NOT NULL,
                priority TEXT NOT NULL,
                outcome TEXT NOT NULL,
                article_id TEXT,
                ticket_id TEXT,
                explanation TEXT NOT NULL,
                answer TEXT NOT NULL,
                provider_used TEXT NOT NULL,
                human_override TEXT
            )
            """)
            conn.commit()

    def insert_ticket(self, ticket: Dict[str, Any], idempotency_key: str):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR IGNORE INTO tickets
            (ticket_id, user_id, category, priority, summary, status, created_at, idempotency_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ticket["ticket_id"],
                ticket["user_id"],
                ticket["category"],
                ticket["priority"],
                ticket["summary"],
                ticket["status"],
                ticket["created_at"],
                idempotency_key
            ))
            conn.commit()

    def get_ticket_by_idempotency_key(self, idempotency_key: str) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tickets WHERE idempotency_key = ?", (idempotency_key,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_tickets_by_user(self, user_id: str) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tickets WHERE user_id = ?", (user_id,))
            return [dict(r) for r in cursor.fetchall()]

    def get_all_tickets(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tickets")
            return [dict(r) for r in cursor.fetchall()]

    def insert_conversation(self, conv: Dict[str, Any]):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO conversations
            (id, timestamp, user_id, user_name, department, original_message, redacted_message,
             was_redacted, redaction_types, category, priority, outcome, article_id, ticket_id,
             explanation, answer, provider_used, human_override)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                conv["id"],
                conv["timestamp"],
                conv["user_id"],
                conv["user_name"],
                conv["department"],
                conv["original_message"],
                conv["redacted_message"],
                1 if conv["was_redacted"] else 0,
                json.dumps(conv.get("redaction_types", [])),
                conv["category"],
                conv["priority"],
                conv["outcome"],
                conv.get("article_id"),
                conv.get("ticket_id"),
                conv["explanation"],
                conv["answer"],
                conv["provider_used"],
                json.dumps(conv.get("human_override")) if conv.get("human_override") else None
            ))
            conn.commit()

    def update_conversation_override(
        self,
        conv_id: str,
        category: Optional[str],
        priority: Optional[str],
        outcome: Optional[str],
        override_data: Dict[str, Any]
    ):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE conversations
            SET category = COALESCE(?, category),
                priority = COALESCE(?, priority),
                outcome = COALESCE(?, outcome),
                human_override = ?
            WHERE id = ?
            """, (category, priority, outcome, json.dumps(override_data), conv_id))
            conn.commit()

    def get_all_conversations(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM conversations ORDER BY timestamp DESC")
            rows = cursor.fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["was_redacted"] = bool(d["was_redacted"])
                d["redaction_types"] = json.loads(d["redaction_types"]) if d["redaction_types"] else []
                d["human_override"] = json.loads(d["human_override"]) if d.get("human_override") else None
                result.append(d)
            return result


db = Database()
