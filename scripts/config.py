"""Runtime settings for the castapod pipeline on pve CT 216 (Linux).

Everything can be overridden with environment variables (systemd EnvironmentFile
/etc/castapod.env). API keys come from /root/.castapod-keys and are never logged.
"""

import os
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


CASTAPOD = Path(_env("CASTAPOD_HOME", "/opt/castapod/app"))
VENV_PY = Path(_env("CASTAPOD_PYTHON", "/opt/castapod/venv/bin/python"))
WORKSPACE = Path(_env("CASTAPOD_WORKSPACE", "/opt/castapod/workspace/podcast-agent"))
EPISODES_DIR = WORKSPACE / "episodes"
CHAPTER_0 = WORKSPACE / "CHAPTER_0.md"

# LM Studio runs on the Mac. After the colo move this address goes through the home
# Orange Pi gateway instead of the LAN; only the URL changes.
LM_STUDIO_URL = _env("LM_STUDIO_URL", "http://172.16.17.134:1234/v1/chat/completions")
LM_STUDIO_MODEL = _env("LM_STUDIO_MODEL", "google/gemma-4-12b-qat")

# Public publishing point: DO Spaces bucket behind https://podcast.thefile.place
PUBLIC_BASE_URL = _env("PUBLIC_BASE_URL", "https://podcast.thefile.place").rstrip("/")
FEED_NAME = _env("FEED_NAME", "feed.xml")
FEED_URL = f"{PUBLIC_BASE_URL}/{FEED_NAME}"
POD_RCLONE = _env("POD_RCLONE", "/usr/local/bin/pod-rclone")
S3_KEY_FILE = Path(_env("S3_KEY_FILE", "/root/.podcast-s3"))

WHISPER_MODEL = _env("WHISPER_MODEL", "openai/whisper-small.en")
TTS_THREADS = int(_env("TTS_THREADS", str(os.cpu_count() or 4)))
# Text pieces rendered together in one batch. CPU decoding is memory-bound, so a batch
# renders several pieces in about the time of one. Measured on CT 216 (16 threads):
# one at a time 6.7x real time, batched 3.5x (2026-11-07).
TTS_BATCH = int(_env("TTS_BATCH", "8"))

BRAVE_API_KEY = os.environ.get("BRAVE_API_KEY", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_IMAGE_MODEL = _env("OPENAI_IMAGE_MODEL", "gpt-image-1")

# Matrix notifications are optional: set all three to enable.
MATRIX_HOMESERVER = os.environ.get("MATRIX_HOMESERVER", "")
MATRIX_TOKEN = os.environ.get("MATRIX_TOKEN", "")
MATRIX_ROOM = os.environ.get("MATRIX_ROOM", "")

BIND = _env("CASTAPOD_BIND", "0.0.0.0")
PORT = int(_env("CASTAPOD_PORT", "8765"))

SERIES_TITLE = _env("SERIES_TITLE", "The Hidden Skeleton")
