import pytest

from printos.errors import BadRequest, Locked
from printos.pin import PinGuard, validate_pin
from printos.store import MemoryStore


@pytest.fixture
def guard(memory_store, clock):
    return PinGuard(memory_store, clock=clock, max_failures=5, lock_seconds=300,
                    unlock_ttl_seconds=300)


def test_pin_must_be_four_digits():
    for bad in ["123", "12345", "12a4", "", " 123", None]:
        with pytest.raises(BadRequest):
            validate_pin(bad)
    validate_pin("0042")


def test_no_pin_until_set(guard):
    assert not guard.is_set()
    assert guard.verify("1234").status == "not_set"


def test_set_then_verify(guard):
    guard.set_pin("4821")
    assert guard.is_set()
    assert guard.verify("4821").status == "ok"


def test_pin_is_hashed_not_stored_in_clear(guard, memory_store):
    guard.set_pin("4821")
    stored = memory_store.get_auth()["pin_hash"]
    assert stored.startswith("$argon2id$")
    assert "4821" not in stored


def test_cannot_set_twice(guard):
    guard.set_pin("4821")
    with pytest.raises(BadRequest):
        guard.set_pin("1111")


def test_wrong_pins_count_down_then_lock(guard):
    guard.set_pin("4821")
    assert guard.verify("0000") .attempts_left == 4
    assert guard.verify("0000").attempts_left == 3
    assert guard.verify("0000").attempts_left == 2
    assert guard.verify("0000").attempts_left == 1
    result = guard.verify("0000")
    assert result.status == "locked"
    assert result.retry_after == 300


def test_locked_rejects_even_the_right_pin(guard):
    guard.set_pin("4821")
    for _ in range(5):
        guard.verify("0000")
    assert guard.verify("4821").status == "locked"


def test_lock_expires(guard, clock):
    guard.set_pin("4821")
    for _ in range(5):
        guard.verify("0000")
    clock.advance(301)
    assert guard.verify("4821").status == "ok"


def test_a_right_pin_resets_the_count(guard):
    guard.set_pin("4821")
    guard.verify("0000")
    guard.verify("0000")
    assert guard.verify("4821").status == "ok"
    assert guard.verify("0000").attempts_left == 4


def test_unlock_gives_a_session_that_expires(guard, clock):
    guard.set_pin("4821")
    token = guard.unlock("4821")
    assert guard.is_unlocked(token)
    clock.advance(301)
    assert not guard.is_unlocked(token)


def test_unlock_with_wrong_pin_raises(guard):
    guard.set_pin("4821")
    with pytest.raises(BadRequest):
        guard.unlock("0000")
    for _ in range(4):
        guard.verify("0000")
    with pytest.raises(Locked):
        guard.unlock("4821")


def test_lock_ends_the_session(guard):
    guard.set_pin("4821")
    token = guard.unlock("4821")
    guard.lock(token)
    assert not guard.is_unlocked(token)
    assert not guard.is_unlocked(None)


def test_change_pin_needs_the_old_one(guard):
    guard.set_pin("4821")
    with pytest.raises(BadRequest):
        guard.change_pin("0000", "1111")
    guard.change_pin("4821", "1111")
    assert guard.verify("1111").status == "ok"
    assert guard.verify("4821").status == "wrong"


def test_store_outage_is_reported_not_hidden(clock):
    store = MemoryStore(clock)
    guard = PinGuard(store, clock=clock)
    store.down = True
    from printos.errors import StoreUnavailable

    with pytest.raises(StoreUnavailable):
        guard.is_set()
