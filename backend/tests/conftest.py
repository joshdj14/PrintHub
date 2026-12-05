import os

import pytest


class FakeClock:
    """A clock the tests move forward by hand."""

    def __init__(self, start: float = 1_800_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def memory_store(clock):
    from printos.store import MemoryStore

    return MemoryStore(clock)


@pytest.fixture
def db_store():
    """A PostgreSQL store. Skipped unless PRINTOS_TEST_DB_URL is set (see server/README.md)."""
    dsn = os.environ.get("PRINTOS_TEST_DB_URL")
    if not dsn:
        pytest.skip("PRINTOS_TEST_DB_URL is not set")
    from printos.store import PostgresStore

    return PostgresStore(dsn, ca_file=os.environ.get("PRINTOS_TEST_DB_CA_FILE"))
