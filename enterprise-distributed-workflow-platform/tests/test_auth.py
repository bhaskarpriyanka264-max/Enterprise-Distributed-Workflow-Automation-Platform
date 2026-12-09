from app.auth import hash_password, verify_password


def test_password_hash_round_trip():
    hashed = hash_password('correct horse battery staple')
    assert verify_password('correct horse battery staple', hashed)
    assert not verify_password('wrong password', hashed)


def test_password_hash_uses_unique_salts():
    first = hash_password('same password')
    second = hash_password('same password')
    assert first != second
    assert verify_password('same password', first)
    assert verify_password('same password', second)
