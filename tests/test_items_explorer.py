import json
import os
from urllib.parse import urlsplit

import pytest

SID = "abbacafe1234"


@pytest.fixture
def bound(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_WORKBENCH_SESSION", SID)
    monkeypatch.setenv("HERMES_WORKBENCH_PROFILE", "sample")
    sessions = tmp_path / "sessions"
    sessions.mkdir(mode=0o700)
    (sessions / (SID + ".json")).write_text(json.dumps(dict(session_id=SID, profile="sample", created_at=1, messages=[])))
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    cli = tmp_path / "cli"
    cli.write_text('#!/usr/bin/env python3\nimport json,sys\nx=json.load(sys.stdin)\nprint(json.dumps({"request":x}))\n')
    cli.chmod(0o700)
    monkeypatch.setenv("HERMES_ITEMS_BINARY", str(cli))
    monkeypatch.setenv("HERMES_ITEMS_STORE", str(store))
    return tmp_path


def test_tree_is_bound_and_read_only(bound):
    from api import items_explorer
    assert items_explorer.read(bound, SID, "sample", None) == {"request": {"op": "tree"}}
    assert items_explorer.read(bound, SID, "sample", 2) == {"request": {"op": "inspect", "item_id": 2}}
    with pytest.raises(ValueError):
        items_explorer.read(bound, SID, "other", None)
    with pytest.raises(ValueError):
        items_explorer.read(bound, SID, "sample", True)


def test_missing_or_relative_configuration_refused(bound, monkeypatch):
    from api import items_explorer
    monkeypatch.setenv("HERMES_ITEMS_BINARY", "relative")
    with pytest.raises(ValueError):
        items_explorer.read(bound, SID, "sample", None)


@pytest.fixture
def dispatch(bound, monkeypatch):
    from api import auth, routes

    monkeypatch.setattr(routes, "STATE_DIR", bound)
    monkeypatch.setattr(routes, "_get_active_profile_name", lambda: "sample")
    monkeypatch.setattr(auth, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth, "existing_session_info", lambda handler: {"auth_type": "password"})
    monkeypatch.setattr(routes, "j", lambda handler, payload, status=200, *, extra_headers=None:
                        (status, payload, extra_headers))

    def get(query="", path="/api/workbench/items"):
        return routes.handle_get(object(), urlsplit(path + "?" + query))
    return get


def test_items_route_dispatches_tree_and_inspect(dispatch):
    query = f"session_id={SID}"
    status, body, headers = dispatch(query)
    assert status == 200
    assert body == {"request": {"op": "tree"}}
    assert headers["Cache-Control"] == "private, no-store"
    assert dispatch(query + "&item_id=12")[1] == {"request": {"op": "inspect", "item_id": 12}}


@pytest.mark.parametrize("query", ["", "session_id=123456789abc", f"session_id={SID}&session_id={SID}",
                                  f"session_id={SID}&item_id=0", f"session_id={SID}&op=tree",
                                  f"session_id={SID}&item_id=1&item_id=2"])
def test_items_route_rejects_unbound_or_unexpected_arguments(dispatch, query):
    assert dispatch(query) == (404, {"error": "Items unavailable"}, {"Cache-Control": "private, no-store"})


def test_items_route_requires_existing_authentication(dispatch, monkeypatch):
    from api import auth

    monkeypatch.setattr(auth, "existing_session_info", lambda handler: None)
    assert dispatch(f"session_id={SID}")[0] == 403


def test_items_route_denies_other_active_profile(dispatch, monkeypatch):
    from api import routes

    monkeypatch.setattr(routes, "_get_active_profile_name", lambda: "other")
    assert dispatch(f"session_id={SID}")[0] == 404
    assert dispatch(f"session_id={SID}", path="/api/workbench")[1]["items_enabled"] is False


def test_items_capability_is_bound_and_opt_in(dispatch, monkeypatch):
    def capabilities(sid):
        return dispatch(f"session_id={sid}", path="/api/workbench")[1]

    assert capabilities(SID)["items_enabled"] is True
    assert capabilities("123456789abc")["items_enabled"] is False
    monkeypatch.delenv("HERMES_ITEMS_STORE")
    assert capabilities(SID)["items_enabled"] is False


def test_items_route_hides_cli_failure(bound, dispatch):
    from pathlib import Path

    Path(os.environ["HERMES_ITEMS_BINARY"]).write_text(
        '#!/usr/bin/env python3\nimport sys\nprint("synthetic private diagnostic", file=sys.stderr)\nsys.exit(1)\n')
    assert dispatch(f"session_id={SID}") == (
        404, {"error": "Items unavailable"}, {"Cache-Control": "private, no-store"})
