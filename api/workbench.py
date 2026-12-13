"""Single-thread display projection. Trust root and the WebUI UID, not other users."""
import argparse
import json
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path

FIELDS = {"attention", "active", "held"}
LIMIT = 16384


def validate(data):
    if not isinstance(data, dict) or data.keys() != FIELDS:
        raise ValueError("expected attention, active and held")
    for rows in data.values():
        if not isinstance(rows, list) or len(rows) > 8:
            raise ValueError("expected up to eight lines per section")
        for line in rows:
            if not isinstance(line, str) or not line.strip() or not line.isprintable() or len(line) > 240:
                raise ValueError("expected short plain text")
    return data


def private_directory(path):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("absolute path required")
    uid = os.geteuid()
    protected = False
    for parent in [*reversed(path.parents), path]:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, uid):
            raise ValueError("unsafe directory")
        if not protected and info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
            raise ValueError("writable ancestor")
        if info.st_uid == uid and stat.S_IMODE(info.st_mode) == 0o700:
            protected = True
    if not protected or path.lstat().st_uid != uid:
        raise ValueError("private directory required")


def target(root, sid, profile, *, metadata_only=False):
    if not sid or sid != os.environ.get("HERMES_WORKBENCH_SESSION") or not re.fullmatch(r"[a-f0-9]{12}", sid):
        raise ValueError("not the configured conversation")
    if not profile or profile != os.environ.get("HERMES_WORKBENCH_PROFILE"):
        raise ValueError("not the configured profile")
    sessions = root / "sessions"
    private_directory(sessions)
    source = sessions / (sid + ".json")
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("missing conversation")
    # The writer runs outside the server. Never construct or save a Session here.
    if not metadata_only:
        with source.open("rb") as stream:
            session = json.load(stream)
    else:
        from api.models import _read_metadata_json_prefix
        session = json.loads(_read_metadata_json_prefix(source) or "{}")
    if session["session_id"] != sid or session["profile"] != profile or not session["created_at"]:
        raise ValueError("wrong conversation")
    return [sid, profile, session["created_at"]]


def location(root, *, topics=False):
    private_directory(root)
    path = root / ("topics.json" if topics else "workbench.json")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError("unsafe projection")
    return path


def publish(root, sid, profile, data):
    import fcntl

    validate(data)
    private_directory(root)
    lock = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        owner = target(root, sid, profile)
        path = location(root)
        raw = json.dumps(dict(owner=owner, updated=time.time(), panel=data), ensure_ascii=False).encode()
        if len(raw) > LIMIT:
            raise ValueError("projection too large")
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
            temp = Path(stream.name)
            try:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
    finally:
        os.close(lock)


def read_panel(root, sid, profile):
    if not sid or sid != os.getenv("HERMES_WORKBENCH_SESSION") or profile != os.getenv("HERMES_WORKBENCH_PROFILE"):
        return None
    try:
        with location(root).open("rb") as stream:
            raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            return None
        record = json.loads(raw)
        if record["owner"] != target(root, sid, profile, metadata_only=True):
            return None
        updated = record["updated"]
        if type(updated) not in (float, int) or not 0 < updated <= time.time() + 60:
            return None
        return dict(validate(record["panel"]), updated=updated)
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Replace one private display snapshot from JSON stdin")
    parser.add_argument("--session", required=True)
    parser.add_argument("--profile", required=True)
    args = parser.parse_args()
    try:
        payload = sys.stdin.buffer.read(LIMIT + 1)
        if len(payload) > LIMIT:
            raise ValueError
        publish(Path(os.environ["HERMES_WEBUI_STATE_DIR"]), args.session, args.profile, json.loads(payload))
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        sys.exit("Update refused: check private state, conversation binding and snapshot format")
