"""Shared test setup: a database connection whose changes are ALWAYS rolled back."""
import uuid

import psycopg
import pytest

from fin_extract.db import connect


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL is not running (docker compose up -d)")
    transaction = connection.transaction()
    transaction.__enter__()                       # everything a test writes lives inside this transaction...
    yield connection
    transaction.__exit__(psycopg.Rollback, psycopg.Rollback(), None)   # ...and is thrown away afterwards
    connection.close()


@pytest.fixture
def document_id(conn):
    """A document row for the test to attach runs to (random hash, so tests never clash)."""
    return conn.execute(
        "INSERT INTO documents (filename, sha256, page_count) VALUES ('fake.pdf', %s, 3) RETURNING id",
        (uuid.uuid4().hex + uuid.uuid4().hex,),
    ).fetchone()[0]
