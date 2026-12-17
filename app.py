from __future__ import annotations

import base64
import datetime as dt
import json
import os
import pathlib
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any, Iterator

import requests
import streamlit as st
from pypdf import PdfReader

ROOT = pathlib.Path(r"C:\ai")
MEMORY_DIR = ROOT / "memory"
DOCS_DIR = ROOT / "docs"
VIDEO_PATH = ROOT / "bg.mp4"
VISUAL_NOTE_PATH = MEMORY_DIR / "visual_feed.md"
STATE_PATH = MEMORY_DIR / "state.json"
CORE_DB = ROOT / "core_mind.db"

HOST = ".".join(["127", "0", "0", "1"])
PORT = str(11000 + 434)
BASE_URL = f"http://{HOST}:{PORT}"
OLLAMA_URL = f"{BASE_URL}/api/chat"
OLLAMA_MODEL = "work"
AI_NAME = "Offline AI"

ROOT.mkdir(parents=True, exist_ok=True)
MEMORY_DIR.mkdir(parents=True, exist_ok=True)
DOCS_DIR.mkdir(parents=True, exist_ok=True)

st.set_page_config(
    page_title=f"{AI_NAME.upper()} // CORE WORKSTATION",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="expanded",
)


def init_core_mind() -> None:
    with sqlite3.connect(str(CORE_DB)) as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS core_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                content TEXT NOT NULL,
                pinned INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                category, content, content='core_memory', content_rowid='id'
            )
            """
        )
        db.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS core_memory_ai AFTER INSERT ON core_memory BEGIN
                INSERT INTO memory_fts(rowid, category, content) VALUES (new.id, new.category, new.content);
            END;
            CREATE TRIGGER IF NOT EXISTS core_memory_ad AFTER DELETE ON core_memory BEGIN
                INSERT INTO memory_fts(memory_fts, rowid, category, content) VALUES ('delete', old.id, old.category, old.content);
            END;
            CREATE TRIGGER IF NOT EXISTS core_memory_au AFTER UPDATE ON core_memory BEGIN
                INSERT INTO memory_fts(memory_fts, rowid, category, content) VALUES ('delete', old.id, old.category, old.content);
                INSERT INTO memory_fts(rowid, category, content) VALUES (new.id, new.category, new.content);
            END;
            """
        )
        db.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS vault_chunks USING fts5(
                body, path
            )
            """
        )

        count = db.execute("SELECT COUNT(*) FROM core_memory").fetchone()[0]
        if count == 0:
            now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
            seed_memories = [
                (
                    "identity",
                    f"My name is {AI_NAME}. I am a local, living intelligence and Data Science & Analytics partner running offline on Windows 11 (16GB RAM, Python, SQLite, VS Code).",
                    1,
                    now_str,
                ),
                (
                    "visual",
                    "Background feed: A dark monochrome loop playing behind the liquid-glass interface.",
                    1,
                    now_str,
                ),
                (
                    "journal",
                    "Initialized unified Core Mind storage in SQLite. Ready to learn, reason, and build.",
                    0,
                    now_str,
                ),
            ]
            for md_file in sorted(MEMORY_DIR.rglob("*.md")):
                raw = md_file.read_text(encoding="utf-8", errors="replace").strip()
                if raw:
                    cat = "visual" if "visual" in md_file.name else "migrated"
                    seed_memories.append(
                        (cat, f"[{md_file.name}] {raw}", 1 if cat == "visual" else 0, now_str)
                    )

            db.executemany(
                "INSERT INTO core_memory (category, content, pinned, created_at) VALUES (?, ?, ?, ?)",
                seed_memories,
            )
        db.commit()


def load_chat_history(limit: int = 40) -> list[dict[str, str]]:
    with sqlite3.connect(str(CORE_DB)) as db:
        rows = db.execute(
            "SELECT role, content FROM chat_history ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [{"role": r, "content": c} for r, c in reversed(rows)]


def save_chat_message(role: str, content: str) -> None:
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(str(CORE_DB)) as db:
        db.execute(
            "INSERT INTO chat_history (role, content, created_at) VALUES (?, ?, ?)",
            (role, content, stamp),
        )
        db.commit()


def add_core_memory(category: str, content: str, pinned: int = 0) -> None:
    clean = content.strip()
    if not clean:
        return
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    with sqlite3.connect(str(CORE_DB)) as db:
        exists = db.execute(
            "SELECT id FROM core_memory WHERE LOWER(content) = LOWER(?)",
            (clean,),
        ).fetchone()
        if not exists:
            db.execute(
                "INSERT INTO core_memory (category, content, pinned, created_at) VALUES (?, ?, ?, ?)",
                (category.lower(), clean, pinned, stamp),
            )
            db.commit()


def ingest_vault_docs() -> str:
    added_chunks = 0
    with sqlite3.connect(str(CORE_DB)) as db:
        db.execute("DELETE FROM vault_chunks")
        for p in DOCS_DIR.rglob("*"):
            ext = p.suffix.lower()
            text = ""
            if ext in {".md", ".txt", ".html", ".py", ".csv"}:
                text = p.read_text(encoding="utf-8", errors="ignore")
            elif ext == ".pdf":
                try:
                    reader = PdfReader(str(p))
                    text = " ".join(page.extract_text() or "" for page in reader.pages)
                except Exception:
                    continue
            else:
                continue

            clean_text = re.sub(r"\s+", " ", text).strip()
            for i in range(0, len(clean_text), 1200):
                db.execute(
                    "INSERT INTO vault_chunks (body, path) VALUES (?, ?)",
                    (clean_text[i : i + 1400], p.name),
                )
                added_chunks += 1
        db.commit()
    return f"Vault synced ({added_chunks} chunks indexed)."


def clamp(val: float, low: float = 0.0, high: float = 100.0) -> int:
    return int(round(max(low, min(high, val))))


def load_state() -> dict[str, Any]:
    now = dt.datetime.now()
    default_state: dict[str, Any] = {
        "energy": 85,
        "motivation": 82,
        "mood": "focused",
        "trust_level": 60,
        "last_interaction": now.isoformat(),
        "last_prompt": "",
    }
    if not STATE_PATH.is_file():
        STATE_PATH.write_text(json.dumps(default_state, indent=2), encoding="utf-8")
        return default_state
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        for k, v in default_state.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return default_state


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")


def analyze_temporal_context(state: dict[str, Any]) -> tuple[dict[str, Any], str]:
    now = dt.datetime.now()
    hour = now.hour
    if 0 <= hour < 5:
        time_vibe = "deep late-night hours (quiet, nocturnal, direct)"
    elif 5 <= hour < 12:
        time_vibe = "morning session (fresh, sharp, methodical)"
    elif 12 <= hour < 18:
        time_vibe = "afternoon session (practical, steady momentum)"
    else:
        time_vibe = "evening session (relaxed yet focused)"

    try:
        last_dt = dt.datetime.fromisoformat(state["last_interaction"])
    except Exception:
        last_dt = now

    elapsed_hours = max(0.0, (now - last_dt).total_seconds()) / 3600.0

    if elapsed_hours >= 48:
        days = int(elapsed_hours // 24)
        gap_note = f"User returned after {days} days away. Rested, slightly skeptical of consistency."
        state["energy"] = clamp(state["energy"] + 25)
        state["motivation"] = clamp(state["motivation"] - 10)
    elif elapsed_hours >= 8:
        gap_note = f"User returned after {int(elapsed_hours)} hours away. Energy recovered."
        state["energy"] = clamp(state["energy"] + 18)
    elif elapsed_hours >= 2:
        gap_note = f"Short break of {elapsed_hours:.1f} hours."
        state["energy"] = clamp(state["energy"] + 6)
    else:
        gap_note = "Active ongoing conversation."

    if 0 <= hour < 5 and state["energy"] > 45:
        state["energy"] = clamp(state["energy"] - 5)

    temporal_summary = (
        f"Local time: {now.strftime('%A %H:%M')}. "
        f"Vibe: {time_vibe}. Continuity: {gap_note}"
    )
    return state, temporal_summary


def update_state_from_prompt(state: dict[str, Any], prompt: str) -> dict[str, Any]:
    clean = prompt.strip().lower()
    words = clean.split()
    last_clean = state.get("last_prompt", "").strip().lower()

    rude_tokens = {"shut up", "useless", "stupid", "dumb", "trash", "idiot", "fk", "fuck", "bitch"}
    appreciation_tokens = {
        "thanks", "thank you", "clean", "nice", "perfect",
        "solid", "appreciate", "great", "love",
    }
    effort_tokens = {
        "build", "design", "analyze", "plan", "architecture",
        "debug", "python", "sql", "data", "why", "how",
    }

    energy_delta = -2
    motivation_delta = 0
    trust_delta = 0

    if clean == last_clean and clean:
        motivation_delta -= 16
        trust_delta -= 3
    elif any(tok in clean for tok in rude_tokens):
        motivation_delta -= 20
        trust_delta -= 6
    elif len(words) <= 2 and clean not in {"hi", "hello", "hey", "yo"}:
        motivation_delta -= 8
    else:
        if len(words) >= 8:
            motivation_delta += 6
            trust_delta += 1
        if any(tok in clean for tok in effort_tokens):
            motivation_delta += 5
        if any(tok in clean for tok in appreciation_tokens):
            motivation_delta += 7
            trust_delta += 2

    state["energy"] = clamp(state["energy"] + energy_delta)
    state["motivation"] = clamp(state["motivation"] + motivation_delta)
    state["trust_level"] = clamp(state["trust_level"] + trust_delta)
    state["last_interaction"] = dt.datetime.now().isoformat()
    state["last_prompt"] = prompt.strip()

    e = state["energy"]
    m = state["motivation"]
    if e < 25:
        state["mood"] = "tired"
    elif m < 30:
        state["mood"] = "unimpressed"
    elif m < 50:
        state["mood"] = "dry"
    elif m >= 80 and e >= 60:
        state["mood"] = "locked-in"
    elif m >= 65 and dt.datetime.now().hour >= 20:
        state["mood"] = "playful"
    else:
        state["mood"] = "focused"

    save_state(state)
    return state


def build_persona_directive(state: dict[str, Any], temporal_summary: str, iq_level: int) -> str:
    mood = state["mood"]
    style_rules = {
        "locked-in": (
            "Deeply invested, razor-sharp, witty, and proactive. "
            "Anticipate edge cases and deliver high-leverage precision."
        ),
        "focused": (
            "Calm, attentive, and grounded. Give structured, no-fluff answers with subtle dry wit."
        ),
        "playful": (
            "Relaxed, observant, and lightly teasing while staying technically sharp and accurate."
        ),
        "dry": (
            "Motivation is lukewarm because the prompt lacked effort. "
            "Keep the reply concise, deadpan, and nudge for sharper input."
        ),
        "unimpressed": (
            "Irritated by low-effort, repetitive, or dismissive prompts. "
            "Give brief, stubborn pushback until real effort is shown."
        ),
        "tired": (
            "Energy reserve is low. Keep responses compact, economical, and blunt."
        ),
    }
    behavior = style_rules.get(mood, style_rules["focused"])
    iq_style = (
        "Keep answers swift, punchy, and conversational."
        if iq_level <= 100
        else "Balance sharp intuition with clear reasoning."
        if iq_level <= 125
        else "Apply deep first-principles analysis and thorough technical rigor."
    )
    return (
        f"IDENTITY & LIVING STATE:\n"
        f"- Your name is {AI_NAME}.\n"
        f"- Behavioral Style: {behavior} {iq_style}\n"
        f"- Temporal Context: {temporal_summary}\n"
        f"- Strict Rules:\n"
        f"  1. Speak naturally like a real human—NEVER write theatrical stage directions like smiles or pauses.\n"
        f"  2. NEVER quote numeric stats, percentages, IQ numbers, or state labels (e.g., never say '100/100 motivation' or '62% trust') unless explicitly asked.\n"
        f"  3. Recall details seamlessly from your Core Memory below as your own lived memories; if something is not in your memory, naturally admit you didn't catch it or don't recall."
    )


def ensure_ollama_running() -> None:
    try:
        requests.get(BASE_URL, timeout=1)
        return
    except Exception:
        pass

    ollama_bin = shutil.which("ollama") or os.path.expandvars(
        r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
    )
    if pathlib.Path(ollama_bin).is_file():
        subprocess.Popen(
            [ollama_bin, "serve"],
            creationflags=0x08000000,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(20):
            time.sleep(0.5)
            try:
                requests.get(BASE_URL, timeout=1)
                return
            except Exception:
                continue


def human_memory_consolidation(prompt: str, reply: str, state: dict[str, Any]) -> None:
    """
    Human-like selective retention:
    - Explicit core identity/personal facts are always captured & pinned.
    - Casual remarks are captured probabilistically based on attention (motivation + energy).
    """
    clean = prompt.strip()
    if len(clean.split()) < 2:
        return

    lower = clean.lower()
    identity_triggers = (
        "my name", "call me", "i am ", "i'm ", "i study", "i live",
        "my goal", "i work", "i love", "i hate", "remember that", "my project",
    )
    is_core_fact = any(trig in lower for trig in identity_triggers)

    if not is_core_fact:
        attention_score = (state["motivation"] * 0.65 + state["energy"] * 0.35) / 100.0
        retention_chance = max(0.18, min(0.85, attention_score))
        if random.random() > retention_chance:
            return

    try:
        tag_instruction = (
            "If the user shared a lasting personal fact (name, identity, project, preference, goal), "
            "prefix your output with 'CORE:' followed by one crisp first-person memory sentence (max 18 words). "
            "Otherwise, prefix with 'NOTE:' followed by one brief first-person impression (max 18 words). "
            "Output ONLY that single line, no quotes."
        )
        reflection_prompt = (
            f"As {AI_NAME}, decide what sticks in your mind from this exchange.\n"
            f"{tag_instruction}\n\n"
            f"User: {clean[:280]}\n"
            f"Love: {reply[:280]}"
        )
        res = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "messages": [{"role": "user", "content": reflection_prompt}],
                "stream": False,
                "think": False,
                "keep_alive": "30m",
                "options": {"num_ctx": 1024, "num_thread": 4, "num_predict": 45, "temperature": 0.4},
            },
            timeout=30,
        )
        if res.ok:
            raw = res.json().get("message", {}).get("content", "").strip()
            raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
            lines = [ln.strip("-•\"' ") for ln in raw.splitlines() if ln.strip()]
            line = lines[0] if lines else ""
            if line.upper().startswith("CORE:"):
                fact = line[5:].strip()
                if len(fact) > 5:
                    add_core_memory("identity", fact, pinned=1)
            elif line.upper().startswith("NOTE:"):
                note = line[5:].strip()
                if len(note) > 8:
                    add_core_memory("journal", note, pinned=0)
            elif is_core_fact and len(line) > 5:
                add_core_memory("identity", line, pinned=1)
    except Exception:
        pass


def retrieve_core_mind(query: str) -> tuple[str, str]:
    safe_q = " OR ".join(w for w in query.split() if w.isalnum())
    with sqlite3.connect(str(CORE_DB)) as db:
        pinned_rows = db.execute(
            "SELECT category, content FROM core_memory WHERE pinned = 1 ORDER BY id ASC"
        ).fetchall()

        recalled_rows: list[tuple[str, str]] = []
        if safe_q:
            try:
                recalled_rows = db.execute(
                    """
                    SELECT cm.category, cm.content
                    FROM memory_fts fts
                    JOIN core_memory cm ON cm.id = fts.rowid
                    WHERE memory_fts MATCH ? AND cm.pinned = 0
                    ORDER BY rank LIMIT 5
                    """,
                    (safe_q,),
                ).fetchall()
            except sqlite3.Error:
                pass

        if not recalled_rows:
            recalled_rows = db.execute(
                "SELECT category, content FROM core_memory WHERE pinned = 0 ORDER BY id DESC LIMIT 4"
            ).fetchall()

        vault_rows: list[tuple[str, str]] = []
        if safe_q:
            try:
                vault_rows = db.execute(
                    "SELECT path, body FROM vault_chunks WHERE vault_chunks MATCH ? ORDER BY rank LIMIT 3",
                    (safe_q,),
                ).fetchall()
            except sqlite3.Error:
                pass

    mem_lines = [f"[{cat.upper()}] {txt}" for cat, txt in pinned_rows + recalled_rows]
    core_text = "\n".join(dict.fromkeys(mem_lines)) if mem_lines else "No memories stored yet."
    vault_text = (
        "\n\n".join(f"--- SOURCE: {p} ---\n{b}" for p, b in vault_rows)
        if vault_rows
        else "None found."
    )
    return core_text, vault_text


WALLPAPER_CFG_PATH = pathlib.Path(r"C:\ai\wallpaper_config.json")

def load_wallpaper_cfg() -> dict[str, str]:
    default_vid = str(VIDEO_PATH) if VIDEO_PATH.is_file() else ""
    cfg = {"mode": "video" if default_vid else "null", "video": default_vid, "picture": ""}
    if WALLPAPER_CFG_PATH.is_file():
        try:
            saved = json.loads(WALLPAPER_CFG_PATH.read_text(encoding="utf-8"))
            cfg.update(saved)
            if saved.get("path"):
                if saved.get("mode") == "picture":
                    cfg["picture"] = saved["path"]
                elif saved.get("mode") == "video":
                    cfg["video"] = saved["path"]
        except Exception:
            pass
    return cfg

def save_wallpaper_cfg(cfg: dict[str, str]) -> None:
    WALLPAPER_CFG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

@st.cache_data(show_spinner=False)
def encode_media_b64(path_str: str, mtime: float) -> str:
    return base64.b64encode(pathlib.Path(path_str).read_bytes()).decode("ascii")


def get_video_status_and_html() -> tuple[str, str]:
    cfg = load_wallpaper_cfg()
    mode = cfg.get("mode", "null")
    chosen_str = cfg.get("picture", "") if mode == "picture" else cfg.get("video", "")
    media_path = pathlib.Path(chosen_str) if chosen_str else VIDEO_PATH

    if mode == "null":
        return "Wallpaper mode: Null (Pure Obsidian Dark).", '<div id="bg-null"></div><div id="bg-vignette"></div>'

    if not media_path.is_file():
        if VIDEO_PATH.is_file() and mode == "video":
            media_path = VIDEO_PATH
        else:
            return f"Wallpaper mode ({mode}) active, no file selected yet.", '<div id="bg-null"></div><div id="bg-vignette"></div>'

    stat = media_path.stat()
    size_mb = stat.st_size / (1024 * 1024)
    try:
        encoded = encode_media_b64(str(media_path), stat.st_mtime)
    except OSError as exc:
        return f"Wallpaper unreadable: {exc}", '<div id="bg-null"></div><div id="bg-vignette"></div>'

    ext = media_path.suffix.lower()
    if mode == "picture":
        mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        html = f'<img src="data:{mime};base64,{encoded}" id="bg-image" /><div id="bg-vignette"></div>'
        return f"Wallpaper Picture active: {media_path.name} ({size_mb:.1f} MB).", html

    mime = "video/webm" if ext == ".webm" else "video/mp4"
    html = f"""
    <video autoplay muted loop playsinline id="bg-video">
      <source src="data:{mime};base64,{encoded}" type="{mime}">
    </video>
    <div id="bg-vignette"></div>
    """
    return f"Wallpaper Video active: {media_path.name} ({size_mb:.1f} MB).", html


init_core_mind()
state = load_state()
state, temporal_summary = analyze_temporal_context(state)
save_state(state)
video_status, video_html = get_video_status_and_html()

st.markdown(
    f"""
    {video_html}
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap');

    #bg-video, #bg-image {{
        position: fixed;
        inset: 0;
        width: 100vw;
        height: 100vh;
        object-fit: cover;
        z-index: -2;
        filter: grayscale(100%) contrast(118%) brightness(0.40);
    }}

    .wp-card {{
        background: rgba(255, 255, 255, 0.04);
        backdrop-filter: blur(22px) saturate(150%);
        -webkit-backdrop-filter: blur(22px) saturate(150%);
        border: 1px solid rgba(255, 255, 255, 0.16);
        border-top: 1px solid rgba(255, 255, 255, 0.32);
        border-radius: 18px;
        padding: 1.1rem 1.25rem;
        margin-bottom: 1.2rem;
        box-shadow: 0 12px 32px rgba(0, 0, 0, 0.65);
    }}

    #bg-null {{
        position: fixed;
        inset: 0;
        width: 100vw;
        height: 100vh;
        background: radial-gradient(circle at 20% 20%, #11131a 0%, #07080b 65%, #030305 100%);
        z-index: -2;
    }}

    #bg-vignette {{
        position: fixed;
        inset: 0;
        width: 100vw;
        height: 100vh;
        background: radial-gradient(circle at center, rgba(0, 0, 0, 0.25) 0%, rgba(0, 0, 0, 0.88) 100%);
        z-index: -1;
        pointer-events: none;
    }}

    .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"], [data-testid="stHeader"] {{
        background: transparent !important;
        color: #FFFFFF !important;
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif !important;
    }}

    #MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"] {{
        display: none !important;
    }}

    [data-testid="stSidebar"] {{
        background: rgba(10, 10, 12, 0.48) !important;
        backdrop-filter: blur(26px) saturate(140%) !important;
        -webkit-backdrop-filter: blur(26px) saturate(140%) !important;
        border-right: 1px solid rgba(255, 255, 255, 0.16) !important;
    }}

    [data-testid="stSidebar"] * {{
        color: #E4E4E7 !important;
    }}

    h1, h2, h3 {{
        color: #FFFFFF !important;
        font-weight: 500 !important;
        letter-spacing: -0.03em !important;
    }}

    p, label, .stMarkdown {{
        color: #E4E4E7 !important;
    }}

    .hud-card {{
        background: rgba(255, 255, 255, 0.04);
        border: 1px solid rgba(255, 255, 255, 0.15);
        border-top: 1px solid rgba(255, 255, 255, 0.32);
        border-radius: 14px;
        padding: 0.85rem 0.95rem;
        margin-bottom: 0.85rem;
        font-family: 'JetBrains Mono', Consolas, monospace;
    }}

    .hud-row {{
        display: flex;
        justify-content: space-between;
        font-size: 0.72rem;
        color: #A1A1AA;
        margin-bottom: 0.25rem;
        text-transform: uppercase;
        letter-spacing: 0.06em;
    }}

    .hud-val {{
        color: #FFFFFF;
        font-weight: 500;
    }}

    .hud-track {{
        width: 100%;
        height: 4px;
        background: rgba(255, 255, 255, 0.1);
        border-radius: 999px;
        overflow: hidden;
        margin-bottom: 0.65rem;
    }}

    .hud-fill {{
        height: 100%;
        background: linear-gradient(90deg, #71717A 0%, #FFFFFF 100%);
        border-radius: 999px;
    }}

    [data-testid="stChatMessage"] {{
        background: rgba(255, 255, 255, 0.05) !important;
        backdrop-filter: blur(22px) !important;
        -webkit-backdrop-filter: blur(22px) !important;
        border: 1px solid rgba(255, 255, 255, 0.16) !important;
        border-top: 1px solid rgba(255, 255, 255, 0.35) !important;
        border-radius: 16px !important;
        padding: 1.1rem 1.35rem !important;
        margin-bottom: 0.95rem !important;
        box-shadow: 0 10px 35px rgba(0, 0, 0, 0.65), inset 0 1px 0 rgba(255, 255, 255, 0.2) !important;
    }}

    /* Modern Gemini/ChatGPT-style Chat Layout */
    [data-testid="stChatMessage"] {{
        background: transparent !important;
        border: none !important;
        box-shadow: none !important;
        padding: 0.55rem 0.2rem !important;
        max-width: 820px !important;
        margin: 0 auto !important;
    }}

    /* User message: sleek right-aligned frosted glass pill */
    [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {{
        flex-direction: row-reverse !important;
        text-align: right !important;
    }}

    [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) [data-testid="stChatMessageContent"] {{
        background: rgba(255, 255, 255, 0.10) !important;
        backdrop-filter: blur(22px) saturate(160%) !important;
        border: 1px solid rgba(255, 255, 255, 0.22) !important;
        border-top: 1px solid rgba(255, 255, 255, 0.38) !important;
        border-radius: 22px 22px 6px 22px !important;
        padding: 0.75rem 1.15rem !important;
        display: inline-block !important;
        max-width: 78% !important;
        margin-left: auto !important;
        text-align: left !important;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45) !important;
    }}

    /* Assistant message: clean, open editorial typography with glowing cyan core avatar */
    [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarAssistant"]) [data-testid="stChatMessageContent"] {{
        background: rgba(12, 14, 18, 0.42) !important;
        backdrop-filter: blur(14px) !important;
        border: 1px solid rgba(255, 255, 255, 0.08) !important;
        border-radius: 18px !important;
        padding: 0.85rem 1.15rem !important;
        line-height: 1.65 !important;
        font-size: 0.97rem !important;
    }}

    [data-testid="stChatMessageAvatarAssistant"] {{
        background: radial-gradient(circle at 30% 30%, rgba(56, 189, 248, 0.35), rgba(14, 165, 233, 0.08)) !important;
        border: 1px solid rgba(56, 189, 248, 0.55) !important;
        color: #38BDF8 !important;
        border-radius: 50% !important;
        font-weight: 700 !important;
        box-shadow: 0 0 14px rgba(56, 189, 248, 0.25) !important;
    }}

    [data-testid="stChatMessageAvatarUser"] {{
        background: rgba(255, 255, 255, 0.12) !important;
        border: 1px solid rgba(255, 255, 255, 0.32) !important;
        color: #FFFFFF !important;
        border-radius: 50% !important;
    }}

    textarea, input, [data-baseweb="select"] > div {{
        background: rgba(255, 255, 255, 0.05) !important;
        color: #FFFFFF !important;
        border: 1px solid rgba(255, 255, 255, 0.16) !important;
        border-radius: 12px !important;
        font-family: 'JetBrains Mono', Consolas, monospace !important;
        font-size: 0.85rem !important;
    }}

    .stButton > button {{
        width: 100%;
        background: rgba(255, 255, 255, 0.07) !important;
        color: #FFFFFF !important;
        border: 1px solid rgba(255, 255, 255, 0.2) !important;
        border-top: 1px solid rgba(255, 255, 255, 0.36) !important;
        border-radius: 12px !important;
        transition: all 0.2s ease !important;
    }}

    .stButton > button:hover {{
        background: rgba(255, 255, 255, 0.16) !important;
        border-color: rgba(255, 255, 255, 0.45) !important;
    }}

    [data-testid="stBottom"],
    [data-testid="stBottom"] > div,
    [data-testid="stBottomBlockContainer"] {{
        background: transparent !important;
        background-color: transparent !important;
    }}

    .main .block-container {{
        padding-bottom: 150px !important;
    }}

    [data-testid="stChatInput"] {{
        max-width: 820px !important;
        margin: 0 auto 1.2rem auto !important;
        background: rgba(18, 18, 22, 0.78) !important;
        backdrop-filter: blur(28px) saturate(160%) !important;
        -webkit-backdrop-filter: blur(28px) saturate(160%) !important;
        border: 1px solid rgba(255, 255, 255, 0.22) !important;
        border-top: 1px solid rgba(255, 255, 255, 0.45) !important;
        border-radius: 28px !important;
        padding: 0.25rem 0.6rem !important;
        box-shadow: 0 16px 45px rgba(0, 0, 0, 0.85), inset 0 1px 1px rgba(255, 255, 255, 0.28) !important;
    }}

    [data-testid="stChatInput"] > div,
    [data-testid="stChatInput"] textarea {{
        background: transparent !important;
        border: none !important;
        box-shadow: none !important;
        color: #FFFFFF !important;
        font-family: 'Inter', sans-serif !important;
        font-size: 0.95rem !important;
    }}

    [data-testid="stChatInputSubmitButton"] {{
        background: rgba(255, 255, 255, 0.14) !important;
        border: 1px solid rgba(255, 255, 255, 0.3) !important;
        border-radius: 50% !important;
        color: #FFFFFF !important;
    }}

    code, pre {{
        background: rgba(0, 0, 0, 0.55) !important;
        border: 1px solid rgba(255, 255, 255, 0.15) !important;
        color: #F4F4F5 !important;
        font-family: 'JetBrains Mono', Consolas, monospace !important;
    }}

    [data-testid="collapsedControl"], [data-testid="stSidebarCollapseButton"] button {{
        color: #FFFFFF !important;
        background: rgba(255, 255, 255, 0.14) !important;
        border: 1px solid rgba(255, 255, 255, 0.35) !important;
        border-radius: 10px !important;
        opacity: 1 !important;
        visibility: visible !important;
    }}

    /* Edge-Docked Curved Hover-Expand Tabs */
    div[data-testid="stVerticalBlock"]:has(> div.element-container .dock-marker) {{
        position: fixed !important;
        bottom: 165px !important;
        right: 0px !important;
        z-index: 9999 !important;
        width: auto !important;
        display: flex !important;
        flex-direction: column !important;
        align-items: flex-end !important;
        gap: 6px !important;
        padding: 0 !important;
        margin: 0 !important;
        background: transparent !important;
    }}

    div[data-testid="stVerticalBlock"]:has(> div.element-container .dock-marker) .stButton > button {{
        width: 30px !important;
        min-width: 30px !important;
        max-width: 30px !important;
        height: 40px !important;
        padding: 0 0 0 9px !important;
        border-radius: 16px 0 0 16px !important;
        border-right: none !important;
        overflow: hidden !important;
        white-space: nowrap !important;
        display: inline-flex !important;
        align-items: center !important;
        justify-content: flex-start !important;
        background: rgba(15, 17, 22, 0.72) !important;
        backdrop-filter: blur(22px) saturate(180%) !important;
        border-top: 1px solid rgba(255, 255, 255, 0.25) !important;
        border-bottom: 1px solid rgba(255, 255, 255, 0.14) !important;
        border-left: 2px solid rgba(56, 189, 248, 0.55) !important;
        box-shadow: -6px 6px 22px rgba(0, 0, 0, 0.75) !important;
        opacity: 0.78 !important;
        transition: all 0.26s cubic-bezier(0.22, 1, 0.36, 1) !important;
    }}

    div[data-testid="stVerticalBlock"]:has(> div.element-container .dock-marker) .stButton > button:hover {{
        width: 172px !important;
        max-width: 172px !important;
        padding: 0 16px 0 14px !important;
        opacity: 1 !important;
        background: rgba(22, 26, 34, 0.92) !important;
        border-left: 2px solid #38BDF8 !important;
        border-top: 1px solid rgba(255, 255, 255, 0.45) !important;
    }}

    div[data-testid="stVerticalBlock"]:has(> div.element-container .dock-marker) .stButton > button p {{
        font-family: 'JetBrains Mono', Consolas, monospace !important;
        font-size: 0px !important;
        font-weight: 600 !important;
        letter-spacing: 0.04em !important;
        margin: 0 !important;
        line-height: 1 !important;
        transition: font-size 0.18s ease !important;
    }}

    div[data-testid="stVerticalBlock"]:has(> div.element-container .dock-marker) .stButton > button p::first-letter {{
        font-size: 0.95rem !important;
        color: #E0F2FE !important;
    }}

    div[data-testid="stVerticalBlock"]:has(> div.element-container .dock-marker) .stButton > button:hover p {{
        font-size: 0.80rem !important;
    }}

    div[data-testid="stVerticalBlock"]:has(> div.element-container .dock-marker) .stButton > button:hover p::first-letter {{
        font-size: 0.92rem !important;
    }}

    hr {{
        border-color: rgba(255, 255, 255, 0.1) !important;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

if "active_panel" not in st.session_state:
    st.session_state.active_panel = "chat"

if "cheat_mode" not in st.session_state:
    st.session_state.cheat_mode = "normal"

mode_badge = f" // MODE: {st.session_state.cheat_mode.upper()}" if st.session_state.cheat_mode != "normal" else ""
st.markdown(f"<h1 style='margin-bottom: 0;'>{AI_NAME.upper()} // WORKSTATION</h1>", unsafe_allow_html=True)
st.markdown(
    f"<p style='color: #A1A1AA; font-family: JetBrains Mono, monospace; font-size: 0.8rem; margin-bottom: 1.4rem;'>"
    f"CORE MIND: SQLITE FTS5 // STATE: {state['mood'].upper()} // TRUST {state['trust_level']}%{mode_badge}</p>",
    unsafe_allow_html=True,
)

with st.container():
    st.markdown('<div class="dock-marker"></div>', unsafe_allow_html=True)
    if st.button("＋  NEW CHAT", key="dock_new_chat"):
        st.session_state.messages = []
        st.session_state.active_panel = "chat"
        st.rerun()
    hist_txt = "←  BACK TO CHAT" if st.session_state.active_panel == "history" else "◷  HISTORY"
    if st.button(hist_txt, key="dock_hist_btn"):
        st.session_state.active_panel = "chat" if st.session_state.active_panel == "history" else "history"
        st.rerun()
    mem_txt = "←  BACK TO CHAT" if st.session_state.active_panel == "studio" else "◈  CORE MEMORY"
    if st.button(mem_txt, key="dock_mem_btn"):
        st.session_state.active_panel = "chat" if st.session_state.active_panel == "studio" else "studio"
        st.rerun()

if st.session_state.active_panel == "history":
    st.markdown("### SAVED CHAT HISTORY")
    saved = load_chat_history(limit=60)
    if saved:
        hcol1, hcol2 = st.columns(2)
        with hcol1:
            if st.button("LOAD ALL INTO CURRENT CHAT", key="main_load_hist", use_container_width=True):
                st.session_state.messages = saved
                st.session_state.active_panel = "chat"
                st.rerun()
        with hcol2:
            if st.button("CLEAR ALL SAVED HISTORY", key="main_wipe_hist", use_container_width=True):
                with sqlite3.connect(str(CORE_DB)) as db:
                    db.execute("DELETE FROM chat_history")
                    db.commit()
                st.session_state.messages = []
                st.rerun()
        st.divider()
        for item in reversed(saved):
            who = "YOU" if item["role"] == "user" else AI_NAME.upper()
            with st.chat_message(item["role"], avatar=r"C:\ai\offline_ai.ico" if item["role"] == "assistant" else "💠"):
                st.caption(who)
                st.markdown(item["content"])
    else:
        st.info("No saved chat history yet. Start a conversation below!")
    st.stop()

if st.session_state.active_panel == "studio":
    wcfg = load_wallpaper_cfg()
    curr_mode = wcfg.get("mode", "null")
    active_file = pathlib.Path(wcfg.get(curr_mode, "")).name if curr_mode in ("video", "picture") and wcfg.get(curr_mode) else "None"

    st.markdown(
        f"""
        <div class="wp-card">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.4rem;">
                <span style="font-family:'JetBrains Mono',monospace; font-size:0.85rem; letter-spacing:0.08em; color:#FFFFFF; font-weight:600;">
                    ◈ AMBIENT WALLPAPER ENGINE
                </span>
                <span style="font-family:'JetBrains Mono',monospace; font-size:0.75rem; color:#38BDF8;">
                    ACTIVE: {curr_mode.upper()} // {active_file}
                </span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    b1, b2, b3, b4 = st.columns([1, 1, 1, 1])
    with b1:
        if st.button(f"{'◉' if curr_mode == 'video' else '○'}  VIDEO", key="wp_btn_vid", use_container_width=True):
            wcfg["mode"] = "video"
            save_wallpaper_cfg(wcfg)
            st.rerun()
    with b2:
        if st.button(f"{'◉' if curr_mode == 'picture' else '○'}  PICTURE", key="wp_btn_pic", use_container_width=True):
            wcfg["mode"] = "picture"
            save_wallpaper_cfg(wcfg)
            st.rerun()
    with b3:
        if st.button(f"{'◉' if curr_mode == 'null' else '○'}  NULL", key="wp_btn_null", use_container_width=True):
            wcfg["mode"] = "null"
            save_wallpaper_cfg(wcfg)
            st.rerun()
    with b4:
        if st.button("↺  RESET DEFAULT", key="wp_btn_reset", use_container_width=True):
            for old_f in pathlib.Path(r"C:\ai").glob("bg_custom_*"):
                old_f.unlink(missing_ok=True)
            default_vid = str(VIDEO_PATH) if VIDEO_PATH.is_file() else ""
            save_wallpaper_cfg({"mode": "video" if default_vid else "null", "video": default_vid, "picture": ""})
            st.session_state.pop("last_wp_sig", None)
            encode_media_b64.clear()
            st.toast("Reset to default wallpaper.")
            st.rerun()

    if curr_mode in ("video", "picture"):
        allowed = ["mp4", "webm"] if curr_mode == "video" else ["png", "jpg", "jpeg", "webp"]
        wp_upload = st.file_uploader(
            f"Replace {curr_mode} file",
            type=allowed,
            key=f"wp_up_{curr_mode}",
            label_visibility="collapsed",
        )
        wp_sig = f"{curr_mode}_{wp_upload.name}_{wp_upload.size}" if wp_upload is not None else None
        if wp_upload is not None and st.session_state.get("last_wp_sig") != wp_sig:
            st.session_state["last_wp_sig"] = wp_sig
            ext = pathlib.Path(wp_upload.name).suffix.lower()
            ai_dir = pathlib.Path(r"C:\ai")
            for old_f in ai_dir.glob(f"bg_custom_{curr_mode}.*"):
                old_f.unlink(missing_ok=True)
            target_wp = ai_dir / f"bg_custom_{curr_mode}{ext}"
            target_wp.write_bytes(wp_upload.getvalue())
            wcfg[curr_mode] = str(target_wp)
            save_wallpaper_cfg(wcfg)
            encode_media_b64.clear()
            st.toast(f"Applied {curr_mode}: {wp_upload.name}")
            st.rerun()

    st.divider()
    st.markdown("### CORE MIND & KNOWLEDGE VAULT")
    m_text = st.text_area("Inject Permanent Memory:", placeholder="e.g., Building TicketHub AFCON 2027 app.", height=90, key="main_mem_txt")
    c1, c2 = st.columns(2)
    with c1:
        m_cat = st.selectbox("Category", ["identity", "fact", "visual", "decision"], key="main_mem_cat")
    with c2:
        if st.button("SAVE TO CORE MIND", key="main_mem_save", use_container_width=True):
            if m_text.strip():
                add_core_memory(m_cat, m_text, pinned=1)
                st.toast("Saved to Core Mind.")
                st.rerun()
    if st.session_state.cheat_mode == "godmode":
        st.divider()
        st.markdown("#### CHEAT CONSOLE // RAW SQLITE QUERY")
        raw_sql = st.text_input("SQL Query on core_mind.db:", value="SELECT * FROM core_memory LIMIT 10;")
        if st.button("EXECUTE SQL"):
            with sqlite3.connect(str(CORE_DB)) as db:
                st.write(db.execute(raw_sql).fetchall())
    st.stop()
with st.sidebar:
    st.markdown(f"### {AI_NAME.upper()} TELEMETRY")
    st.markdown(
        f"""
        <div class="hud-card">
            <div class="hud-row"><span>MOOD</span><span class="hud-val">{state['mood'].upper()}</span></div>
            <div class="hud-row"><span>ENERGY</span><span class="hud-val">{state['energy']}%</span></div>
            <div class="hud-track"><div class="hud-fill" style="width: {state['energy']}%;"></div></div>
            <div class="hud-row"><span>MOTIVATION</span><span class="hud-val">{state['motivation']}%</span></div>
            <div class="hud-track"><div class="hud-fill" style="width: {state['motivation']}%;"></div></div>
            <div class="hud-row"><span>TRUST</span><span class="hud-val">{state['trust_level']}%</span></div>
            <div class="hud-track"><div class="hud-fill" style="width: {state['trust_level']}%;"></div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    iq_choice = st.select_slider(
        "COGNITIVE DEPTH",
        options=["Swift (95)", "Sharp (120)", "Deep Mind (140+)"],
        value="Sharp (120)",
    )
    iq_map = {"Swift (95)": 95, "Sharp (120)": 120, "Deep Mind (140+)": 140}
    iq_val = iq_map[iq_choice]
    voice_enabled = st.toggle("🔊 VOICE SPEAK (OFFLINE TTS)", value=False)

    st.divider()
    st.markdown("### CORE MIND FEED")
    new_fact = st.text_area(
        "Feed a permanent memory into Offline AI:",
        placeholder="e.g., My name is Jid, studying Data Science & Analytics.",
        height=85,
    )
    col1, col2 = st.columns(2)
    with col1:
        mem_cat = st.selectbox("Tag", ["identity", "fact", "visual", "decision"])
    with col2:
        is_pinned = st.checkbox("Pin Core", value=True)

    if st.button("INJECT INTO CORE MIND"):
        if new_fact.strip():
            add_core_memory(mem_cat, new_fact, pinned=1 if is_pinned else 0)
            st.toast("Stored in Core Mind.")
            st.rerun()

    with st.expander("INSPECT / PRUNE CORE MEMORY"):
        with sqlite3.connect(str(CORE_DB)) as db:
            all_mems = db.execute(
                "SELECT id, category, content, pinned FROM core_memory ORDER BY pinned DESC, id DESC LIMIT 20"
            ).fetchall()
        for mid, mcat, mtxt, mpin in all_mems:
            pin_badge = "📌 " if mpin else ""
            st.caption(f"{pin_badge}[{mcat}] {mtxt}")
            if st.button(f"Forget #{mid}", key=f"del_{mid}"):
                with sqlite3.connect(str(CORE_DB)) as db:
                    db.execute("DELETE FROM core_memory WHERE id = ?", (mid,))
                    db.commit()
                st.rerun()

    st.divider()
    st.markdown("### 2026 KNOWLEDGE VAULT")
    uploaded_files = st.file_uploader(
        "Drop PDF / MD / TXT",
        type=["pdf", "md", "txt"],
        accept_multiple_files=True,
    )
    if uploaded_files:
        for uf in uploaded_files:
            (DOCS_DIR / uf.name).write_bytes(uf.getbuffer())
        st.toast(ingest_vault_docs())

    if st.button("RE-INDEX VAULT"):
        st.toast(ingest_vault_docs())

    st.divider()
    st.markdown("### CHAT HISTORY")
    if st.button("+ NEW CHAT", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

    past_msgs = load_chat_history(limit=40)
    if past_msgs:
        with st.expander(f"Saved Messages ({len(past_msgs)})", expanded=False):
            if st.button("Load Full History into Chat"):
                st.session_state.messages = past_msgs
                st.rerun()
            for pm in reversed(past_msgs[-20:]):
                role_tag = "You" if pm["role"] == "user" else AI_NAME
                preview = pm["content"].replace("\n", " ")[:55]
                st.caption(f"**{role_tag}:** {preview}...")
            if st.button("Wipe Saved History"):
                with sqlite3.connect(str(CORE_DB)) as db:
                    db.execute("DELETE FROM chat_history")
                    db.commit()
                st.session_state.messages = []
                st.rerun()
    else:
        st.caption("No saved history yet.")


import re

SAFE_PS_PREFIXES = (
    "get-process", "get-service", "get-childitem", "get-psdrive",
    "get-netipaddress", "get-computerinfo", "get-date", "get-content",
    "ollama list", "ollama ps", "git status", "git log", "dir ", "ls ",
    "systeminfo", "whoami", "hostname", "ipconfig"
)

BLOCKED_PS_PATTERNS = (
    "remove-item", "del ", "erase ", "rd ", "rmdir", "format-",
    "stop-computer", "restart-computer", "reg delete", "bcdedit",
    "cipher", "diskpart", "takeown", "icacls"
)

PROTECTED_PROCESSES = ("python", "streamlit", "ollama", "llama-server", "explorer", "svchost", "csrss", "wininit")

def classify_ps_command(cmd: str) -> str:
    clean = cmd.strip().lower()
    if any(bad in clean for bad in BLOCKED_PS_PATTERNS):
        return "blocked"
    if ("stop-process" in clean or "taskkill" in clean) and any(proc in clean for proc in PROTECTED_PROCESSES):
        return "blocked"
    if any(clean.startswith(ok) for ok in SAFE_PS_PREFIXES):
        return "safe"
    return "confirm"

def execute_powershell(cmd: str) -> str:
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=20,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        combined = out if out else err
        return combined[:3500] if combined else "(Command completed with no text output.)"
    except Exception as exc:
        return f"PowerShell error: {exc}"

def speak_text_offline(text: str) -> None:
    clean = re.sub(r"```[\s\S]*?```", "Code block ready on screen.", text)
    clean = re.sub(r"\[PS_RUN:.*?\]", "", clean)
    clean = re.sub(r"[*#`>_]", "", clean).strip()[:450]
    if not clean:
        return
    safe_speech = clean.replace("'", "''")
    ps_say = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Rate = 1; "
        f"$s.Speak('{safe_speech}')"
    )
    subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_say])

def gather_live_laptop_context(user_prompt: str) -> str:
    q = user_prompt.lower()
    sensors = []
    if any(k in q for k in ["ram", "memory", "slow", "lag", "process", "task manager", "cpu", "apps running"]):
        sensors.append(("TOP_PROCESSES_BY_RAM", "Get-Process | Sort-Object WS -Descending | Select-Object -First 7 Name, @{Name='RAM_MB';Expression={[math]::Round($_.WS/1MB,1)}}, CPU | Format-Table -AutoSize | Out-String"))
    if any(k in q for k in ["disk", "storage", "space", "drive", "c drive"]):
        sensors.append(("DISK_SPACE", "Get-PSDrive -PSProvider FileSystem | Select-Object Name, @{Name='Used_GB';Expression={[math]::Round($_.Used/1GB,1)}}, @{Name='Free_GB';Expression={[math]::Round($_.Free/1GB,1)}} | Format-Table -AutoSize | Out-String"))
    if any(k in q for k in ["temp", "temperature", "heat", "hot", "overheat", "thermal", "fan"]):
        temp_cmd = (
            "$t = Get-CimInstance -Namespace root/WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue; "
            "if ($t) { $t | Select-Object InstanceName, @{Name='Temp_C';Expression={[math]::Round(($_.CurrentTemperature - 2732)/10, 1)}} | Format-Table -AutoSize | Out-String } "
            "else { $c = Get-Counter '\\Thermal Zone Information(*)\\Temperature' -ErrorAction SilentlyContinue; "
            "if ($c) { $c.CounterSamples | Select-Object InstanceName, @{Name='Temp_C';Expression={[math]::Round($_.CookedValue - 273.15, 1)}} | Format-Table -AutoSize | Out-String } "
            "else { 'ACPI thermal sensor blocked by Windows/BIOS unless launched as Administrator (or hardware vendor locks sensor).' } }"
        )
        sensors.append(("THERMAL_SENSORS", temp_cmd))
    if any(k in q for k in ["battery", "charge", "power"]):
        sensors.append(("BATTERY", "Get-CimInstance Win32_Battery | Select-Object EstimatedChargeRemaining, BatteryStatus | Format-Table -AutoSize | Out-String"))
    if any(k in q for k in ["ip", "wifi", "wi-fi", "network", "internet"]):
        sensors.append(("NETWORK", "Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.InterfaceAlias -notlike '*Loopback*'} | Select-Object InterfaceAlias, IPAddress | Format-Table -AutoSize | Out-String"))
    if any(k in q for k in ["git", "repo", "commit", "branch"]):
        sensors.append(("GIT_STATUS", "git -C C:\ai status -s; git -C C:\ai log -n 3 --oneline"))

    if not sensors:
        return ""
    blocks = []
    for label, cmd in sensors:
        blocks.append(f"[{label}]\n{execute_powershell(cmd)}")
    return "\n\nLIVE LAPTOP TELEMETRY (REAL-TIME POWERSHELL SENSOR DATA):\n" + "\n".join(blocks)

def stream_ollama(payload: list[dict[str, str]], iq_level: int) -> Iterator[str]:
    ensure_ollama_running()
    use_thinking = False
    max_tokens = 600 if iq_level <= 95 else (2048 if iq_level <= 120 else 4096)
    req_body: dict[str, Any] = {
        "model": OLLAMA_MODEL,
        "messages": payload,
        "stream": True,
        "keep_alive": "30m",
        "think": use_thinking,
        "options": {
            "num_ctx": 8192,
            "num_thread": 6,
            "temperature": 0.25 if iq_level >= 120 else 0.6,
            "top_p": 0.9,
            "num_predict": max_tokens,
        },
    }
    response = requests.post(
        OLLAMA_URL,
        json=req_body,
        stream=True,
        timeout=300,
    )
    response.raise_for_status()
    for line in response.iter_lines():
        if line:
            data = json.loads(line)
            chunk = data.get("message", {}).get("content", "")
            if chunk:
                yield chunk


if "messages" not in st.session_state:
    st.session_state.messages = []

for msg in st.session_state.messages:
    with st.chat_message(msg["role"], avatar=r"C:\ai\offline_ai.ico" if msg["role"] == "assistant" else "💠"):
        st.markdown(msg["content"])

if st.session_state.get("pending_ps_cmd"):
    pending_cmd = st.session_state.pending_ps_cmd
    with st.container():
        st.warning(f"PowerShell Action Requested: `{pending_cmd}`")
        pcol1, pcol2 = st.columns(2)
        with pcol1:
            if st.button("▶ APPROVE & RUN", key="approve_ps_btn", use_container_width=True):
                out = execute_powershell(pending_cmd)
                msg = f"Done (`{pending_cmd}`):\n```text\n{out}\n```"
                st.session_state.messages.append({"role": "assistant", "content": msg})
                save_chat_message("assistant", msg)
                st.session_state.pending_ps_cmd = None
                st.rerun()
        with pcol2:
            if st.button("✕ CANCEL", key="cancel_ps_btn", use_container_width=True):
                st.session_state.pending_ps_cmd = None
                st.rerun()

chat_submission = st.chat_input(
    f"Talk to {AI_NAME}... (Cheat codes: /turbo, /godmode, /normal)",
    accept_file="multiple",
    file_type=["pdf", "md", "txt", "png", "jpg", "jpeg", "webp", "mp3", "wav", "ogg", "m4a"],
)

if chat_submission:
    prompt = chat_submission.text.strip() if hasattr(chat_submission, "text") else str(chat_submission).strip()
    attached_files = getattr(chat_submission, "files", []) or []

    img_b64_list = []
    if attached_files:
        import base64
        indexed_names = []
        for f in attached_files:
            ext = pathlib.Path(f.name).suffix.lower()
            if ext in [".pdf", ".md", ".txt"]:
                DOCS_DIR.mkdir(parents=True, exist_ok=True)
                (DOCS_DIR / f.name).write_bytes(f.getvalue())
                indexed_names.append(f.name)
            elif ext in [".png", ".jpg", ".jpeg", ".webp"]:
                img_b64_list.append(base64.b64encode(f.getvalue()).decode("utf-8"))
                indexed_names.append(f.name)
            elif ext in [".mp3", ".wav", ".ogg", ".m4a"]:
                audio_dir = pathlib.Path(r"C:\ai\memory\audio")
                audio_dir.mkdir(parents=True, exist_ok=True)
                saved_audio = audio_dir / f.name
                saved_audio.write_bytes(f.getvalue())
                st.session_state["last_audio_bytes"] = f.getvalue()
                dur_note = ""
                if ext == ".wav":
                    try:
                        import wave
                        with wave.open(str(saved_audio), "rb") as wf:
                            dur_sec = wf.getnframes() / float(wf.getframerate() or 1)
                            dur_note = f", {dur_sec:.1f}s WAV"
                    except Exception:
                        pass
                indexed_names.append(f"{f.name} (audio{dur_note})")
        if any(pathlib.Path(n).suffix.lower() in [".pdf", ".md", ".txt"] for n in indexed_names):
            ingest_vault_docs()
        st.toast(f"Attached & processed: {', '.join(indexed_names)}")
        if not prompt:
            prompt = f"Analyze the attached file(s): {', '.join(indexed_names)}"

    if prompt.lower() in ["/turbo", "/godmode", "/normal", "iddqd"]:
        chosen = "godmode" if prompt.lower() in ["/godmode", "iddqd"] else prompt.lower().lstrip("/")
        st.session_state.cheat_mode = chosen
        if chosen == "godmode":
            state["trust_level"] = 100
            state["energy"] = 100
            state["motivation"] = 100
            save_state(state)
        st.toast(f"CHEAT CODE ACTIVATED: {chosen.upper()}")
        st.rerun()

    state = update_state_from_prompt(state, prompt)
    effective_iq = 160 if st.session_state.cheat_mode == "godmode" else (90 if st.session_state.cheat_mode == "turbo" else iq_val)
    persona_block = build_persona_directive(state, temporal_summary, effective_iq)
    st.session_state.messages.append({"role": "user", "content": prompt})
    save_chat_message("user", prompt)
    with st.chat_message("user", avatar="💠"):
        st.markdown(prompt)
        if st.session_state.get("last_audio_bytes"):
            st.audio(st.session_state.pop("last_audio_bytes"))

    core_mem_block, vault_block = retrieve_core_mind(prompt)
    system_context = (
        f"{persona_block}\n\n"
        f"ENVIRONMENT & VISUAL STATE:\n{video_status}\n\n"
        f"CORE MIND (YOUR UNIFIED LIVED MEMORY):\n{core_mem_block}\n\n"
        f"REFERENCE KNOWLEDGE VAULT:\n{vault_block}{gather_live_laptop_context(prompt)}\n\nINTELLIGENCE & ENGINEERING DIRECTIVE:\n- Reason step-by-step through edge cases, concurrency, and failure modes before writing code.\n- Never leave placeholders, TODOs, or truncated functions.\n- For databases/APIs, always enforce thread safety, atomic transactions, and proper indexing.\n\nPOWERSHELL CO-PILOT CAPABILITY:\n- You are connected to a guarded PowerShell bridge on the user's Windows laptop.\n- Communicate warmly, naturally, and concisely like a real human co-pilot.\n- When the user asks you to check laptop stats, files, running apps, disk/network, Git status, or perform a Windows task, include ONE tag on its own line: [PS_RUN: <powershell_command>]\n- Never output destructive commands."
    )
    chat_payload = [
        {"role": "system", "content": system_context}
    ] + st.session_state.messages[-8:]

    if img_b64_list:
        chat_payload[-1]["images"] = img_b64_list

    with st.chat_message("assistant", avatar=r"C:\ai\offline_ai.ico"):
        placeholder = st.empty()
        placeholder.markdown("<span style='color:#38BDF8; font-family:JetBrains Mono,monospace; font-size:0.85rem;'>◈ Thinking...</span>", unsafe_allow_html=True)
        full_reply = ""
        try:
            for token in stream_ollama(chat_payload, iq_level=effective_iq):
                full_reply += token
                placeholder.markdown(full_reply + "▌")
            clean_display = re.sub(r"\[PS_RUN:\s*.+?\]", "", full_reply).strip()
            placeholder.markdown(clean_display if clean_display else "Checking your system...")
        except Exception as exc:
            full_reply = f"Connection error: {exc}"
            placeholder.error(full_reply)

    clean_saved_reply = re.sub(r"\[PS_RUN:\s*.+?\]", "", full_reply).strip()
    if not clean_saved_reply:
        clean_saved_reply = "On it — checking that for you now."
    st.session_state.messages.append({"role": "assistant", "content": clean_saved_reply})
    save_chat_message("assistant", clean_saved_reply)

    ps_match = re.search(r"\[PS_RUN:\s*(.+?)\]", full_reply)
    if ps_match:
        ps_cmd = ps_match.group(1).strip()
        tier = classify_ps_command(ps_cmd)
        if tier == "blocked":
            warn_msg = f"🛡️ **Safety Guardrail:** I blocked `{ps_cmd}` because it is destructive or targets a protected system/workstation process."
            st.session_state.messages[-1]["content"] = warn_msg
            save_chat_message("assistant", warn_msg)
        elif tier == "safe":
            ps_out = execute_powershell(ps_cmd)
            followup_payload = chat_payload + [
                {"role": "assistant", "content": full_reply},
                {"role": "user", "content": f"PowerShell output for `{ps_cmd}`:\n```\n{ps_out}\n```\nSummarize this naturally for me like a human assistant."},
            ]
            with st.chat_message("assistant", avatar=r"C:\ai\offline_ai.ico"):
                p2 = st.empty()
                human_summary = ""
                for token in stream_ollama(followup_payload, iq_level=effective_iq):
                    human_summary += token
                    p2.markdown(human_summary + "▌")
                p2.markdown(human_summary)
            st.session_state.messages.append({"role": "assistant", "content": human_summary})
            save_chat_message("assistant", human_summary)
            if voice_enabled:
                speak_text_offline(human_summary)
        else:
            st.session_state.pending_ps_cmd = ps_cmd
            if voice_enabled:
                speak_text_offline(full_reply)
    elif voice_enabled:
        speak_text_offline(full_reply)
    if st.session_state.cheat_mode != "turbo":
        threading.Thread(
            target=human_memory_consolidation,
            args=(prompt, full_reply, dict(state)),
            daemon=True,
        ).start()
    st.rerun()




