"""Firestore transaction helpers shared by the stores that need one (access requests, access grants).

Tests replace the runner with set_transaction_runner; nothing else in the app does.
"""
import os
from typing import Callable, Optional

from justdata.main.support.store import KNOWN_ENVS

FS_TIMEOUT = 5   # seconds for every Firestore call made inside a visitor's request

_runner: Optional[Callable] = None


def set_transaction_runner(runner: Optional[Callable]) -> None:
    global _runner
    _runner = runner


def run_in_transaction(db, fn: Callable):
    """Run fn(txn) in a Firestore transaction. Firestore retries it on contention, so fn must be safe to repeat."""
    if _runner is not None:
        return _runner(db, fn)
    from firebase_admin import firestore

    @firestore.transactional
    def run(txn):
        return fn(txn)

    return run(db.transaction(max_attempts=3))


def read(ref, txn):
    return ref.get(transaction=txn, timeout=FS_TIMEOUT) if txn is not None else ref.get(timeout=FS_TIMEOUT)


def write(ref, txn, fields: dict, create: bool = False) -> None:
    if txn is not None:
        (txn.set if create else txn.update)(ref, fields)
    elif create:
        ref.set(fields, timeout=FS_TIMEOUT)
    else:
        ref.update(fields, timeout=FS_TIMEOUT)


def hmac_key() -> bytes:
    """The app's SECRET_KEY (the running app's own, else the environment's)."""
    key = None
    try:
        from flask import current_app
        key = current_app.secret_key
    except RuntimeError:
        key = os.getenv("SECRET_KEY")
    if isinstance(key, str):
        key = key.encode("utf-8")
    return key or b"access-request-no-key"


def collection_suffix() -> str:
    """testing, staging or production, or dev when JUSTDATA_ENV is unset: one collection per environment, so an
    environment's records apply only in that environment."""
    env = os.getenv("JUSTDATA_ENV")
    return env if env in KNOWN_ENVS else "dev"
