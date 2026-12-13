import hashlib
import json
import os
import socket
import threading
import uuid
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux owner socket")
PREFIX = "HERMES_WEBUI_ROCKYNEXT_"


@pytest.fixture
def owner(tmp_path, monkeypatch):
    from api import models, profiles, routes

    home = tmp_path / "profiles" / "example"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("{}")
    monkeypatch.setattr(profiles, "_DEFAULT_HERMES_HOME", tmp_path)
    monkeypatch.setattr(profiles, "_active_profile", "default")
    monkeypatch.setattr(models, "SESSION_DIR", tmp_path)
    session = models.Session(
        profile="example", workspace=str(Path.home()), model="fixture"
    )
    session.messages = [{"role": "user", "content": "prior"}]
    session.save()
    calls = Queue()

    def execute(sid, message, model, workspace, stream, attachments, **kwargs):
        target = routes.get_session(sid)
        calls.put((sid, message, stream, target.pending_user_source, target.messages))

    monkeypatch.setattr(routes, "_run_agent_streaming", execute)
    install = tmp_path / "install"
    install.mkdir(mode=0o700)
    path = install / "bridge.py"
    path.write_text("""
class Conversation:
    def __init__(self, root, sid, profile, load, start):
        self.load, self.start = load, start
    def close(self):
        self.closed = True

def serve(name, owner):
    assert name == 'fixture'
    return owner
""")
    path.chmod(0o600)
    root = tmp_path / "receipts"
    root.mkdir(mode=0o700)
    for key, value in dict(
        BRIDGE=path,
        SHA256=hashlib.sha256(path.read_bytes()).hexdigest(),
        RECEIPTS=root,
        NAME="fixture",
        PROFILE="example",
        SESSION=session.session_id,
    ).items():
        monkeypatch.setenv(PREFIX + key, str(value))
    return session.session_id, calls, path


def test_committed_change_wait(owner, monkeypatch):
    from api import models, rockynext_owner, routes

    source = os.getenv("TEST_ROCKYNEXT_BRIDGE", "")
    if not source:
        pytest.skip("provide a trusted event-capable bridge.py for socket integration")
    sid, _, path = owner
    path.write_bytes(Path(source).read_bytes())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    name = uuid.uuid4().hex
    monkeypatch.setenv(PREFIX + "NAME", name)
    monkeypatch.setenv(PREFIX + "SHA256", digest)
    module = rockynext_owner._bridge(path, digest)
    client = module.Bridge(name)
    # The test network guard interprets Unix addresses as host/port pairs.
    connect = socket.socket.connect
    local = module.address(name)

    def connect_fixture(sock, address):
        if sock.family == socket.AF_UNIX and address in (local, local + ".changes"):
            return socket.SocketType.connect(sock, address)
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect_fixture)
    entered = threading.Event()
    wait = module.Changes.wait

    def observe_wait(changes, after):
        if after:
            entered.set()
        return wait(changes, after)

    # Observe the server-side wait, not just submission to the client pool.
    load_bridge = rockynext_owner._bridge

    def instrument(path, digest):
        server_module = load_bridge(path, digest)
        server_module.Changes.wait = observe_wait
        return server_module

    monkeypatch.setattr(rockynext_owner, "_bridge", instrument)
    session = routes.get_session(sid)
    session.messages[0]["timestamp"] = 1
    session.save()
    with rockynext_owner.serving(), ThreadPoolExecutor(1) as pool:
        cursor = client.wait("")
        waiting = pool.submit(client.wait, cursor)
        assert entered.wait(2)
        session.title = "renamed"
        session.save()
        other = models.Session(profile="example", workspace=str(Path.home()), model="fixture")
        other.messages = [{"role": "user", "content": "other", "timestamp": 2}]
        other.save()
        session.messages.append(dict(role="tool", content="hidden", timestamp=2))
        session.save(skip_index=True)
        assert client.wait("") == cursor
        session.messages.append(dict(role="assistant", content="reply"))
        from api.streaming import _stamp_missing_message_timestamps

        _stamp_missing_message_timestamps(session.messages)
        with monkeypatch.context() as fault:
            def refuse(*args):
                raise OSError("replace failed")

            fault.setattr(models, "_replace_session_sidecar", refuse)
            with pytest.raises(OSError):
                session.save()
        assert client.wait("") == cursor
        session.save()
        updated = waiting.result(timeout=3)
        assert updated != cursor
        assert client.messages()[-1]["text"] == "reply"
        session.messages[0]["content"] = "edited"
        session.save(skip_index=True, touch_updated_at=False)
        assert client.wait("") != updated
        assert client.messages()[0]["text"] == "edited"
    with pytest.raises(OSError):
        client.wait("")


def test_notification_failure_and_teardown(owner, monkeypatch):
    from api import rockynext_owner, routes

    sid, _, path = owner
    with path.open("a") as f:
        f.write("""
class Changes:
    calls = 0
    def changed(self):
        self.calls += 1
        raise RuntimeError

def serve(name, owner, *, changes):
    owner.changes = changes
    return owner
""")
    monkeypatch.setenv(PREFIX + "SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    session = routes.get_session(sid)
    with rockynext_owner.serving() as bridge:
        assert bridge is not None
        session.messages.extend([
            dict(role="user", content="[System task]", timestamp=1),
            dict(role="assistant", content="internal", timestamp=2),
        ])
        session.save()
        assert bridge.changes.calls == 0
        session.messages.append(dict(role="user", content="visible", timestamp=3))
        session.save()
        assert json.loads(session.path.read_bytes())["messages"][-1]["content"] == "visible"
        assert bridge.changes.calls == 1
        session.save()
        assert bridge.changes.calls == 1
    session.messages[-1]["content"] = "after"
    session.save()
    assert bridge.changes.calls == 1


def test_dispatch(owner):
    from api import rockynext_owner, profiles

    sid, calls, _ = owner
    with rockynext_owner.serving() as bridge, ThreadPoolExecutor(1) as pool:
        previous = pool.submit(profiles.get_active_profile_name).result()
        target = pool.submit(bridge.load, sid).result()
        result = pool.submit(bridge.start, sid, "fixture", source="rockynext").result()
        assert result.get("_status", 200) == 200 and result["session_id"] == sid
        assert calls.get(timeout=3) == (
            sid,
            "fixture",
            result["stream_id"],
            "rockynext",
            target.messages,
        )
        assert target.messages[0]["content"] == "prior"
        assert pool.submit(profiles.get_active_profile_name).result() == previous
        busy = bridge.start(sid, "another", source="rockynext")
        assert busy["_status"] == 409 and not busy.get("stream_id")
    assert bridge.closed


def test_disabled():
    from api import rockynext_owner

    with rockynext_owner.serving() as server:
        assert server is None


@pytest.mark.parametrize(
    "case",
    [
        "digest",
        "symlink",
        "mode",
        "ancestor",
        "missing",
        "profile",
        "receipt",
        "partial",
    ],
)
def test_invalid_startup(owner, monkeypatch, case):
    from api import rockynext_owner

    sid, calls, path = owner
    if case == "digest":
        path.write_text("raise SystemExit('unverified code ran')")
    elif case == "symlink":
        path.symlink_to(path.rename(path.with_suffix(".other")))
    elif case == "mode":
        path.chmod(0o644)
    elif case == "ancestor":
        path.parent.chmod(0o755)
    elif case == "missing":
        monkeypatch.setenv(PREFIX + "SESSION", "missing")
    elif case == "profile":
        monkeypatch.setenv(PREFIX + "PROFILE", "../example")
    elif case == "receipt":
        monkeypatch.setenv(PREFIX + "RECEIPTS", str(path.parent / "missing"))
    else:
        monkeypatch.delenv(PREFIX + "SHA256")
    with (
        pytest.raises(RuntimeError, match="startup refused"),
        rockynext_owner.serving(),
    ):
        pytest.fail("unexpected startup")
    assert calls.empty()


@pytest.mark.parametrize(
    "key,value",
    [
        ("title", "bg: fixture"),
        ("source_tag", "cron"),
        ("session_source", "fork"),
        ("profile", "other"),
        ("_sidecar_names_other_session", True),
    ],
)
def test_recheck_owner(owner, key, value):
    from api import rockynext_owner

    sid, calls, _ = owner
    with rockynext_owner.serving() as bridge:
        target = bridge.load(sid)
        setattr(target, key, value)
        with pytest.raises(PermissionError):
            bridge.start(sid, "fixture", source="rockynext")
        if key == "_sidecar_names_other_session":
            # get_session evicts the corrupt cache entry; disk is still valid.
            assert bridge.load(sid) is not target
        else:
            with pytest.raises(PermissionError):
                bridge.load(sid)
    assert calls.empty()


def test_external_worker_refused(owner, monkeypatch):
    from api import rockynext_owner, routes

    sid, calls, _ = owner
    with rockynext_owner.serving() as bridge:
        monkeypatch.setattr(
            routes, "_server_initiated_turn_routing", lambda *a, **kw: (True, None)
        )
        monkeypatch.setattr(
            routes, "_run_gateway_chat_streaming", lambda *a, **kw: calls.put("gateway")
        )
        result = bridge.start(sid, "fixture", source="rockynext")
        assert result["_status"] == 503 and not result.get("stream_id")
        assert calls.empty()


def test_no_fallback(owner, monkeypatch):
    from api import rockynext_owner, profiles

    sid, calls, _ = owner
    with rockynext_owner.serving() as bridge:
        with pytest.raises(PermissionError):
            bridge.load("other")
        with pytest.raises(PermissionError):
            bridge.start(sid, "fixture", source="process_wakeup")

        def unavailable(home):
            raise OSError

        monkeypatch.setattr(profiles, "get_profile_runtime_env", unavailable)
        with pytest.raises(PermissionError):
            bridge.start(sid, "fixture", source="rockynext")
    assert calls.empty()
