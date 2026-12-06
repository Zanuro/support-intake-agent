"""JSON-file MemoryStore: one file per hashed key, `<base_dir>/<hash>.json`, replaced atomically.

The terminal's memory (`make chat` / `make voice`, `INTAKE_MEMORY=files`). File I/O runs off the
event loop.
"""

import asyncio
import re
from collections.abc import Sequence
from pathlib import Path

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory.entries import Retention, decode_notes, encode_notes, with_note
from intake_agent.memory.port import MemoryBadDataError, MemoryUnavailableError
from intake_agent.storage.json_files import write_atomically

_FILE_NAME = re.compile(r"[0-9a-f]{16,128}")


class JsonFileMemoryStore:
    def __init__(self, base_dir: Path, retention: Retention | None = None) -> None:
        self._base_dir = base_dir
        self._retention = retention or Retention()

    async def recall(self, keys: Sequence[str]) -> list[MemoryEntry]:
        return await asyncio.to_thread(self._recall, keys)

    async def remember(self, entry: MemoryEntry, keys: Sequence[str]) -> None:
        await asyncio.to_thread(self._remember, entry, keys)

    def _recall(self, keys: Sequence[str]) -> list[MemoryEntry]:
        return [note for key in keys for note in decode_notes(self._read(key))]

    def _remember(self, entry: MemoryEntry, keys: Sequence[str]) -> None:
        replaced = []
        for key in keys:
            try:
                notes = decode_notes(self._read(key))
            except MemoryBadDataError:
                notes, replaced = [], [*replaced, self._path(key).name]
            self._write(key, encode_notes(with_note(notes, entry, self._retention)))
        if replaced:
            raise MemoryBadDataError(f"unreadable notes replaced by the new one: {replaced}")

    def _path(self, key: str) -> Path:
        name = key.rsplit(":", 1)[-1]
        if _FILE_NAME.fullmatch(name) is None:  # keys are hashes: never a path of their own
            raise ValueError("a memory key must end in a hex digest")
        return self._base_dir / f"{name}.json"

    def _read(self, key: str) -> str:
        path = self._path(key)
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return "[]"
        except UnicodeDecodeError as exc:
            raise MemoryBadDataError(f"could not decode {path.name}: {exc.reason}") from exc
        except OSError as exc:
            raise MemoryUnavailableError(f"could not read {path}: {exc.strerror or exc}") from exc

    def _write(self, key: str, payload: str) -> None:
        path = self._path(key)
        try:
            write_atomically(path, payload)
        except OSError as exc:
            raise MemoryUnavailableError(f"could not write {path}: {exc.strerror or exc}") from exc
