"""Where attachment bytes live. Storage ids are opaque random tokens; callers never see a path."""

from __future__ import annotations

import abc
import os
import re
import secrets
from pathlib import Path

from cadence.files.samples import SAMPLE_PREFIX, sample_bytes

_ID = re.compile(r"^[0-9a-f]{32}$")


class StorageError(Exception):
    """The store could not save, read or remove an object."""


class FileStore(abc.ABC):
    @abc.abstractmethod
    def put(self, data: bytes) -> str:
        """Save the bytes; return a new opaque storage id."""

    @abc.abstractmethod
    def get(self, storage_id: str) -> bytes:
        """The bytes for an id. Raises StorageError if missing."""

    @abc.abstractmethod
    def delete(self, storage_id: str) -> None:
        """Remove an object that no record points at (cleanup after a failed save). Missing is fine."""

    def read(self, storage_id: str) -> bytes:
        """`get`, with the built-in synthetic samples (hosted demo) answered from code."""
        if storage_id.startswith(SAMPLE_PREFIX):
            data = sample_bytes(storage_id)
            if data is None:
                raise StorageError("unknown sample")
            return data
        return self.get(storage_id)


class LocalFileStore(FileStore):
    """Files in a private directory outside the web root and Git (default `data/files`)."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, storage_id: str) -> Path:
        if not _ID.match(storage_id):
            raise StorageError("bad storage id")
        return self.root / storage_id[:2] / storage_id

    def put(self, data: bytes) -> str:
        storage_id = secrets.token_hex(16)
        path = self._path(storage_id)
        tmp = path.with_name(path.name + ".part")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            tmp.replace(path)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise StorageError("could not save the file") from exc
        return storage_id

    def get(self, storage_id: str) -> bytes:
        try:
            return self._path(storage_id).read_bytes()
        except OSError as exc:
            raise StorageError("could not read the file") from exc

    def delete(self, storage_id: str) -> None:
        try:
            self._path(storage_id).unlink(missing_ok=True)
        except (OSError, StorageError):
            pass


class MemoryFileStore(FileStore):
    """An in-memory fake for tests. `fail_puts_after=n` makes the (n+1)th put fail."""

    def __init__(self, fail_puts_after: int | None = None):
        self.objects: dict[str, bytes] = {}
        self.fail_puts_after = fail_puts_after
        self.puts = 0

    def put(self, data: bytes) -> str:
        if self.fail_puts_after is not None and self.puts >= self.fail_puts_after:
            raise StorageError("simulated storage failure")
        self.puts += 1
        storage_id = secrets.token_hex(16)
        self.objects[storage_id] = bytes(data)
        return storage_id

    def get(self, storage_id: str) -> bytes:
        try:
            return self.objects[storage_id]
        except KeyError as exc:
            raise StorageError("missing") from exc

    def delete(self, storage_id: str) -> None:
        self.objects.pop(storage_id, None)


def make_file_store(settings) -> FileStore:
    """The store for this deployment. IT: return an implementation backed by approved internal
    storage or SharePoint here (see docs/RUNBOOK.md, "Job files")."""
    return LocalFileStore(settings.files_path)
