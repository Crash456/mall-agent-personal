import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from agent_service.models.chat import (
    ChatMessage,
    ConversationDetail,
    ConversationSummary,
    OrderPreview,
    ShoppingActivity,
)
from agent_service.models.purchase_spec import (
    PurchaseSpec,
    PurchaseSpecPatch,
    PurchaseSpecSnapshot,
    PurchaseSpecVersion,
    PurchaseTaskDetail,
    PurchaseTaskSummary,
    apply_spec_patch,
)
from agent_service.models.recommendation import PreparedRecommendation, RecommendationPlan

DEFAULT_USER_ID = "local_user"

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


class PurchaseTaskConflictError(Exception):
    """Another conversation updated this purchase task."""


@dataclass(frozen=True)
class SavedTurn:
    conversation_id: str
    position: int
    message: str
    turn_id: UUID
    purchase_spec: PurchaseSpecSnapshot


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
                CREATE TABLE IF NOT EXISTS conversation_users (
                    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),
                    user_id TEXT NOT NULL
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
                CREATE TABLE IF NOT EXISTS purchase_tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    current_version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS purchase_spec_versions (
                    purchase_task_id TEXT NOT NULL REFERENCES purchase_tasks(id),
                    version INTEGER NOT NULL,
                    spec TEXT NOT NULL,
                    source_conversation_id TEXT NOT NULL,
                    source_message_position INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (purchase_task_id, version),
                    FOREIGN KEY (source_conversation_id, source_message_position)
                        REFERENCES messages(conversation_id, position)
                );
                CREATE TABLE IF NOT EXISTS message_purchase_specs (
                    conversation_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    turn_id TEXT NOT NULL UNIQUE,
                    snapshot TEXT NOT NULL,
                    PRIMARY KEY (conversation_id, position),
                    FOREIGN KEY (conversation_id, position)
                        REFERENCES messages(conversation_id, position)
                );
                CREATE TABLE IF NOT EXISTS recommendation_plans (
                    plan_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    purchase_task_id TEXT NOT NULL REFERENCES purchase_tasks(id),
                    updated_at TEXT NOT NULL,
                    plan TEXT NOT NULL,
                    UNIQUE (conversation_id, purchase_task_id)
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
                SELECT role, content, preview, activity, turn_id, snapshot
                FROM messages
                LEFT JOIN message_order_previews USING (conversation_id, position)
                LEFT JOIN message_shopping_activity USING (conversation_id, position)
                LEFT JOIN message_purchase_specs USING (conversation_id, position)
                WHERE conversation_id = ? ORDER BY position
                """,
                (conversation_id,),
            ).fetchall()
            user = connection.execute(
                "SELECT user_id FROM conversation_users WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            plans = connection.execute(
                """SELECT plan FROM recommendation_plans WHERE conversation_id = ?
                   ORDER BY updated_at DESC""",
                (conversation_id,),
            ).fetchall()
        return ConversationDetail(
            **dict(conversation),
            user_id=user["user_id"] if user else DEFAULT_USER_ID,
            recommendation_plans=[
                RecommendationPlan.model_validate_json(row["plan"]) for row in plans
            ],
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
                    turn_id=row["turn_id"],
                    purchase_spec=(
                        PurchaseSpecSnapshot.model_validate_json(row["snapshot"])
                        if row["snapshot"]
                        else None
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
        plan: RecommendationPlan | None = None,
    ) -> str:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = datetime.now(UTC).isoformat()
            if plan is not None and plan.status == "completed":
                self._require_current_plan_spec(connection, plan)
            conversation_id = self._append_messages(
                connection,
                conversation_id,
                expected_count,
                messages,
                now,
            )
            if plan is not None:
                self._write_plan(connection, plan, now)
            return conversation_id

    @staticmethod
    def _append_messages(
        connection: sqlite3.Connection,
        conversation_id: str | None,
        expected_count: int,
        messages: list[ChatMessage],
        updated_at: str,
        new_conversation_id: str | None = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> str:
        if conversation_id is None:
            conversation_id = new_conversation_id or uuid4().hex
            first_question = next(message.content for message in messages if message.role == "user")
            title = " ".join(first_question.split())
            if len(title) > 48:
                title = title[:47] + "…"
            connection.execute(
                "INSERT INTO conversations (id, title, updated_at) VALUES (?, ?, ?)",
                (conversation_id, title, updated_at),
            )
            connection.execute(
                "INSERT INTO conversation_users (conversation_id, user_id) VALUES (?, ?)",
                (conversation_id, user_id),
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

    def list_purchase_tasks(self) -> list[PurchaseTaskSummary]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM purchase_tasks ORDER BY updated_at DESC, id"
            ).fetchall()
        return [PurchaseTaskSummary(**dict(row)) for row in rows]

    def get_purchase_task(self, task_id: str) -> PurchaseTaskDetail | None:
        with self._connect() as connection:
            connection.execute("BEGIN")
            task = connection.execute(
                "SELECT * FROM purchase_tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if task is None:
                return None
            versions = connection.execute(
                """
                SELECT version, spec, source_conversation_id, source_message_position, created_at
                FROM purchase_spec_versions WHERE purchase_task_id = ? ORDER BY version DESC
                """,
                (task_id,),
            ).fetchall()
        return PurchaseTaskDetail(
            **dict(task),
            versions=[
                PurchaseSpecVersion(
                    **{**dict(row), "spec": PurchaseSpec.model_validate_json(row["spec"])}
                )
                for row in versions
            ],
        )

    @staticmethod
    def _find_turn(connection: sqlite3.Connection, turn_id: UUID) -> SavedTurn | None:
        row = connection.execute(
            """
            SELECT conversation_id, position, content, snapshot FROM message_purchase_specs
            JOIN messages USING (conversation_id, position) WHERE turn_id = ?
            """,
            (turn_id.hex,),
        ).fetchone()
        if row is None:
            return None
        return SavedTurn(
            row["conversation_id"],
            row["position"],
            row["content"],
            turn_id,
            PurchaseSpecSnapshot.model_validate_json(row["snapshot"]),
        )

    def find_turn(self, turn_id: UUID) -> SavedTurn | None:
        with self._connect() as connection:
            return self._find_turn(connection, turn_id)

    def save_spec_turn(
        self,
        conversation_id: str | None,
        history: list[ChatMessage],
        message: str,
        turn_id: UUID,
        previous: PurchaseSpecSnapshot,
        extracted: PurchaseSpecPatch | PurchaseSpec,
        recommendation: PreparedRecommendation | None = None,
        new_conversation_id: str | None = None,
        user_id: str = DEFAULT_USER_ID,
        closed_plan: RecommendationPlan | None = None,
    ) -> SavedTurn:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._find_turn(connection, turn_id):
                raise ConversationConflictError(conversation_id)

            now = datetime.now(UTC).isoformat()
            position = len(history)
            conversation_id = self._append_messages(
                connection,
                conversation_id,
                position if conversation_id else 0,
                [ChatMessage(role="user", content=message)]
                if conversation_id
                else [
                    *history,
                    ChatMessage(role="user", content=message),
                ],
                now,
                new_conversation_id,
                user_id,
            )
            spec = (
                apply_spec_patch(previous.spec, extracted, f"{conversation_id}:{position}")
                if isinstance(extracted, PurchaseSpecPatch)
                else extracted
            )
            task_id = previous.purchase_task_id
            version = previous.version
            changed = spec != previous.spec
            if task_id:
                current = connection.execute(
                    "SELECT current_version FROM purchase_tasks WHERE id = ?", (task_id,)
                ).fetchone()
                if current is None or current["current_version"] != version:
                    raise PurchaseTaskConflictError(task_id)
                if changed:
                    assert version is not None
                    version += 1
                    connection.execute(
                        "UPDATE purchase_tasks SET current_version = ?, updated_at = ? WHERE id = ?",
                        (version, now, task_id),
                    )
            elif changed or recommendation:
                changed = True
                task_id = uuid4().hex
                version = 1
                title = " ".join(message.split())[:48]
                connection.execute(
                    """
                    INSERT INTO purchase_tasks (id, title, current_version, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (task_id, title, version, now),
                )

            if changed:
                connection.execute(
                    """
                    INSERT INTO purchase_spec_versions (
                        purchase_task_id, version, spec, source_conversation_id,
                        source_message_position, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (task_id, version, spec.model_dump_json(), conversation_id, position, now),
                )
            snapshot = PurchaseSpecSnapshot(purchase_task_id=task_id, version=version, spec=spec)
            connection.execute(
                """
                INSERT INTO message_purchase_specs (conversation_id, position, turn_id, snapshot)
                VALUES (?, ?, ?, ?)
                """,
                (conversation_id, position, turn_id.hex, snapshot.model_dump_json()),
            )
            if recommendation:
                self._write_plan(connection, recommendation.bind_snapshot(snapshot), now)
            if closed_plan:
                self._write_plan(connection, closed_plan, now)
            return SavedTurn(conversation_id, position, message, turn_id, snapshot)

    @staticmethod
    def _write_plan(connection: sqlite3.Connection, plan: RecommendationPlan, now: str) -> None:
        connection.execute(
            """
            INSERT INTO recommendation_plans
                (plan_id, conversation_id, purchase_task_id, updated_at, plan)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(plan_id) DO UPDATE SET updated_at = excluded.updated_at, plan = excluded.plan
            """,
            (
                plan.plan_id,
                plan.session_id,
                plan.spec.purchase_task_id,
                now,
                plan.model_dump_json(),
            ),
        )

    def save_search_progress(self, turn: SavedTurn, plan: RecommendationPlan) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
                (turn.conversation_id,),
            ).fetchone()[0]
            if count != turn.position + 1:
                raise ConversationConflictError(turn.conversation_id)
            self._require_current_plan_spec(connection, plan)
            saved_plan = connection.execute(
                "SELECT plan FROM recommendation_plans WHERE plan_id = ?", (plan.plan_id,)
            ).fetchone()
            if saved_plan and any(
                step.action == "search_products" and step.turn_id == str(turn.turn_id)
                for step in RecommendationPlan.model_validate_json(saved_plan["plan"]).steps
            ):
                raise ConversationConflictError(turn.conversation_id)
            self._write_plan(connection, plan, datetime.now(UTC).isoformat())

    @staticmethod
    def _require_current_plan_spec(connection: sqlite3.Connection, plan: RecommendationPlan) -> None:
        task_id = plan.spec.purchase_task_id
        row = connection.execute(
            "SELECT current_version FROM purchase_tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if not row or row["current_version"] != plan.spec.version:
            raise PurchaseTaskConflictError(task_id)


@lru_cache
def get_conversation_repository(database_path: Path) -> ConversationRepository:
    return ConversationRepository(database_path)
