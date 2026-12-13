"""Read-only, explicitly configured adapter for the local Items CLI."""
import json
import os
import subprocess
from pathlib import Path

from api.workbench import target


def configuration():
    binary = os.getenv("HERMES_ITEMS_BINARY", "")
    store = os.getenv("HERMES_ITEMS_STORE", "")
    if not binary or not store or not Path(binary).is_absolute() or not Path(store).is_absolute():
        raise ValueError("Items unavailable")
    return binary, store


def _bound_configuration(root, sid, profile):
    binary, store = configuration()
    try:
        target(root, sid, profile, metadata_only=True)
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("Items unavailable") from exc
    return binary, store


def enabled(root, sid, profile):
    try:
        _bound_configuration(root, sid, profile)
    except ValueError:
        return False
    return True


def read(root, sid, profile, item_id):
    binary, store = _bound_configuration(root, sid, profile)
    if item_id is not None and (type(item_id) is not int or not 0 < item_id < 2**63):
        raise ValueError("Items unavailable")
    request = {"op": "tree"} if item_id is None else {"op": "inspect", "item_id": item_id}
    try:
        result = subprocess.run([binary, "items", "--store", store], input=json.dumps(request),
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=5, check=True)
        value = json.loads(result.stdout)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError) as exc:
        raise ValueError("Items unavailable") from exc
