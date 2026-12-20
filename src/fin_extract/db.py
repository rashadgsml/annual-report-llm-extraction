"""Database helpers: open a connection, create the tables."""
import psycopg

from fin_extract.config import DATABASE_URL, SCHEMA_FILE


def connect() -> psycopg.Connection:
    return psycopg.connect(DATABASE_URL)


def init_schema() -> None:
    """Run schema.sql. Safe to call many times."""
    with connect() as conn:
        conn.execute(SCHEMA_FILE.read_text())
