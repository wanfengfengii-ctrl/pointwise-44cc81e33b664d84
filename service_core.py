from contextlib import contextmanager
import sqlite3


class BusinessError(Exception):
    def __init__(self, code, *, status=400, details=None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.details = details


def require_object(value):
    if not isinstance(value, dict):
        raise BusinessError('invalid_object')
    return value


def require_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise BusinessError('invalid_field', details=field)
    try:
        value.encode('utf-8')
    except UnicodeError as exc:
        raise BusinessError('invalid_field', details=field) from exc
    return value


def require_id(value, field):
    text = require_text(value, field)
    if '\x00' in text:
        raise BusinessError('invalid_field', details=field)
    return text


def require_ordinal(value, field):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise BusinessError('invalid_field', details=field)
    return value


def open_database(path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
    except BaseException:
        db.close()
        raise
    return db


@contextmanager
def transaction(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise
