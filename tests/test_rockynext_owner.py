import hashlib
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
