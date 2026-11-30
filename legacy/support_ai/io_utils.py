"""Filesystem boundaries: load inputs and write artifacts atomically."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Sequence

from .models import Article, InputDataError, Ticket


MAX_INPUT_BYTES = 5 * 1024 * 1024


def read_json(path: str | Path) -> Any:
    source = Path(path)
    try:
        raw = source.read_bytes()
    except FileNotFoundError as exc:
        raise InputDataError(f"file not found: {source}") from exc
    except OSError as exc:
        raise InputDataError(f"could not read {source}: {exc}") from exc
    if len(raw) > MAX_INPUT_BYTES:
        raise InputDataError(f"file too large: {source} ({len(raw)} bytes)")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputDataError(f"invalid JSON in {source}: {exc}") from exc


def load_tickets(path: str | Path) -> list[Ticket]:
    raw = read_json(path)
    if not isinstance(raw, list):
        raise InputDataError("tickets.json must contain a JSON array")
    tickets = [Ticket.from_mapping(item) for item in raw]
    ids: set[str] = set()
    for ticket in tickets:
        if ticket.ticket_id in ids:
            raise InputDataError(f"duplicate ticket id: {ticket.ticket_id!r}")
        ids.add(ticket.ticket_id)
    return tickets


def load_articles(path: str | Path) -> list[Article]:
    raw = read_json(path)
    if not isinstance(raw, list):
        raise InputDataError("kb_articles.json must contain a JSON array")
    articles = [Article.from_mapping(item) for item in raw]
    if not articles:
        raise InputDataError("kb_articles.json must contain at least one article")
    ids: set[str] = set()
    for article in articles:
        if article.article_id in ids:
            raise InputDataError(f"duplicate article id: {article.article_id!r}")
        ids.add(article.article_id)
    return articles


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dumps_deterministic(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False) + "\n"


def write_json_atomic(path: str | Path, payload: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = dumps_deterministic(payload).encode("utf-8")
    fd, temporary = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=str(destination.parent)
    )
    try:
        try:
            os.fchmod(fd, 0o644)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_json_pair(
    results_path: str | Path,
    results: Sequence[Any],
    debug_path: str | Path,
    debug: Any,
) -> None:
    write_json_atomic(results_path, list(results))
    write_json_atomic(debug_path, debug)
