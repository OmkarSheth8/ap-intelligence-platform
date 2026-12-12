"""Extraction caches: recorded extractions (committed files) and per-session results.

- ``RecordedExtractions``: one canonical JSON file per cache key under ``data/extraction_cache``. They are
  made by the development recording tool (paid, budgeted, authorized) and replayed at no cost by the app and
  the tests. A recorded file is never overwritten; the application opens the folder read-only.
- ``SessionExtractions``: fresh extractions made during one visitor session (in memory, discarded with the
  session).
- ``LayeredCache``: looks in each cache in order and saves to the writable one.

A record is replayed only for the exact document (SHA-256) and the exact configuration in its cache key
(model, prompt text, schema, parameters). Anything else is a miss, reported in a note.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from apfi.models.extraction import ExtractionRecord


class ExtractionCache(Protocol):
    writable: bool

    def lookup(self, cache_key: str, document_sha256: str) -> tuple[ExtractionRecord | None, str]: ...

    def save(self, record: ExtractionRecord) -> None: ...


class CacheWriteError(RuntimeError):
    pass


def _check(record: ExtractionRecord | None, cache_key: str, document_sha256: str,
           where: str) -> tuple[ExtractionRecord | None, str]:
    if record is None:
        return None, ""
    if record.document_sha256 != document_sha256:
        return None, f"{where}: entry belongs to a different document; ignored"
    if record.cache_key != cache_key:
        return None, f"{where}: entry identity mismatch; ignored"
    return record, ""


def canonical_json(record: ExtractionRecord) -> bytes:
    data = json.loads(record.model_dump_json())
    return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


class RecordedExtractions:
    def __init__(self, directory: Path, *, writable: bool = False) -> None:
        self.directory = Path(directory)
        self.writable = writable

    def path_for(self, cache_key: str) -> Path:
        if len(cache_key) != 64 or any(c not in "0123456789abcdef" for c in cache_key):
            raise ValueError("a cache key is a SHA-256 hex digest")
        return self.directory / f"{cache_key}.json"

    def lookup(self, cache_key: str, document_sha256: str) -> tuple[ExtractionRecord | None, str]:
        path = self.path_for(cache_key)
        if not path.is_file():
            return None, ""
        try:
            record = ExtractionRecord.model_validate_json(path.read_bytes())
        except (ValidationError, ValueError):
            return None, "recorded: entry no longer matches the current schema; ignored"
        return _check(record, cache_key, document_sha256, "recorded")

    def save(self, record: ExtractionRecord) -> None:
        if not self.writable:
            raise CacheWriteError("the recorded extractions are read-only here")
        path = self.path_for(record.cache_key)
        if path.exists():
            raise CacheWriteError(f"a recorded extraction already exists for {record.cache_key[:12]}; "
                                  "recorded files are never overwritten")
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.directory, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(canonical_json(record))
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def records(self) -> list[ExtractionRecord]:
        out = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                out.append(ExtractionRecord.model_validate_json(path.read_bytes()))
            except (ValidationError, ValueError):
                continue
        return out


class SessionExtractions:
    writable = True

    def __init__(self) -> None:
        self._records: dict[str, ExtractionRecord] = {}

    def lookup(self, cache_key: str, document_sha256: str) -> tuple[ExtractionRecord | None, str]:
        return _check(self._records.get(cache_key), cache_key, document_sha256, "session")

    def save(self, record: ExtractionRecord) -> None:
        self._records.setdefault(record.cache_key, record)

    def __len__(self) -> int:
        return len(self._records)


class LayeredCache:
    """Look in each cache in order; save to the first writable one."""

    def __init__(self, *caches: ExtractionCache) -> None:
        self.caches = caches
        self.writable = any(c.writable for c in caches)

    def lookup(self, cache_key: str, document_sha256: str) -> tuple[ExtractionRecord | None, str]:
        notes = []
        for cache in self.caches:
            record, note = cache.lookup(cache_key, document_sha256)
            if note:
                notes.append(note)
            if record is not None:
                return record, "; ".join(notes)
        return None, "; ".join(notes)

    def source_of(self, cache_key: str, document_sha256: str) -> str | None:
        for cache in self.caches:
            if cache.lookup(cache_key, document_sha256)[0] is not None:
                return "recorded" if isinstance(cache, RecordedExtractions) else "session_cache"
        return None

    def save(self, record: ExtractionRecord) -> None:
        for cache in self.caches:
            if cache.writable:
                cache.save(record)
                return
        raise CacheWriteError("no writable extraction cache")
