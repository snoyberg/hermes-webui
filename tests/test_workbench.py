import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from api.workbench import publish, read_panel

SID = "abbacafe1234"
PROFILE = "sample"
DATA = {"attention": ["<script>"], "active": [], "held": []}


@pytest.fixture
def projection(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_WORKBENCH_SESSION", SID)
    monkeypatch.setenv("HERMES_WORKBENCH_PROFILE", PROFILE)
    directory = tmp_path / "sessions"
    directory.mkdir()
    source = directory / (SID + ".json")
    source.write_text(json.dumps(dict(session_id=SID, created_at=1, profile=PROFILE, messages=[])))
    original = source.read_bytes()
    yield tmp_path
    assert source.read_bytes() == original


def test_private_replace(projection, monkeypatch):
    assert read_panel(projection, SID, PROFILE) is None
    mask = os.umask(0)
    try:
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i: publish(projection, SID, PROFILE, dict(DATA, active=[str(i)])), range(12)))
    finally:
        os.umask(mask)
    result = read_panel(projection, SID, PROFILE)
    assert result and result["attention"] == DATA["attention"]
    assert read_panel(projection, SID, "other") is None
    assert read_panel(projection, "111111111111", PROFILE) is None
    path = projection / "workbench.json"
    assert path.stat().st_mode & 0o777 == 0o600
    record = json.loads(path.read_bytes())
    record["owner"][2] = 99
    path.write_text(json.dumps(record))
    assert read_panel(projection, SID, PROFILE) is None
    publish(projection, SID, PROFILE, DATA)
    monkeypatch.delenv("HERMES_WORKBENCH_SESSION")
    assert read_panel(projection, SID, PROFILE) is None
    with pytest.raises(ValueError):
        publish(projection, SID, PROFILE, DATA)


@pytest.mark.parametrize("invalid", [{}, dict(DATA, task_id=2), dict(DATA, active="not an array"),
                                    dict(DATA, held=[None]), dict(DATA, held=["x"] * 9),
                                    dict(DATA, held=["x" * 241]), dict(DATA, attention=["one\ntwo"])])
def test_reject_before_replace(projection, invalid):
    publish(projection, SID, PROFILE, DATA)
    before = read_panel(projection, SID, PROFILE)
    assert before
    with pytest.raises(ValueError):
        publish(projection, SID, PROFILE, invalid)
    assert read_panel(projection, SID, PROFILE) == before


def test_unsafe_files(projection):
    path = projection / "workbench.json"
    publish(projection, SID, PROFILE, DATA)
    path.chmod(0o644)
    assert not read_panel(projection, SID, PROFILE)
    with pytest.raises(ValueError):
        publish(projection, SID, PROFILE, DATA)
    path.unlink()
    path.symlink_to(projection / "missing")
    assert not read_panel(projection, SID, PROFILE)
    with pytest.raises(ValueError):
        publish(projection, SID, PROFILE, DATA)
    with pytest.raises(ValueError):
        publish(projection, "../" + SID, PROFILE, DATA)
