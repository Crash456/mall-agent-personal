import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from agent_service.models.chat import (
    ChatMessage,
    ConversationDetail,
    ConversationSummary,
    OrderPreview,
    ShoppingActivity,
)

shopping_activity_list = TypeAdapter(list[ShoppingActivity])
CONVERSATION_SUMMARY_SQL = """
    SELECT c.id, c.title, c.updated_at,
        (SELECT COUNT(*) FROM messages WHERE conversation_id = c.id) AS message_count,
        COALESCE(
            (SELECT substr(content, 1, 160) FROM messages
             WHERE conversation_id = c.id ORDER BY position DESC LIMIT 1),
            ''
        ) AS last_message
    FROM conversations AS c
"""


class ConversationConflictError(Exception):
    """The conversation changed while an answer was being generated."""


class ConversationRepository:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    position INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    PRIMARY KEY (conversation_id, position)
                );
                CREATE TABLE IF NOT EXISTS message_order_previews (
                    conversation_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    preview TEXT NOT NULL,
                    PRIMARY KEY (conversation_id, position),
                    FOREIGN KEY (conversation_id, position)
                        REFERENCES messages(conversation_id, position)
                );
                CREATE TABLE IF NOT EXISTS message_shopping_activity (
                    conversation_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    activity TEXT NOT NULL,
                    PRIMARY KEY (conversation_id, position),
                    FOREIGN KEY (conversation_id, position)
                        REFERENCES messages(conversation_id, position)
                );
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection

    def list_conversations(self) -> list[ConversationSummary]:
        with self._connect() as connection:
            rows = connection.execute(
                CONVERSATION_SUMMARY_SQL + " ORDER BY c.updated_at DESC, c.id"
            ).fetchall()
        return [ConversationSummary(**dict(row)) for row in rows]

    def get_conversation(self, conversation_id: str) -> ConversationDetail | None:
        with self._connect() as connection:
            connection.execute("BEGIN")
            conversation = connection.execute(
                CONVERSATION_SUMMARY_SQL + " WHERE c.id = ?",
                (conversation_id,),
            ).fetchone()
            if conversation is None:
                return None
            rows = connection.execute(
                """
                SELECT role, content, preview, activity
                FROM messages
                LEFT JOIN message_order_previews USING (conversation_id, position)
                LEFT JOIN message_shopping_activity USING (conversation_id, position)
                WHERE conversation_id = ? ORDER BY position
                """,
                (conversation_id,),
            ).fetchall()
        return ConversationDetail(
            **dict(conversation),
            messages=[
                ChatMessage(
                    role=row["role"],
                    content=row["content"],
                    order_preview=(
                        OrderPreview.model_validate_json(row["preview"]) if row["preview"] else None
                    ),
                    shopping_activity=(
                        shopping_activity_list.validate_json(row["activity"])
                        if row["activity"]
                        else []
                    ),
                )
                for row in rows
            ],
        )

    def save_messages(
        self,
        conversation_id: str | None,
        expected_count: int,
        messages: list[ChatMessage],
    ) -> str:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated_at = datetime.now(UTC).isoformat()
            if conversation_id is None:
                conversation_id = uuid4().hex
                first_question = next(
                    message.content for message in messages if message.role == "user"
                )
                title = " ".join(first_question.split())
                if len(title) > 48:
                    title = title[:47] + "…"
                connection.execute(
                    "INSERT INTO conversations (id, title, updated_at) VALUES (?, ?, ?)",
                    (conversation_id, title, updated_at),
                )
            else:
                current_count = connection.execute(
                    "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()[0]
                if current_count != expected_count:
                    raise ConversationConflictError(conversation_id)
                connection.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?",
                    (updated_at, conversation_id),
                )
            connection.executemany(
                "INSERT INTO messages (conversation_id, position, role, content) VALUES (?, ?, ?, ?)",
                [
                    (conversation_id, position, message.role, message.content)
                    for position, message in enumerate(messages, start=expected_count)
                ],
            )
            connection.executemany(
                "INSERT INTO message_order_previews (conversation_id, position, preview) VALUES (?, ?, ?)",
                [
                    (conversation_id, position, message.order_preview.model_dump_json())
                    for position, message in enumerate(messages, start=expected_count)
                    if message.order_preview is not None
                ],
            )
            connection.executemany(
                "INSERT INTO message_shopping_activity (conversation_id, position, activity) VALUES (?, ?, ?)",
                [
                    (
                        conversation_id,
                        position,
                        shopping_activity_list.dump_json(message.shopping_activity).decode(),
                    )
                    for position, message in enumerate(messages, start=expected_count)
                    if message.shopping_activity
                ],
            )
        return conversation_id


@lru_cache
def get_conversation_repository(database_path: Path) -> ConversationRepository:
    return ConversationRepository(database_path)
