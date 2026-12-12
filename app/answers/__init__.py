"""Import and partition synthetic answers without executing code or calling a model."""

from pathlib import Path

from app.db import transaction
from .ingest import ingest_file
from .split import partition


def import_answers(db_path: Path, path: Path, bundle: dict, *, split_seed: int | None = None) -> dict:
    with transaction(db_path) as db:
        summary = ingest_file(db, path, bundle)
        if split_seed is not None:
            summary["split"] = partition(db, split_seed, bundle)
            summary["frozen"] = True
        return summary


def split_answers(db_path: Path, seed: int, bundle: dict, *, preview: bool = False) -> dict:
    with transaction(db_path) as db:
        return partition(db, seed, bundle, preview=preview)
