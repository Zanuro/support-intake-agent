"""JSON-file ConversationRepository: one file per conversation, atomically replaced (ADR-E)."""

import asyncio
import contextlib
import os
import tempfile
from pathlib import Path

from intake_agent.domain.record import ConversationRecord
from intake_agent.storage.port import StorageError


class JsonFileConversationRepository:
    """Writes `<base_dir>/<YYYY-MM-DD>/<conversation_id>.json` (date = conversation start, UTC)."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir

    def path_for(self, record: ConversationRecord) -> Path:
        day = record.started_at.date().isoformat()
        return self._base_dir / day / f"{record.conversation_id}.json"

    async def save(self, record: ConversationRecord) -> str:
        path = self.path_for(record)
        payload = record.model_dump_json(indent=2)
        write = asyncio.ensure_future(asyncio.to_thread(_write_atomically, path, payload))
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            # Ctrl-C mid-write: the thread can't be stopped. Let it finish first, so it can't
            # land after (and overwrite) the final save the runner makes next. If it fails, the
            # final save reports the storage problem.
            with contextlib.suppress(OSError):
                await write
            raise
        except OSError as exc:
            raise StorageError(f"could not write {path}: {exc.strerror or exc}") from exc
        return str(path)


def _write_atomically(path: Path, payload: str) -> None:
    """Write to a temp file in the same directory, then rename over the target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            tmp.write(payload)
        os.replace(tmp_name, path)
    except OSError:
        Path(tmp_name).unlink(missing_ok=True)
        raise
