"""Password hashing: scrypt from the standard library."""

import asyncio

import pytest

from app.core.security import hash_password, needs_rehash, verify_password


def test_hash_and_verify_round_trip() -> None:
    hashed = asyncio.run(hash_password("correct horse battery"))
    assert hashed.startswith("$scrypt$ln=16,r=8,p=2$")
    assert asyncio.run(verify_password(hashed, "correct horse battery"))
    assert not asyncio.run(verify_password(hashed, "correct horse batterY"))
    assert not needs_rehash(hashed)


def test_same_password_gets_a_different_salt() -> None:
    assert asyncio.run(hash_password("same")) != asyncio.run(hash_password("same"))


@pytest.mark.parametrize(
    "stored",
    [
        None,  # unknown user: dummy work, always false
        "",
        "not-a-hash",
        "$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA",  # pre-scrypt format
        "$scrypt$ln=30,r=8,p=2$c2FsdA$aGFzaA",  # absurd cost from a tampered row
        "$scrypt$ln=16,r=8$c2FsdA$aGFzaA",  # missing parameter
    ],
)
def test_unusable_hashes_never_verify(stored: str | None) -> None:
    assert not asyncio.run(verify_password(stored, "anything"))


def test_older_parameters_need_rehash() -> None:
    assert needs_rehash("$scrypt$ln=14,r=8,p=1$c2FsdA$aGFzaA")
    assert needs_rehash("$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA")
