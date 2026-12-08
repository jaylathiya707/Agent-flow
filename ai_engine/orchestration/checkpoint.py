"""Thread-safe LangGraph checkpointer backed by SQLAlchemy session_factory."""

import base64
from collections.abc import Callable, Iterator, Sequence
import json
import threading
from typing import Any
import uuid

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ai_engine.orchestration.secret_crypto import (
    WorkflowSecretIntegrityError,
    decrypt_secret_bytes,
    derive_aes256_key,
    encrypt_secret_bytes,
)

_ENCRYPTED_TYPE_MARKER = "enc_v1"


class SQLAlchemyCheckpointSaver(BaseCheckpointSaver):
    """Persists AES-256-GCM encrypted LangGraph checkpoints via SQLAlchemy session_factory."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        checkpoint_model: type[Any],
        *,
        encryption_key: str | None = None,
    ) -> None:
        super().__init__()
        # Fail closed if workflow encryption key is missing or invalid
        derive_aes256_key(encryption_key)
        self._session_factory = session_factory
        self._model = checkpoint_model
        self._encryption_key = encryption_key
        self._lock = threading.RLock()

    @staticmethod
    def _encode_typed(value: tuple[str, bytes]) -> tuple[str, str]:
        type_str, payload = value
        return type_str, base64.b64encode(payload).decode("ascii")

    @staticmethod
    def _decode_typed(type_str: str, payload_b64: str) -> tuple[str, bytes]:
        return type_str, base64.b64decode(payload_b64.encode("ascii"))

    def _encrypt_typed(self, value: tuple[str, bytes], *, aad: str) -> tuple[str, str]:
        type_str, payload = value
        frame = json.dumps(
            {"t": type_str, "p": base64.b64encode(payload).decode("ascii")},
            separators=(",", ":"),
        ).encode("utf-8")
        envelope = encrypt_secret_bytes(
            frame,
            encryption_key=self._encryption_key,
            aad=aad,
        )
        return _ENCRYPTED_TYPE_MARKER, envelope

    def _decrypt_typed(
        self,
        marker: str,
        envelope: str,
        *,
        aad: str,
    ) -> tuple[str, bytes]:
        if marker != _ENCRYPTED_TYPE_MARKER:
            raise WorkflowSecretIntegrityError(
                "Unencrypted or unsupported LangGraph checkpoint format rejected."
            )
        plaintext = decrypt_secret_bytes(
            envelope,
            encryption_key=self._encryption_key,
            aad=aad,
        )
        try:
            frame = json.loads(plaintext.decode("utf-8"))
            type_str = str(frame["t"])
            payload = base64.b64decode(str(frame["p"]).encode("ascii"))
            return type_str, payload
        except (KeyError, TypeError, ValueError, UnicodeDecodeError) as exc:
            raise WorkflowSecretIntegrityError(
                "Corrupted encrypted LangGraph checkpoint frame."
            ) from exc

    @staticmethod
    def _aad(thread_id: str, checkpoint_ns: str, checkpoint_id: str, purpose: str) -> str:
        return f"cp:{thread_id}:{checkpoint_ns}:{checkpoint_id}:{purpose}"

    def _row_to_tuple(self, row: Any) -> CheckpointTuple:
        cp_aad = self._aad(row.thread_id, row.checkpoint_ns, row.checkpoint_id, "checkpoint")
        meta_aad = self._aad(row.thread_id, row.checkpoint_ns, row.checkpoint_id, "metadata")
        checkpoint = self.serde.loads_typed(
            self._decrypt_typed(row.checkpoint_type, row.checkpoint_b64, aad=cp_aad)
        )
        metadata = self.serde.loads_typed(
            self._decrypt_typed(row.metadata_type, row.metadata_b64, aad=meta_aad)
        )
        config: RunnableConfig = {
            "configurable": {
                "thread_id": row.thread_id,
                "checkpoint_ns": row.checkpoint_ns,
                "checkpoint_id": row.checkpoint_id,
            }
        }
        parent_config: RunnableConfig | None = (
            {
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
            if row.parent_checkpoint_id
            else None
        )
        pending_writes = []
        for item in (row.writes_json or []):
            w_aad = self._aad(
                row.thread_id,
                row.checkpoint_ns,
                row.checkpoint_id,
                f"write:{item['task_id']}:{item['idx']}:{item['channel']}",
            )
            pending_writes.append(
                (
                    item["task_id"],
                    item["channel"],
                    self.serde.loads_typed(
                        self._decrypt_typed(item["value_type"], item["value_b64"], aad=w_aad)
                    ),
                )
            )
        return CheckpointTuple(
            config=config,
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=pending_writes,
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = configurable.get("checkpoint_id")

        with self._lock, self._session_factory() as db:
            stmt = select(self._model).where(
                self._model.thread_id == thread_id,
                self._model.checkpoint_ns == checkpoint_ns,
            )
            if checkpoint_id:
                stmt = stmt.where(self._model.checkpoint_id == str(checkpoint_id))
            else:
                stmt = stmt.order_by(
                    self._model.created_at.desc(),
                    self._model.checkpoint_id.desc(),
                )

            row = db.scalars(stmt.limit(1)).first()
            if row is None:
                return None
            return self._row_to_tuple(row)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        with self._lock, self._session_factory() as db:
            stmt = select(self._model)
            if config is not None:
                configurable = config.get("configurable", {})
                if "thread_id" in configurable:
                    stmt = stmt.where(self._model.thread_id == str(configurable["thread_id"]))
                if "checkpoint_ns" in configurable:
                    stmt = stmt.where(
                        self._model.checkpoint_ns == str(configurable["checkpoint_ns"])
                    )
            if before is not None:
                before_id = before.get("configurable", {}).get("checkpoint_id")
                if before_id:
                    stmt = stmt.where(self._model.checkpoint_id < str(before_id))

            stmt = stmt.order_by(
                self._model.created_at.desc(),
                self._model.checkpoint_id.desc(),
            )
            if limit is not None:
                stmt = stmt.limit(limit)

            rows = list(db.scalars(stmt).all())
            tuples = [self._row_to_tuple(row) for row in rows]

        for tup in tuples:
            if filter and not all(tup.metadata.get(k) == v for k, v in filter.items()):
                continue
            yield tup

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        parent_id = configurable.get("checkpoint_id")
        checkpoint_id = str(checkpoint["id"])

        cp_type, cp_b64 = self._encrypt_typed(
            self.serde.dumps_typed(checkpoint),
            aad=self._aad(thread_id, checkpoint_ns, checkpoint_id, "checkpoint"),
        )
        meta_type, meta_b64 = self._encrypt_typed(
            self.serde.dumps_typed(metadata),
            aad=self._aad(thread_id, checkpoint_ns, checkpoint_id, "metadata"),
        )

        with self._lock, self._session_factory() as db:
            existing = db.scalars(
                select(self._model).where(
                    self._model.thread_id == thread_id,
                    self._model.checkpoint_ns == checkpoint_ns,
                    self._model.checkpoint_id == checkpoint_id,
                )
            ).first()

            if existing is None:
                row = self._model(
                    workflow_id=uuid.UUID(thread_id),
                    thread_id=thread_id,
                    checkpoint_ns=checkpoint_ns,
                    checkpoint_id=checkpoint_id,
                    parent_checkpoint_id=str(parent_id) if parent_id else None,
                    checkpoint_type=cp_type,
                    checkpoint_b64=cp_b64,
                    metadata_type=meta_type,
                    metadata_b64=meta_b64,
                    writes_json=[],
                )
                db.add(row)
            else:
                existing.checkpoint_type = cp_type
                existing.checkpoint_b64 = cp_b64
                existing.metadata_type = meta_type
                existing.metadata_b64 = meta_b64

            db.commit()

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = configurable.get("checkpoint_id")

        with self._lock, self._session_factory() as db:
            stmt = select(self._model).where(
                self._model.thread_id == thread_id,
                self._model.checkpoint_ns == checkpoint_ns,
            )
            if checkpoint_id:
                stmt = stmt.where(self._model.checkpoint_id == str(checkpoint_id))
            else:
                stmt = stmt.order_by(self._model.created_at.desc())

            row = db.scalars(stmt.limit(1)).first()
            if row is None:
                return

            current_writes = list(row.writes_json or [])
            base_idx = len(current_writes)
            for offset, (channel, val) in enumerate(writes):
                idx = base_idx + offset
                v_type, v_b64 = self._encrypt_typed(
                    self.serde.dumps_typed(val),
                    aad=self._aad(
                        thread_id,
                        checkpoint_ns,
                        str(row.checkpoint_id),
                        f"write:{task_id}:{idx}:{channel}",
                    ),
                )
                current_writes.append(
                    {
                        "task_id": task_id,
                        "task_path": task_path,
                        "idx": idx,
                        "channel": channel,
                        "value_type": v_type,
                        "value_b64": v_b64,
                    }
                )
            row.writes_json = current_writes
            db.commit()

    def delete_thread(self, thread_id: str) -> None:
        with self._lock, self._session_factory() as db:
            db.execute(delete(self._model).where(self._model.thread_id == str(thread_id)))
            db.commit()


def build_checkpointer(
    *,
    session_factory: Callable[[], Session] | None = None,
    checkpoint_model: type[Any] | None = None,
    encryption_key: str | None = None,
) -> BaseCheckpointSaver:
    """Return encrypted SQLAlchemyCheckpointSaver when a session_factory/model is passed, else InMemorySaver."""
    if session_factory is not None and checkpoint_model is not None:
        return SQLAlchemyCheckpointSaver(
            session_factory=session_factory,
            checkpoint_model=checkpoint_model,
            encryption_key=encryption_key,
        )
    return InMemorySaver()
