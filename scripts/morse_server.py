#!/usr/bin/env python3
"""Morse code trainer/quiz. Runs standalone (port 8766) — separate from production_server.py
since this is a different domain (tone synthesis + a chat loop, not TTS podcast production)
with its own persistent state. Two distinct modes:

  Quiz  — one item, no answer given, a typed reply is expected and graded; feeds the adaptive
          difficulty tracker.
  Train — one or more items back-to-back, each item's audio followed (after a pause) by a
          spoken TTS reveal of the answer; listen-and-learn, no reply expected, not graded.

pve CT 216 version: Matrix credentials and room come from /etc/castapod.env
(MATRIX_HOMESERVER / MATRIX_TOKEN / MORSE_MATRIX_ROOM), spoken answers use the Linux TTS
(tts_qwen3_cli.py) and Whisper (transcribe.py), and every spoken answer is cached in
answers/ once it passes QA — the item bank is fixed, so each answer is only rendered once.

Endpoints:
  POST /morse/quiz        {"category": optional, "difficulty": optional}
                           -> sends one ungraded-audio item, tracks it pending
  POST /morse/quiz/grade  {"response": "...", "question_id": optional}
                           -> grades against the oldest (or specified) pending item
  POST /morse/train        {"category": optional, "difficulty": optional, "count": optional (default 5, max 20)}
                           -> sends a training session: item -> pause -> spoken answer, repeated
  GET  /morse/pending      -> list of outstanding (ungraded) quiz items
  GET  /morse/stats        -> per-category/difficulty accuracy and current difficulty level
  POST /morse/prewarm      -> render and cache every spoken answer in the background
"""

import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402

WORKSPACE = Path(config._env("MORSE_WORKSPACE", "/opt/castapod/workspace/morse-trainer"))
ITEMS_FILE = WORKSPACE / "items.json"
STATS_FILE = WORKSPACE / "stats.json"
PENDING_FILE = WORKSPACE / "pending.json"
CLIPS_DIR = WORKSPACE / "clips"
ANSWERS_DIR = WORKSPACE / "answers"
MATRIX_ROOM = config._env("MORSE_MATRIX_ROOM", "")
STATE_LOCK = threading.Lock()  # pending/stats files are read-modify-write

CATEGORIES = ["letter", "abbreviation", "word", "sentence"]
DIFFICULTIES = ["easy", "medium", "hard"]

MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.",
    "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..",
    "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
}

SAMPLE_RATE = 24000
TONE_HZ = 700
WPM = 18  # standard-ish training speed


def morse_tone(text: str) -> np.ndarray:
    """Standard PARIS timing: unit = 1.2/WPM seconds. dit=1u, dah=3u, intra-char gap=1u,
    inter-char gap=3u, inter-word gap=7u."""
    unit = 1.2 / WPM
    silence = lambda secs: np.zeros(int(secs * SAMPLE_RATE), dtype=np.float32)

    def tone(secs):
        t = np.linspace(0, secs, int(secs * SAMPLE_RATE), endpoint=False)
        wave = 0.5 * np.sin(2 * np.pi * TONE_HZ * t)
        # short fade in/out to avoid clicks
        fade = min(int(0.005 * SAMPLE_RATE), len(wave) // 4) or 1
        wave[:fade] *= np.linspace(0, 1, fade)
        wave[-fade:] *= np.linspace(1, 0, fade)
        return wave.astype(np.float32)

    dit, dah = tone(unit), tone(3 * unit)
    intra_gap, inter_char_gap, word_gap = silence(unit), silence(3 * unit), silence(7 * unit)

    parts = []
    for word in text.upper().split(" "):
        for i, ch in enumerate(word):
            code = MORSE.get(ch)
            if not code:
                continue
            for j, sym in enumerate(code):
                parts.append(dit if sym == "." else dah)
                if j < len(code) - 1:
                    parts.append(intra_gap)
            if i < len(word) - 1:
                parts.append(inter_char_gap)
        parts.append(word_gap)
    if not parts:
        parts = [silence(0.1)]
    return np.concatenate(parts)


def load_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def default_stats():
    return {
        cat: {"current_difficulty": "easy",
              "history": {d: {"correct": 0, "total": 0, "recent": []} for d in DIFFICULTIES}}
        for cat in CATEGORIES
    }


def choose_category(stats):
    # Weight toward categories with fewer total attempts, so coverage stays roughly even.
    totals = {}
    for cat in CATEGORIES:
        totals[cat] = sum(stats[cat]["history"][d]["total"] for d in DIFFICULTIES)
    max_total = max(totals.values(), default=0)
    weights = [(max_total - totals[cat] + 1) for cat in CATEGORIES]
    return random.choices(CATEGORIES, weights=weights, k=1)[0]


def adjust_difficulty(stats, category):
    """After grading: escalate on a clean recent streak at the current level, back off on
    a rough patch. 'recent' is a rolling window of the last 5 correct/incorrect bools."""
    diffs = stats[category]["history"]
    current = stats[category]["current_difficulty"]
    recent = diffs[current]["recent"][-5:]
    if len(recent) >= 4 and sum(recent) / len(recent) >= 0.8:
        idx = DIFFICULTIES.index(current)
        if idx < len(DIFFICULTIES) - 1:
            stats[category]["current_difficulty"] = DIFFICULTIES[idx + 1]
            diffs[current]["recent"] = []
    elif len(recent) >= 4 and sum(recent) / len(recent) <= 0.4:
        idx = DIFFICULTIES.index(current)
        if idx > 0:
            stats[category]["current_difficulty"] = DIFFICULTIES[idx - 1]
            diffs[current]["recent"] = []


def pick_item(items, category, difficulty, avoid=None):
    pool = items[category][difficulty]
    choices = [i for i in pool if i != avoid] or pool
    return random.choice(choices)


def normalize_answer(text: str) -> str:
    return re.sub(r"[^A-Z0-9 ]", "", text.upper()).strip()


def answers_match(expected: str, given: str) -> bool:
    e, g = normalize_answer(expected), normalize_answer(given)
    e = re.sub(r"\s+", " ", e)
    g = re.sub(r"\s+", " ", g)
    if e == g:
        return True
    # Sentences: allow minor slip-ups — match if word-level overlap is high.
    if " " in e:
        e_words, g_words = e.split(), g.split()
        if not e_words:
            return False
        overlap = sum(1 for w in e_words if w in g_words)
        return overlap / len(e_words) >= 0.8
    return False


def _matrix_ready(room_id):
    if not (config.MATRIX_HOMESERVER and config.MATRIX_TOKEN and room_id):
        raise RuntimeError("Matrix is not configured (MATRIX_HOMESERVER / MATRIX_TOKEN / "
                           "MORSE_MATRIX_ROOM in /etc/castapod.env)")
    return config.MATRIX_HOMESERVER.rstrip("/"), config.MATRIX_TOKEN


def matrix_send_text(room_id: str, text: str):
    homeserver, token = _matrix_ready(room_id)
    body = json.dumps({"msgtype": "m.text", "body": text}).encode()
    url = (f"{homeserver}/_matrix/client/v3/rooms/{urllib.parse.quote(room_id, safe='')}"
           f"/send/m.room.message/morse-{uuid.uuid4().hex}")
    req = urllib.request.Request(url, data=body, method="PUT",
                                  headers={"Content-Type": "application/json",
                                           "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def matrix_send_audio(room_id: str, wav_path: Path, body_text: str):
    homeserver, token = _matrix_ready(room_id)
    audio_bytes = wav_path.read_bytes()
    upload_url = (f"{homeserver}/_matrix/media/v3/upload"
                  f"?filename={urllib.parse.quote(wav_path.name)}")
    req = urllib.request.Request(upload_url, data=audio_bytes, method="POST",
                                  headers={"Content-Type": "audio/wav",
                                           "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        mxc = json.loads(resp.read())["content_uri"]

    info = sf.info(str(wav_path))
    duration_ms = int(info.frames / info.samplerate * 1000)
    body = json.dumps({
        "msgtype": "m.audio", "body": body_text, "url": mxc,
        "info": {"mimetype": "audio/wav", "size": len(audio_bytes), "duration": duration_ms},
    }).encode()
    send_url = (f"{homeserver}/_matrix/client/v3/rooms/{urllib.parse.quote(room_id, safe='')}"
                f"/send/m.room.message/morse-audio-{uuid.uuid4().hex}")
    req = urllib.request.Request(send_url, data=body, method="PUT",
                                  headers={"Content-Type": "application/json",
                                           "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


VENV_PY = config.VENV_PY
SCRIPTS = Path(__file__).resolve().parent
TTS_SCRIPT = SCRIPTS / "tts_qwen3_cli.py"

# Plain/neutral — the podcast pipeline's default "energetic host" instruct made even a bare
# single letter come out dramatic and over-enunciated (closer to sounding out the phonetic
# sound than just stating the letter name).
ANSWER_INSTRUCT = (
    "Plain, neutral, matter-of-fact voice. State the word or letter simply and directly, "
    "like reading a single flashcard answer out loud — no drama, no excitement, no "
    "storytelling energy, no exaggerated emphasis."
)

ABBREVIATION_DEFINITIONS = {
    "CQ": "CQ means calling any station.",
    "DE": "DE means from, and comes right before your call sign.",
    "K": "K means go ahead, or over.",
    "R": "R means received, or roger.",
    "73": "Seventy-three means best regards.",
    "QTH": "QTH means my location.",
    "QRZ": "QRZ means who is calling me.",
    "QSL": "QSL means I confirm receipt.",
    "RST": "RST is a signal report covering readability, strength, and tone.",
    "88": "Eighty-eight means love and kisses.",
    "GM": "GM means good morning.",
    "GA": "GA means good afternoon.",
    "GE": "GE means good evening.",
    "QRM": "QRM means interference from other stations.",
    "QRN": "QRN means interference from static.",
    "QSY": "QSY means change frequency.",
    "QRP": "QRP means low power operation.",
    "WX": "WX means weather.",
    "AR": "AR means end of message.",
    "SK": "SK means end of contact.",
    "BK": "BK means break, go ahead.",
    "HW": "HW means how do you copy.",
}


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=kw.pop("timeout", 60), **kw)


def qa_answer_audio(expected_text: str, wav_path: Path) -> bool:
    """Whisper transcribe-back check, same idea as the podcast pipeline's QA — a short answer
    clip can mispronounce just as easily as a full episode script."""
    wav16 = wav_path.with_name(wav_path.stem + "_16k.wav")
    run(["ffmpeg", "-y", "-i", str(wav_path), "-ar", "16000", "-ac", "1",
         "-c:a", "pcm_s16le", str(wav16), "-loglevel", "error"])
    transcript_path = wav_path.with_name(wav_path.stem + "_transcript.txt")
    run([str(VENV_PY), str(SCRIPTS / "transcribe.py"), "--audio", str(wav16),
         "--out", str(transcript_path)], timeout=600)
    transcript = transcript_path.read_text() if transcript_path.exists() else ""
    wav16.unlink(missing_ok=True)
    transcript_path.unlink(missing_ok=True)

    def norm(t):
        t = t.replace("’", "'").replace("‘", "'").replace("-", " ")
        return set(re.findall(r"[a-z0-9']+", t.lower()))

    expected_words = norm(expected_text)
    if not expected_words:
        return True
    got_words = norm(transcript)
    overlap = len(expected_words & got_words) / len(expected_words)
    return overlap >= 0.8


def answer_texts(item: str, category: str) -> list:
    """Every spoken form an item can take (bare item, plus a definition for abbreviations)."""
    texts = [item]
    if category == "abbreviation" and item in ABBREVIATION_DEFINITIONS:
        texts.append(ABBREVIATION_DEFINITIONS[item])
    return texts


def cached_answer_path(text: str) -> Path:
    key = hashlib.sha1(f"{text}\n{ANSWER_INSTRUCT}".encode()).hexdigest()[:16]
    return ANSWERS_DIR / f"{key}.wav"


def render_answer(text: str) -> bool:
    """Render text into the answer cache; True if it passed QA (failed renders aren't
    cached, so the next request tries again)."""
    out = cached_answer_path(text)
    if out.exists():
        return True
    ANSWERS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.wav")
    for attempt in range(2):
        r = subprocess.run(
            [str(VENV_PY), str(TTS_SCRIPT), "--text", text, "--instruct", ANSWER_INSTRUCT,
             "--output", str(tmp)],
            capture_output=True, text=True, timeout=1800,
        )
        if r.returncode != 0:
            raise RuntimeError(f"tts_qwen3_cli.py failed: {r.stderr[-1000:]}")
        if qa_answer_audio(text, tmp):
            tmp.rename(out)
            return True
    return False


def synthesize_answer_voice(item: str, category: str, out_wav: Path):
    text = item
    if category == "abbreviation" and item in ABBREVIATION_DEFINITIONS and random.random() < 0.5:
        text = ABBREVIATION_DEFINITIONS[item]
    if not render_answer(text) and text != item:
        # The definition sentence failed QA twice — fall back to just the bare item,
        # which is shorter and less likely to trip on a rare word.
        text = item
        render_answer(text)
    cached = cached_answer_path(text)
    if cached.exists():
        shutil.copyfile(cached, out_wav)
    else:
        # Even the bare item failed QA twice: send the last render rather than blocking
        # the whole training session over one item.
        shutil.copyfile(cached.with_suffix(".tmp.wav"), out_wav)


PREWARM = {"running": False, "done": 0, "total": 0, "failed": []}


def prewarm_all():
    items = load_json(ITEMS_FILE, {})
    texts = sorted({t for cat, levels in items.items() for pool in levels.values()
                    for item in pool for t in answer_texts(item, cat)})
    PREWARM.update(running=True, done=0, total=len(texts), failed=[])
    try:
        for t in texts:
            try:
                if not render_answer(t):
                    PREWARM["failed"].append(t)
            except Exception as e:
                PREWARM["failed"].append(f"{t} ({e})")
            PREWARM["done"] += 1
    finally:
        PREWARM["running"] = False


def send_training_item(item: str, category: str, index: int, total: int):
    """Send one item as two separate Matrix messages — the morse audio, then (after it's
    fully sent) the spoken answer — rather than one clip with a silent pause baked in. A
    combined clip measured out correctly (morse + pause + real, audible speech + gap), but a
    multi-second silent gap inside one voice message reads as 'playback ended' to a listener
    and gets stopped before the reveal plays. Separate messages remove that ambiguity."""
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)

    morse_wav = CLIPS_DIR / f"train-{int(time.time()*1000)}-{index}-q.wav"
    sf.write(morse_wav, morse_tone(item), SAMPLE_RATE)
    matrix_send_audio(MATRIX_ROOM, morse_wav, f"Item {index}/{total} — what does this say?")
    morse_wav.unlink(missing_ok=True)

    answer_wav = CLIPS_DIR / f"train-{int(time.time()*1000)}-{index}-a.wav"
    synthesize_answer_voice(item, category, answer_wav)
    matrix_send_audio(MATRIX_ROOM, answer_wav, f"Item {index}/{total} answer")
    answer_wav.unlink(missing_ok=True)


class Handler(BaseHTTPRequestHandler):
    def _json(self, status, payload):
        body = json.dumps(payload, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length)) if length else {}

    def log_message(self, fmt, *args):
        print(f"[morse_server] {self.address_string()} {fmt % args}", flush=True)

    def do_GET(self):
        if self.path == "/morse/pending":
            return self._json(200, load_json(PENDING_FILE, []))
        if self.path == "/morse/stats":
            return self._json(200, load_json(STATS_FILE, default_stats()))
        if self.path == "/morse/prewarm":
            return self._json(200, PREWARM)
        self._json(404, {"error": "not found"})

    def do_POST(self):
        body = self._read_body()
        try:
            if self.path == "/morse/quiz":
                with STATE_LOCK:
                    return self._json(200, self.send_quiz(body))
            if self.path == "/morse/quiz/grade":
                with STATE_LOCK:
                    return self._json(200, self.grade(body))
            if self.path == "/morse/prewarm":
                if not PREWARM["running"]:
                    threading.Thread(target=prewarm_all, daemon=True).start()
                return self._json(202, {"started": True})
            if self.path == "/morse/train":
                return self._json(200, self.send_training(body))
            self._json(404, {"error": "not found"})
        except Exception as e:
            self._json(500, {"error": str(e)})

    def send_quiz(self, body):
        items = load_json(ITEMS_FILE, {})
        stats = load_json(STATS_FILE, default_stats())
        pending = load_json(PENDING_FILE, [])

        category = body.get("category") or choose_category(stats)
        if category not in CATEGORIES:
            raise ValueError(f"unknown category {category}, must be one of {CATEGORIES}")
        difficulty = body.get("difficulty") or stats[category]["current_difficulty"]
        last_for_cat = next((p["item"] for p in reversed(pending) if p["category"] == category), None)
        item = pick_item(items, category, difficulty, avoid=last_for_cat)

        CLIPS_DIR.mkdir(parents=True, exist_ok=True)
        clip_path = CLIPS_DIR / f"{int(time.time()*1000)}.wav"
        audio = morse_tone(item)
        sf.write(clip_path, audio, SAMPLE_RATE)

        qid = f"q{int(time.time()*1000)}"
        pending.append({
            "id": qid, "item": item, "category": category, "difficulty": difficulty,
            "sent_at": time.time(),
        })
        save_json(PENDING_FILE, pending)

        label = {"letter": "a letter", "abbreviation": "a ham abbreviation",
                  "word": "a word", "sentence": "a sentence"}[category]
        matrix_send_audio(MATRIX_ROOM, clip_path,
                           f"Morse quiz ({difficulty}, {label}) — what does this say?")
        return {"question_id": qid, "category": category, "difficulty": difficulty}

    def grade(self, body):
        response = body.get("response", "")
        qid = body.get("question_id")
        pending = load_json(PENDING_FILE, [])
        if not pending:
            return {"graded": False, "reason": "no pending question"}

        if qid:
            match = next((p for p in pending if p["id"] == qid), None)
        else:
            match = pending[0]  # oldest first (FIFO) when unspecified
        if not match:
            return {"graded": False, "reason": f"no pending question with id {qid}"}

        correct = answers_match(match["item"], response)
        stats = load_json(STATS_FILE, default_stats())
        hist = stats[match["category"]]["history"][match["difficulty"]]
        hist["total"] += 1
        hist["correct"] += int(correct)
        hist["recent"].append(correct)
        hist["recent"] = hist["recent"][-10:]
        adjust_difficulty(stats, match["category"])
        save_json(STATS_FILE, stats)

        pending = [p for p in pending if p["id"] != match["id"]]
        save_json(PENDING_FILE, pending)

        return {
            "graded": True, "correct": correct, "expected": match["item"],
            "category": match["category"], "difficulty": match["difficulty"],
            "new_difficulty": stats[match["category"]]["current_difficulty"],
        }

    def send_training(self, body):
        """Listen-and-learn mode: no reply expected, no grading. Each item is sent as two
        separate Matrix messages — the morse audio, then the spoken answer — one item at a
        time, for one or more items."""
        items_bank = load_json(ITEMS_FILE, {})
        stats = load_json(STATS_FILE, default_stats())

        category = body.get("category") or choose_category(stats)
        if category not in CATEGORIES:
            raise ValueError(f"unknown category {category}, must be one of {CATEGORIES}")
        difficulty = body.get("difficulty") or stats[category]["current_difficulty"]
        count = max(1, min(int(body.get("count", 5)), 20))

        chosen, last = [], None
        for _ in range(count):
            item = pick_item(items_bank, category, difficulty, avoid=last)
            chosen.append(item)
            last = item

        for i, item in enumerate(chosen, start=1):
            send_training_item(item, category, i, count)

        return {"category": category, "difficulty": difficulty, "count": count, "items": chosen}


if __name__ == "__main__":
    port = int(config._env("MORSE_PORT", "8766"))
    server = ThreadingHTTPServer((config.BIND, port), Handler)
    print(f"morse_server listening on http://{config.BIND}:{port}", flush=True)
    server.serve_forever()
