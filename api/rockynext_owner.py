"""Optional in-process owner for a private, separately installed Linux bridge.

Trusted: the service UID and root. Never import from a checkout, sys.path or
bytecode cache. Configuration is supplied by the operator, not HTTP requests.
"""

import hashlib
import json
import logging
import os
import re
import stat
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import ModuleType

_PREFIX = "HERMES_WEBUI_ROCKYNEXT_"


def _private_directory(directory):
    if not directory.is_absolute() or ".." in directory.parts:
        raise PermissionError
    uid = os.geteuid()
    private = owned = False
    for path in (*reversed(directory.parents), directory):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, uid):
            raise PermissionError
        if (
            not private
            and info.st_mode & 0o022
            and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
        ):
            raise PermissionError
        owned = info.st_uid == uid and stat.S_IMODE(info.st_mode) == 0o700
        private |= owned
    if not owned:
        raise PermissionError


def _bridge(path, digest):
    if path.name != "bridge.py":
        raise PermissionError
    _private_directory(path.parent)
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as f:
        info = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
        ):
            raise PermissionError
        data = f.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise PermissionError
    module = ModuleType("_private_owner_bridge")
    module.__file__ = str(path)
    exec(compile(data, module.__file__, "exec", dont_inherit=True), module.__dict__)
    return module


@contextmanager
def _scope(profile):
    from api import config, profiles

    profiles._validate_profile_name(profile)
    home = profiles.get_hermes_home_for_profile(profile)
    if (
        home != profiles._profiles_root() / profile
        or not home.is_dir()
        or not profiles.is_live_profile_home_for_reads(home, profile)
    ):
        raise PermissionError
    with profiles.profile_scope_for_detached_worker(profile, "owner bridge"):
        # The general worker helper can fall back to the process environment.
        if profiles.get_active_profile_name() != profile or getattr(
            config._thread_ctx, "env", {}
        ).get("HERMES_HOME") != str(home):
            raise PermissionError
        yield


def _bind(sid, profile):
    from api import models, routes

    def check(target):
        if (
            target.session_id != sid
            or target.profile != profile
            or getattr(target, "_sidecar_names_other_session", False)
            or target.is_cli_session
            or target.read_only
            or target.parent_session_id
            or target.title.lower().startswith(("bg:", "btw:"))
            or models._hide_from_default_sidebar(vars(target))
            or any(
                getattr(target, key, None) not in (None, "", "webui")
                for key in ("session_source", "source_tag", "raw_source", "source")
            )
        ):
            raise PermissionError

    def existing(requested):
        if (
            requested != sid
            or models.get_sidecar_session_profile_readonly(sid) != profile
        ):
            raise PermissionError
        try:
            target = routes.get_session(sid)
        except KeyError:
            raise PermissionError from None
        check(target)
        return target

    def load(requested):
        with _scope(profile):
            return existing(requested)

    def start(requested, message, *, source):
        with _scope(profile):
            if source != "rockynext":
                raise PermissionError
            target = existing(requested)

            def admitted(session, stream_id):
                # The route re-reads the session. Fence replacement at admission,
                # under its session lock, before saving pending state or launching.
                if session is not target or existing(sid) is not target:
                    raise PermissionError

            return routes.start_session_turn(
                sid, message, source=source, on_admitted=admitted
            )

    load(sid)
    return load, start


# Registration, snapshots and publication share the session persistence lock.
_watches = {}


class _Projection:
    """Conversation.messages inputs, without hashing text or opening receipts."""

    def __init__(self):
        self.rows = []
        self.operational = False

    def observe(self, messages):
        for index, row in enumerate(messages):
            yield row
            try:
                self._add(index, row)
            except Exception:
                self.rows = None
                logging.getLogger(__name__).warning("Private owner projection failed")

    def _add(self, index, row):
        if self.rows is None or not isinstance(row, dict):
            return
        role, text, ts = row.get("role"), row.get("content"), row.get("timestamp")
        if row.get("_source") not in (None, "webui", "rockynext") or (
            isinstance(text, str)
            and text.startswith(("[IMPORTANT:", "[CONTEXT COMPACTION", "[System", "[BACKGROUND"))
        ):
            if role == "user":
                self.operational = True
            return
        if (
            role not in ("user", "assistant")
            or not isinstance(text, str)
            or not text.strip()
            or (type(ts) is not float and type(ts) is not int)
            or not 0 < ts < 253402300800
            or row.get("tool_calls")
        ):
            return
        if role == "user":
            self.operational = False
        elif self.operational:
            return
        self.rows.append((row.get("message_uid") or index, type(ts), ts, role, text))


def watching(sid, profile):
    if _watches and isinstance(profile, str) and (sid, profile) in _watches:
        return _Projection()
    return None


def committed(sid, profile, projection):
    try:
        changes, previous = _watches[sid, profile]
        if projection.rows is not None and projection.rows != previous:
            _watches[sid, profile] = changes, projection.rows
            changes.changed()
    except Exception:
        logging.getLogger(__name__).warning("Private owner notification failed")


@contextmanager
def _watch(module, sid, profile):
    from api import models

    if not hasattr(module, "Changes"):
        yield {}
        return
    changes = module.Changes()
    lock = models._session_persist_lock(sid)
    with lock:
        if (sid, profile) in _watches:
            raise RuntimeError
        # The cached session can already contain an unsaved edit at startup.
        data = json.loads((models.SESSION_DIR / f"{sid}.json").read_bytes())
        baseline = _Projection()
        for index, row in enumerate(data["messages"]):
            baseline._add(index, row)
        _watches[sid, profile] = changes, baseline.rows
        del data, baseline
    try:
        yield {"changes": changes}
    finally:
        with lock:
            del _watches[sid, profile]


@contextmanager
def serving():
    settings = {
        k[len(_PREFIX) :]: v for k, v in os.environ.items() if k.startswith(_PREFIX)
    }
    if not settings:
        yield None
        return
    with ExitStack() as stack:
        server = _start(settings, stack)
        try:
            yield server
        finally:
            server.close()


def _start(settings, stack):
    try:
        if sys.platform != "linux" or not re.fullmatch(
            r"[a-zA-Z0-9_-]{1,64}", settings["NAME"]
        ):
            raise ValueError
        root = Path(settings["RECEIPTS"])
        _private_directory(root)
        sid, profile = settings["SESSION"], settings["PROFILE"]
        module = _bridge(Path(settings["BRIDGE"]), settings["SHA256"])
        load, start = _bind(sid, profile)
        owner = module.Conversation(root, sid, profile, load, start)
        options = stack.enter_context(_watch(module, sid, profile))
        return module.serve(settings["NAME"], owner, **options)
    except Exception:
        raise RuntimeError("Private owner bridge startup refused") from None
