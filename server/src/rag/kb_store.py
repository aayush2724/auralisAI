"""Knowledge-base persistence is disabled pending a safe index format.

Historical FAISS persistence used pickle-backed data and ZIP extraction. This module
intentionally performs no database restore, archive extraction, or index serialization.
"""
from pathlib import Path


def _unavailable() -> RuntimeError:
    return RuntimeError("Knowledge-base persistence is unavailable until a reviewed, non-executable index format is qualified")


def serialize_faiss_dir(vectorstore_path: Path) -> bytes:
    raise _unavailable()


def deserialize_faiss_dir(data: bytes, vectorstore_path: Path) -> None:
    raise _unavailable()


async def save_kb_to_postgres(vectorstore_path: Path) -> None:
    raise _unavailable()


async def load_kb_from_postgres_on_startup(vectorstore_path: Path) -> None:
    raise _unavailable()


async def delete_kb_from_postgres() -> None:
    raise _unavailable()
