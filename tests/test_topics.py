import json
import os
import time

import pytest

from api import workbench

SID = "acdc1234beef"


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_WORKBENCH_SESSION", SID)
    monkeypatch.setenv("HERMES_WORKBENCH_PROFILE", "default")
    owner = dict(session_id=SID, profile="default", created_at=123)
    source = tmp_path / "sessions" / (SID + ".json")
    source.parent.mkdir()
    source.write_text(json.dumps(dict(owner, messages=[dict(role="user", content="Hello")])))
    topic = dict(id="room", title="Room", state="Active", summary="Reserved",
                 projects=["Library / Group", "Events"], request="Find room", approved="Check",
                 proposed="Book", work=[], evidence=["Called"], links=["https://example.org"], messages=[0])
    data = dict(owner, updated_at=time.time(), topics=[topic])
    return tmp_path, data


def test_project_briefs(snapshot):
    from api import topics
    root, data = snapshot
    project = dict(id="books", path="Library", summary="Coordinate meetings", request="Plan",
                   approved="Budget", proposed="Room", work=["Call"], evidence=["Receipt"])
    child = dict(project, id="reading", path="Library / Group")
    data["projects"] = [project, child]
    record = topics.stamp(root, data)
    path = root / "topics.json"
    path.write_text(json.dumps(record))
    path.chmod(0o600)
    result = topics.read(root, SID, "default")
    assert result and result["projects"] == [project, child]
    for bad in (None, [project, dict(child, id="books")], [project, dict(child, path="Library")],
                [dict(child, path="Library / ")], [dict(child, work="Call")], [dict(child, id="")],
                [dict(child, evidence=[False])], [dict(child, extra=True)], [{}]):
        path.write_text(json.dumps(dict(record, projects=bad)))
        assert topics.read(root, SID, "default") is None


def test_bound_projection(snapshot):
    root, data = snapshot
    from api import topics
    path = root / "topics.json"
    stamped = topics.stamp(root, data)
    path.write_text(json.dumps(stamped))
    path.chmod(0o600)
    result = topics.read(root, SID, "default")
    assert result is not None
    assert result["topics"] == data["topics"]
    assert len(result["message_hashes"]["0"]) == 64
    assert "Hello" not in path.read_text()
    assert topics.read(root, SID, "other") is None
    assert topics.read(root, "dddddddddddd", "default") is None
    assert workbench.read_panel(root, SID, "default") is None
    path.chmod(0o644)
    assert topics.read(root, SID, "default") is None
    path.chmod(0o600)
    os.link(path, root / "alias")
    assert topics.read(root, SID, "default") is None


@pytest.mark.parametrize("bad", [dict(state="Closed"), dict(messages=[True]), dict(messages=[-1]),
                                 dict(links=["javascript:alert(1)"]), dict(links=["https://a@b"]),
                                 dict(evidence="oops"), dict(projects=["Foo / "]), dict(extra=True)])
def test_invalid_snapshot(snapshot, bad):
    from api import topics
    root, data = snapshot
    record = topics.stamp(root, data)
    record["topics"][0].update(bad)
    path = root / "topics.json"
    path.write_text(json.dumps(record))
    path.chmod(0o600)
    assert topics.read(root, SID, "default") is None


def test_fail_closed(snapshot):
    from api import topics
    root, data = snapshot
    path = root / "topics.json"
    stamped = topics.stamp(root, data)
    for record in (data, dict(stamped, created_at=999), dict(stamped, message_hashes={}),
                   dict(stamped, updated_at=time.time()+600), dict(stamped, topics=data["topics"]*2)):
        path.write_text(json.dumps(record))
        path.chmod(0o600)
        assert topics.read(root, SID, "default") is None
    path.write_text("x" * (topics.LIMIT + 1))
    assert topics.read(root, SID, "default") is None
    path.unlink()
    other = root / "other"
    other.write_text(json.dumps(stamped))
    other.chmod(0o600)
    path.symlink_to(other)
    assert topics.read(root, SID, "default") is None
