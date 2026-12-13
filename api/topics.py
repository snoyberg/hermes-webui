"""Read-only, session-bound topic index. Stamp once against the reviewed transcript."""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from api.workbench import location, target

LIMIT = 512 * 1024
STATES = {"Active", "Deferred", "Monitoring", "Exploring", "Completed"}
FIELDS = set("id title state summary projects request approved proposed work evidence links messages".split())


def require(condition):
    if not condition:
        raise ValueError("invalid topic projection")


def text(value, limit=4096):
    require(isinstance(value, str) and len(value) <= limit)
    require(all(c.isprintable() or c in "\n\t" for c in value))
    return value.strip()


def project_path(value):
    require(text(value))
    parts = value.split(" / ")
    require(len(parts) <= 12 and all(text(part, 160) for part in parts))


def validate_brief(record):
    for key in ("summary", "request", "approved", "proposed"):
        text(record[key])
    for key in ("work", "evidence"):
        require(isinstance(record[key], list) and len(record[key]) <= 64)
        for item in record[key]:
            require(text(item))


def validate(data, owner, *, stamped):
    keys = {"session_id", "profile", "created_at", "updated_at", "topics"}
    if stamped:
        keys.add("message_hashes")
    require(isinstance(data, dict) and data.keys() in (keys, keys | {"projects"}))
    require(type(data["created_at"]) in (int, float) and data["created_at"] > 0)
    require([data[k] for k in ("session_id", "profile", "created_at")] == owner)
    updated = data["updated_at"]
    require(type(updated) in (int, float) and 0 < updated <= time.time() + 60)
    require(isinstance(data["topics"], list) and len(data["topics"]) <= 200)
    projects = data.get("projects", [])
    require(isinstance(projects, list) and len(projects) <= 200)
    project_ids, paths = set(), set()
    for project in projects:
        require(isinstance(project, dict) and project.keys() == {
            "id", "path", "summary", "request", "approved", "proposed", "work", "evidence"})
        require(text(project["id"], 100) and project["id"] not in project_ids)
        project_path(project["path"])
        require(project["path"] not in paths)
        project_ids.add(project["id"])
        paths.add(project["path"])
        validate_brief(project)
    ids, indices = set(), set()
    for topic in data["topics"]:
        require(isinstance(topic, dict) and topic.keys() == FIELDS)
        require(text(topic["id"], 100) and topic["id"] not in ids)
        ids.add(topic["id"])
        require(topic["state"] in STATES and text(topic["title"], 160))
        validate_brief(topic)
        for key in ("projects", "links"):
            require(isinstance(topic[key], list) and len(topic[key]) <= 64)
            for item in topic[key]:
                require(text(item))
        for project in topic["projects"]:
            project_path(project)
        for link in topic["links"]:
            require(link.startswith("https://") and not re.search(r"[\s\\]", link))
            url = urlsplit(link)
            require(url.hostname and url.username is None and url.port != 0)
        messages = topic["messages"]
        require(isinstance(messages, list) and len(messages) <= 4096)
        for idx in messages:
            require(type(idx) is int and 0 <= idx < 2**31)
            indices.add(idx)
    if stamped:
        hashes = data["message_hashes"]
        require(isinstance(hashes, dict) and hashes.keys() == {str(i) for i in indices})
        for digest in hashes.values():
            require(re.fullmatch("[0-9a-f]{64}", digest))
    return indices


def stamp(root, data):
    sid, profile = data["session_id"], data["profile"]
    owner = target(root, sid, profile, metadata_only=True)
    indices = validate(data, owner, stamped=False)
    session = json.loads((root / "sessions" / (sid + ".json")).read_bytes())
    require([session[k] for k in ("session_id", "profile", "created_at")] == owner)
    hashes = {}
    for index in sorted(indices):
        message = session["messages"][index]
        role, content = message["role"], message["content"]
        require(role in ("user", "assistant") and isinstance(content, str) and content.strip())
        hashes[str(index)] = hashlib.sha256((role + "\0" + content).encode()).hexdigest()
    return dict(data, message_hashes=hashes)


def read(root, sid, profile):
    try:
        owner = target(root, sid, profile, metadata_only=True)
        with location(root, topics=True).open("rb") as stream:
            raw = stream.read(LIMIT + 1)
        require(len(raw) <= LIMIT)
        data = json.loads(raw)
        validate(data, owner, stamped=True)
        return data
    except (OSError, KeyError, TypeError, ValueError, RecursionError, OverflowError):
        return None


if __name__ == "__main__":
    try:
        payload = sys.stdin.buffer.read(LIMIT + 1)
        require(len(payload) <= LIMIT)
        result = stamp(Path(os.environ["HERMES_WEBUI_STATE_DIR"]), json.loads(payload))
        encoded = json.dumps(result, ensure_ascii=False).encode()
        require(len(encoded) <= LIMIT)
        sys.stdout.buffer.write(encoded)
    except (OSError, LookupError, TypeError, ValueError, RecursionError, OverflowError):
        sys.exit("Topics refused: check binding, format, size and message references")
