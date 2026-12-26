import pytest

from app import auth


def test_create_and_verify(conn):
    uid = auth.create_user(conn, "Alex_Demo", "correct horse", "in")
    assert auth.verify(conn, "alex_demo", "correct horse") == uid
    assert auth.verify(conn, "ALEX_DEMO", "correct horse") == uid          # usernames are case-insensitive
    assert auth.verify(conn, "alex_demo", "wrong password") is None
    assert auth.verify(conn, "nobody", "correct horse") is None
    assert auth.verify(conn, "alex_demo", "") is None


def test_password_is_argon2id_and_never_in_profile(conn):
    uid = auth.create_user(conn, "sam_demo", "another long pass", "US")
    h = conn.execute("SELECT password_hash FROM users WHERE id=?", (uid,)).fetchone()[0]
    assert h.startswith("$argon2id$") and "another long pass" not in h
    prof = auth.get_user(conn, uid)
    assert prof["username"] == "sam_demo" and prof["country"] == "US" and "password_hash" not in prof
    assert auth.get_user(conn, 999) is None


def test_two_hashes_of_same_password_differ(conn):
    a = auth.create_user(conn, "user_aaa", "same password")
    b = auth.create_user(conn, "user_bbb", "same password")
    ha, hb = (conn.execute("SELECT password_hash FROM users WHERE id=?", (i,)).fetchone()[0] for i in (a, b))
    assert ha != hb


@pytest.mark.parametrize("name,pw", [("ab", "longenough"), ("bad name!", "longenough"), ("fine_name", "short")])
def test_invalid_input_rejected(conn, name, pw):
    with pytest.raises(auth.AuthError):
        auth.create_user(conn, name, pw)


def test_duplicate_username_rejected(conn):
    auth.create_user(conn, "dup_user", "longenough")
    with pytest.raises(auth.AuthError):
        auth.create_user(conn, "DUP_user", "longenough")


def test_logs_have_no_username_or_password(conn, capsys):
    from app import logs
    logs.configure("INFO", salt="s")
    uid = auth.create_user(conn, "private_name", "private pass phrase")
    auth.verify(conn, "private_name", "wrong pass phrase")
    auth.verify(conn, "private_name", "private pass phrase")
    out = capsys.readouterr().out
    assert "private" not in out and uid > 0
