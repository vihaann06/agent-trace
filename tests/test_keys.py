from datetime import timedelta

import pytest

from agentrace.cli import main
from agentrace.core.errors import AuthenticationError, InvalidRequestError, NotFoundError
from agentrace.core.keys import authenticate, create_key, list_keys, revoke_key
from agentrace.storage.home import Store


def test_created_key_authenticates_and_is_stored_only_as_hash(store):
    created = create_key(store, "alice-agent", "Alice's laptop")
    assert created.secret.startswith("at_live_" + created.key.key_id.removeprefix("key_") + "_")
    key = authenticate(store, created.secret)
    assert (key.key_id, key.project_id, key.name) == (created.key.key_id, "alice-agent", "Alice's laptop")
    assert key.last_used_at is not None
    raw = store.db._query("SELECT * FROM api_keys")
    assert created.secret not in str([tuple(r) for r in raw])


@pytest.mark.parametrize("token", [None, "", "nonsense", "at_live_0000000000000000_" + "x" * 43])
def test_bad_tokens_are_rejected(store, token):
    create_key(store, "p")
    with pytest.raises(AuthenticationError):
        authenticate(store, token)


def test_right_id_wrong_secret_is_rejected(store):
    secret = create_key(store, "p").secret
    tampered = secret[:-1] + ("A" if secret[-1] != "A" else "B")
    with pytest.raises(AuthenticationError):
        authenticate(store, tampered)


def test_revoked_key_is_rejected_and_hidden_from_default_list(store):
    a, b = create_key(store, "p"), create_key(store, "q")
    revoke_key(store, a.key.key_id)
    revoke_key(store, a.key.key_id)  # idempotent
    with pytest.raises(AuthenticationError):
        authenticate(store, a.secret)
    assert authenticate(store, b.secret).project_id == "q"
    assert [k.key_id for k in list_keys(store)] == [b.key.key_id]
    assert len(list_keys(store, include_revoked=True)) == 2


def test_revoke_accepts_the_full_key_and_unknown_ids_fail(store):
    created = create_key(store, "p")
    assert revoke_key(store, created.secret).key_id == created.key.key_id
    with pytest.raises(NotFoundError):
        revoke_key(store, "key_doesnotexist0000")


@pytest.mark.parametrize("project", ["", "has space", "-leading-dash", "x" * 101])
def test_project_names_are_validated(store, project):
    with pytest.raises(InvalidRequestError):
        create_key(store, project)


def test_last_used_is_written_at_most_once_a_minute(store, monkeypatch):
    created = create_key(store, "p")
    writes = []
    original = store.db.set_api_key_used
    monkeypatch.setattr(store.db, "set_api_key_used", lambda *a: (writes.append(a), original(*a)))
    authenticate(store, created.secret)
    authenticate(store, created.secret)
    assert len(writes) == 1
    stale = store.db.get_api_key(created.key.key_id).last_used_at - timedelta(minutes=2)
    store.db.set_api_key_used(created.key.key_id, stale.isoformat())
    authenticate(store, created.secret)
    assert len(writes) == 3  # 2 from authenticate + the manual backdate above


def test_cli_create_list_revoke(tmp_path, capsys):
    home = str(tmp_path / "home")
    assert main(["--home", home, "keys", "create", "--project", "bob-agent", "--name", "bob"]) == 0
    out = capsys.readouterr().out
    secret = next(w.split("=", 1)[1] for w in out.split() if w.startswith("AGENTRACE_API_KEY="))
    store = Store.open(home)
    key = authenticate(store, secret)

    assert main(["--home", home, "keys", "list"]) == 0
    listing = capsys.readouterr().out
    assert key.key_id in listing and secret not in listing

    assert main(["--home", home, "keys", "revoke", key.key_id]) == 0
    assert main(["--home", home, "keys", "revoke", "key_nope"]) == 1
    capsys.readouterr()
    assert main(["--home", home, "keys", "list"]) == 0
    assert "no API keys" in capsys.readouterr().out
