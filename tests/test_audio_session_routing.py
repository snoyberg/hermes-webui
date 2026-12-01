"""Execute real capture and TTS helpers; physical iPhone routing is a device gate."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="node is required")
@pytest.mark.parametrize("scenario", [
    "cycles", "transcribe", "error", "start-error", "permission-error",
    "cancel", "stale", "stop-pending", "speech", "speech-continuity",
    "speech-start-error", "voice-mode", "voice-send", "voice-delayed", "voice-recovery", "unsupported", "rejected", "setter-rejected",
])
def test_audio_session_capture_to_playback(scenario):
    result = subprocess.run(
        [NODE, str(ROOT / "tests/audio_session_routing.cjs"), str(ROOT), scenario],
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
