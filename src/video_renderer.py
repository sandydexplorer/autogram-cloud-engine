"""
src/video_renderer.py

Autonomous, 100% Copyright-Safe Standalone Vertical Video Synthesis Engine.
- Standalone importable Python module (no FastAPI or server needed)
- Resolves 5-6 B-roll clips primarily via Pixabay Videos API
- Automatic fallback to Pixabay Images API with 4-second Ken Burns (zoompan) motion when video hits < 2
- Mutes all stock audio (-an) and logs provenance URLs for sheets (Pixabay Video/Image IDs)
- Generates natural Indian English voiceover via edge-tts
- Synthesizes 100% copyright-free ambient audio natively via NumPy/SciPy (-26dB)
- Generates 1-2 custom Pillow on-screen data/key-point cards
- Generates 3-to-4 word dynamic vertical .ass subtitles
- Exports 1080x1920 MP4 + cover JPG with low-RAM FFmpeg optimization
"""

import os
import sys
import uuid
import math
import shutil
import asyncio
import logging
import subprocess
import re
import unicodedata
import tempfile
import urllib.parse
import argparse
from typing import List, Optional, Dict, Any, Tuple

import requests
import numpy as np
from scipy.io import wavfile
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("autogram.video_renderer")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

VOICE_MAP = {
    "indian_finance": "en-US-AndrewNeural",
    "ai_workflows": "en-US-AndrewNeural",
    "desi_fitness": "en-US-AndrewNeural"
}

NICHE_PALETTES = {
    "indian_finance": {
        "primary": (16, 185, 129),      # Emerald Green
        "card_bg": (15, 23, 42, 230),    # Deep Slate Dark Glass
        "badge_bg": (5, 150, 105),
        "badge_text": "FINANCIAL INTEL",
        "accent": (245, 158, 11)        # Gold Amber
    },
    "ai_workflows": {
        "primary": (59, 130, 246),      # Tech Blue
        "card_bg": (15, 23, 42, 230),
        "badge_bg": (37, 99, 235),
        "badge_text": "AUTOMATION BLUEPRINT",
        "accent": (168, 85, 247)        # Electric Violet
    },
    "desi_fitness": {
        "primary": (249, 115, 22),      # Sunset Orange
        "card_bg": (24, 24, 27, 230),    # Dark Zinc Glass
        "badge_bg": (234, 88, 12),
        "badge_text": "DESI MACRO BREAKDOWN",
        "accent": (239, 68, 68)         # Crimson Red
    }
}


def get_media_duration(file_path: str) -> float:
    """Uses ffprobe to extract exact media duration in seconds."""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        file_path
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        return float(res.stdout.strip())
    except Exception as e:
        logger.warning(f"ffprobe duration check failed for {file_path}: {e}")
        return 30.0


def _sanitize_script_for_tts(text: str) -> str:
    """
    Cleans script text before passing to TTS engines:
    - Normalizes ellipses (...), em-dashes (—), en-dashes (–) to avoid micro-pauses
    - Converts markdown links [label](url) -> label
    - Strips URLs
    - Strips markdown formatting (*, #, _, ~, `, >)
    - Strips emojis and non-printable control characters
    - Collapses extra whitespace
    """
    if not text:
        return ""

    # Normalize ellipses and dashes to prevent micro-pauses or breaks in TTS speech
    cleaned = re.sub(r"\.{2,}", ". ", text)
    cleaned = cleaned.replace("—", ", ").replace("–", ", ").replace("--", ", ")
    cleaned = re.sub(r"\[([^\]]+)\]\([^\)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+|www\.\S+", "", cleaned)
    cleaned = re.sub(r"[*#_~`>]", " ", cleaned)
    cleaned = re.sub(r"[!]{2,}", "!", cleaned)
    cleaned = re.sub(r"[\?]{2,}", "?", cleaned)
    cleaned = re.sub(r"[,]{2,}", ",", cleaned)

    # Filter characters: retain letters, numbers, punctuation, currency/math symbols, and standard whitespace
    chars = []
    for ch in cleaned:
        cat = unicodedata.category(ch)
        if ch in "\n\t " or cat.startswith(("L", "N", "P", "Z", "Sc", "Sm")):
            chars.append(ch)
        elif cat not in ("So", "Cs", "Cc", "Cn"):
            chars.append(ch)

    cleaned = "".join(chars)
    # Collapse multiple spaces and line breaks into single space
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


PRONUNCIATION_MAP = [
    (r"\b[pP]aneer\b", "Puh-neer"),
    (r"\b[aA]mla\b", "Aam-la"),
    (r"\b[cC]hana\b", "Chuh-na"),
    (r"\b[sS]attu\b", "Suht-too"),
    (r"\b[gG]hee\b", "Ghee"),
    (r"\b[rR]oti\b", "Roh-tee"),
    (r"\b[dD]al\b", "Dahl"),
    (r"\b[kK]hichdi\b", "Khich-dee"),
    (r"\b[cC]hai\b", "Chai"),
    (r"\b[aA]yurveda\b", "Eye-yur-vay-da"),
    (r"\b[aA]yurvedic\b", "Eye-yur-vay-dik"),
    (r"\b[aA]shwagandha\b", "Ash-wuh-gun-dha"),
    (r"\b[tT]urmeric\b", "Tur-mer-ik"),
    (r"\b[bB]adam\b", "Bah-dahm"),
    (r"\b[nN]8[nN]\b", "N-eight-N"),
    (r"\b[sS][eE][bB][iI]\b", "Say-bee"),
    (r"\b[nN][pP][sS]\b", "N-P-S"),
    (r"\b[sS][iI][pP]\b", "S-I-P"),
    (r"\b[vV][pP][fF]\b", "V-P-F"),
    (r"\b[eE][pP][fF]\b", "E-P-F"),
    (r"\b[pP][pP][fF]\b", "P-P-F"),
    (r"\b[rR][bB][iI]\b", "R-B-I"),
    (r"\b[fF][dD]\b", "F-D"),
    (r"\b[rR][dD]\b", "R-D"),
    (r"\b[iI][tT][rR]\b", "I-T-R"),
    (r"\b[lL][lL][mM]\b", "L-L-M"),
    (r"\b[gG][pP][tT]\b", "G-P-T"),
    (r"\b[aA][pP][iI]\b", "A-P-I"),
]

PHONETIC_TO_ORIGINAL = {
    "PUH-NEER": "PANEER",
    "AAM-LA": "AMLA",
    "CHUH-NA": "CHANA",
    "SUHT-TOO": "SATTU",
    "N-EIGHT-N": "N8N",
    "SAY-BEE": "SEBI",
    "S-I-P": "SIP",
    "N-P-S": "NPS",
    "V-P-F": "VPF",
    "E-P-F": "EPF",
    "P-P-F": "PPF",
    "R-B-I": "RBI",
    "F-D": "FD",
    "R-D": "RD",
    "I-T-R": "ITR",
    "L-L-M": "LLM",
    "G-P-T": "GPT",
    "A-P-I": "API",
    "DAHL": "DAL",
    "ROH-TEE": "ROTI",
    "KHICH-DEE": "KHICHDI",
    "EYE-YUR-VAY-DA": "AYURVEDA",
    "EYE-YUR-VAY-DIK": "AYURVEDIC",
    "ASH-WUH-GUN-DHA": "ASHWAGANDHA",
    "BAH-DAHM": "BADAM"
}


def _apply_pronunciation_map(text: str) -> str:
    """Normalizes Indian terms and financial/tech acronyms for crisp edge-tts neural pronunciation."""
    res = text
    for pattern, replacement in PRONUNCIATION_MAP:
        res = re.sub(pattern, replacement, res)
    return res


def _is_highlight_word(word: str) -> bool:
    """Detects numbers, currencies, percentages, and high-impact action keywords to highlight in yellow."""
    clean = word.strip(".,!?:;\"'()[]{}")
    if any(ch.isdigit() for ch in clean):
        return True
    if any(sym in clean for sym in ("₹", "$", "%", "X", "Cr", "Lakh", "Lakhs", "Crore", "Crores", "K", "k")):
        return True
    keywords = {
        "STOP", "NEVER", "ONLY", "TRAP", "SECRET", "PROMPT", "FREE", "RULE",
        "SAVE", "EXACT", "ZERO", "INSTANT", "HACK", "TRICK", "NOW", "BEST",
        "AI", "TOOL", "TOOLS", "N8N", "OLLAMA", "CLAUDE", "DEEPSEEK"
    }
    return clean.upper() in keywords


def _build_kinetic_ass_subtitles(
    word_boundaries: List[Tuple[float, float, str]],
    full_script: str,
    ass_path: str,
    actual_duration: Optional[float] = None
):
    """
    Constructs a professional ASS subtitle script with word-by-word / 2-3 word kinetic styling:
    - Safe zone: centered at x=540, y=1500 (lower safe zone y=1380-1580, above bottom app UI)
    - Font: 74pt Bold, White with 8px solid black outline
    - Highlights key numbers/terms in electric yellow (&H0000FFFF&)
    - Preserves original dictionary spelling (e.g. PANEER, AMLA, SEBI) even if TTS synthesized phonetic words
    - Proportional timing based on actual audio duration when boundary events are absent
    """
    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: AutoGramCaptions,DejaVu Sans,74,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,8,0,5,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []

    def format_ass_time(sec: float) -> str:
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = int(sec % 60)
        cs = int(round((sec - int(sec)) * 100))
        if cs >= 100:
            cs = 99
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

    if word_boundaries:
        # Group into punchy 2-3 word kinetic phrases
        idx = 0
        total_words = len(word_boundaries)
        while idx < total_words:
            # 2 to 3 words per group
            group_size = 3 if (idx + 3 <= total_words and (total_words - idx) != 4) else 2
            group = word_boundaries[idx:idx + group_size]
            idx += group_size

            start_t = group[0][0]
            end_t = group[-1][1]
            if end_t <= start_t:
                end_t = start_t + 0.6

            formatted_words = []
            for _, _, w in group:
                upper_raw = w.upper().strip(".,!?:;\"'()[]{}")
                # Map phonetic TTS tokens back to pristine original spelling
                restored_w = PHONETIC_TO_ORIGINAL.get(upper_raw, w.upper())
                if _is_highlight_word(restored_w):
                    formatted_words.append(f"{{\\c&H0000FFFF&}}{restored_w}{{\\c&H00FFFFFF&}}")
                else:
                    formatted_words.append(restored_w)

            line_text = " ".join(formatted_words)
            start_str = format_ass_time(start_t)
            end_str = format_ass_time(end_t)
            events.append(f"Dialogue: 0,{start_str},{end_str},AutoGramCaptions,,0,0,0,,{{\\an5\\pos(540,1500)}}{line_text}")
    else:
        # Fallback if edge-tts word boundary events were not emitted or gTTS was used
        words = full_script.split()
        total_w = len(words)
        if total_w > 0:
            target_dur = float(actual_duration) if (actual_duration and actual_duration > 0) else 32.0
            avg_duration = target_dur / total_w
            idx = 0
            while idx < total_w:
                group = words[idx:idx + 3]
                start_t = idx * avg_duration
                end_t = min(target_dur, (idx + len(group)) * avg_duration)
                idx += len(group)

                formatted = []
                for w in group:
                    upper_raw = w.upper().strip(".,!?:;\"'()[]{}")
                    restored_w = PHONETIC_TO_ORIGINAL.get(upper_raw, w.upper())
                    if _is_highlight_word(restored_w):
                        formatted.append(f"{{\\c&H0000FFFF&}}{restored_w}{{\\c&H00FFFFFF&}}")
                    else:
                        formatted.append(restored_w)

                line_text = " ".join(formatted)
                start_str = format_ass_time(start_t)
                end_str = format_ass_time(end_t)
                events.append(f"Dialogue: 0,{start_str},{end_str},AutoGramCaptions,,0,0,0,,{{\\an5\\pos(540,1500)}}{line_text}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(events) + "\n")


async def _generate_edge_tts_audio(text: str, voice: str, output_audio_path: str, output_ass_path: str):
    """
    Synthesizes speech using edge-tts with rate="+0%" (natural conversational pace),
    multi-attempt retry, en-US crisp neural voice rotation, pronunciation normalization for Indian
    context, and guaranteed gTTS fallback.
    Extracts exact word boundary timings to build kinetic 2-3 word uppercase ASS captions.
    """
    import edge_tts

    clean_text = _sanitize_script_for_tts(text)
    if not clean_text:
        logger.warning("Sanitized script text is empty; reverting to stripped raw text.")
        clean_text = text.strip()
    if not clean_text:
        raise ValueError("Cannot synthesize audio: script text is completely empty.")

    # Apply Indian-term & acronym phonetic pronunciation map specifically for voice engine
    speech_text = _apply_pronunciation_map(clean_text)

    # Crisp en-US male neural voice with robust 4-voice fallback chain
    default_voice = voice or "en-US-AndrewNeural"
    candidate_voices = [default_voice]
    fallback_voices = ["en-US-AndrewNeural", "en-US-GuyNeural", "en-US-BrianNeural", "en-US-ChristopherNeural"]
    for fv in fallback_voices:
        if fv not in candidate_voices:
            candidate_voices.append(fv)

    edge_tts_success = False

    for attempt, current_voice in enumerate(candidate_voices[:4]):
        try:
            logger.info(f"Synthesizing voiceover via edge-tts (attempt {attempt + 1}/4) with voice '{current_voice}' at rate +0%...")
            communicate = edge_tts.Communicate(speech_text, current_voice, rate="+0%", pitch="+0Hz")
            word_boundaries = []

            with open(output_audio_path, "wb") as audio_file:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio_file.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        offset_sec = chunk["offset"] / 10_000_000.0
                        duration_sec = chunk["duration"] / 10_000_000.0
                        word_text = chunk["text"].strip()
                        if word_text:
                            word_boundaries.append((offset_sec, offset_sec + duration_sec, word_text))

            if os.path.exists(output_audio_path) and os.path.getsize(output_audio_path) > 1024:
                actual_dur = get_media_duration(output_audio_path)
                _build_kinetic_ass_subtitles(word_boundaries, clean_text, output_ass_path, actual_duration=actual_dur)
                audio_size = os.path.getsize(output_audio_path)
                logger.info(
                    f"edge-tts synthesis successful with '{current_voice}' "
                    f"(duration: {actual_dur:.2f}s, size: {audio_size} bytes)"
                )
                edge_tts_success = True
                break
            else:
                curr_size = os.path.getsize(output_audio_path) if os.path.exists(output_audio_path) else 0
                logger.warning(
                    f"edge-tts attempt {attempt + 1}/4 produced invalid or empty audio "
                    f"({output_audio_path}, size={curr_size})"
                )
        except Exception as e:
            logger.warning(f"edge-tts attempt {attempt + 1}/4 with voice '{current_voice}' failed: {e}")

        if attempt < 3:
            backoff_sec = 2 ** (attempt + 1)  # 2s, 4s, 8s
            logger.info(f"Retrying edge-tts in {backoff_sec}s with next voice candidate...")
            await asyncio.sleep(backoff_sec)

    if not edge_tts_success:
        logger.warning("All edge-tts attempts failed. Engaging guaranteed gTTS fallback synthesis...")
        try:
            from gtts import gTTS
            try:
                tts = gTTS(text=speech_text, lang="en", tld="co.in")
                tts.save(output_audio_path)
            except Exception as e_coin:
                logger.warning(f"gTTS with tld='co.in' failed ({e_coin}); falling back to standard tld='com'...")
                tts = gTTS(text=speech_text, lang="en")
                tts.save(output_audio_path)

            if not os.path.exists(output_audio_path) or os.path.getsize(output_audio_path) <= 1024:
                raise RuntimeError(f"gTTS audio generation produced missing or invalid file: {output_audio_path}")

            actual_dur = get_media_duration(output_audio_path)
            audio_size = os.path.getsize(output_audio_path)
            logger.info(
                f"gTTS fallback synthesis successful "
                f"(duration: {actual_dur:.2f}s, size: {audio_size} bytes)"
            )
            _build_kinetic_ass_subtitles([], clean_text, output_ass_path, actual_duration=actual_dur)
        except Exception as gtts_err:
            logger.exception(f"Both edge-tts and gTTS fallback synthesis failed: {gtts_err}")
            raise RuntimeError(f"Fatal voice synthesis error: {gtts_err}") from gtts_err


def synthesize_copyright_free_ambient(
    duration_sec: float,
    output_wav_path: str,
    niche: str = "indian_finance",
    scene_interval_sec: float = 3.8
):
    """
    Synthesizes a niche-matched, rhythmic, 100% copyright-free background groove + subtle
    hook/transition SFX using NumPy/SciPy (0% Content ID risk across YouTube & Instagram):
    - indian_finance: 98 BPM warm lo-fi / fintech pulse + minor-7th progression
    - ai_workflows: 114 BPM modern futuristic synthwave pulse + fifths pad + shimmer
    - desi_fitness: 124 BPM energetic workout beat + octave bass + crisp rhythm
    """
    sample_rate = 44100
    n_samples = max(int(sample_rate * duration_sec), sample_rate)
    t = np.linspace(0, duration_sec, n_samples, endpoint=False)

    niche_profiles = {
        "indian_finance": {
            "bpm": 98.0,
            "chords": [
                (130.81, 155.56, 196.00, 233.08),  # Cm7
                (174.61, 207.65, 261.63, 311.13),  # Fm7
                (103.83, 130.81, 155.56, 196.00),  # Abmaj7
                (123.47, 146.83, 174.61, 246.94),  # G7-ish warmth
            ],
            "kick_gain": 0.42,
            "hat_gain": 0.08,
            "arp_gain": 0.14,
            "pad_gain": 0.30,
        },
        "ai_workflows": {
            "bpm": 114.0,
            "chords": [
                (146.83, 220.00, 293.66, 349.23),  # Dm9
                (116.54, 174.61, 233.08, 293.66),  # Bbmaj7
                (130.81, 196.00, 261.63, 329.63),  # Cmaj
                (110.00, 164.81, 220.00, 261.63),  # Am
            ],
            "kick_gain": 0.48,
            "hat_gain": 0.12,
            "arp_gain": 0.18,
            "pad_gain": 0.28,
        },
        "desi_fitness": {
            "bpm": 124.0,
            "chords": [
                (164.81, 196.00, 246.94, 329.63),  # Em
                (130.81, 164.81, 196.00, 261.63),  # C
                (196.00, 246.94, 293.66, 392.00),  # G
                (146.83, 185.00, 220.00, 293.66),  # D
            ],
            "kick_gain": 0.56,
            "hat_gain": 0.14,
            "arp_gain": 0.16,
            "pad_gain": 0.25,
        }
    }
    prof = niche_profiles.get(niche, niche_profiles["indian_finance"])
    bpm = prof["bpm"]
    beat_sec = 60.0 / bpm
    bar_sec = beat_sec * 4.0

    # 1. Warm Chord Pad + Rhythmic Sidechain Ducking on Beats
    beat_phase = np.mod(t, beat_sec) / beat_sec
    sidechain_duck = 0.65 + 0.35 * np.minimum(beat_phase * 2.5, 1.0)
    bar_idx = np.floor(t / bar_sec).astype(np.int32) % 4

    pad_left = np.zeros(n_samples, dtype=np.float32)
    pad_right = np.zeros(n_samples, dtype=np.float32)
    arp_signal = np.zeros(n_samples, dtype=np.float32)

    sub_step = beat_sec / 2.0
    arp_step_idx = np.floor(t / sub_step).astype(np.int32) % 4
    arp_env = np.exp(-np.mod(t, sub_step) * 14.0)

    for c_idx, chord in enumerate(prof["chords"]):
        mask = (bar_idx == c_idx)
        if not np.any(mask):
            continue
        t_c = t[mask]
        pad_l = (
            0.40 * np.sin(2 * np.pi * chord[0] * t_c)
            + 0.28 * np.sin(2 * np.pi * chord[1] * t_c + 0.25)
            + 0.20 * np.sin(2 * np.pi * chord[2] * t_c + 0.55)
            + 0.12 * np.sin(2 * np.pi * chord[3] * t_c)
        )
        pad_r = (
            0.40 * np.sin(2 * np.pi * chord[0] * t_c)
            + 0.28 * np.sin(2 * np.pi * chord[1] * t_c - 0.25)
            + 0.20 * np.sin(2 * np.pi * chord[2] * t_c - 0.55)
            + 0.12 * np.sin(2 * np.pi * chord[3] * t_c)
        )
        pad_left[mask] = pad_l
        pad_right[mask] = pad_r

        # Arpeggio notes cycling through chord tones on 8th-notes
        steps_m = arp_step_idx[mask]
        arp_freq = np.zeros_like(t_c)
        for tone_i in range(4):
            arp_freq[steps_m == tone_i] = chord[tone_i] * 2.0
        arp_signal[mask] = np.sin(2 * np.pi * arp_freq * t_c) * arp_env[mask]

    # 2. Soft Punchy Sub-Kick Pulse & Crisp Off-Beat Hi-Hat
    t_beat = np.mod(t, beat_sec)
    kick_env = np.exp(-t_beat * 22.0)
    kick_freq = 44.0 + 75.0 * np.exp(-t_beat * 40.0)
    kick = np.sin(2 * np.pi * kick_freq * t_beat) * kick_env

    # Deterministic filtered noise hi-hat on 8th-note offbeats
    rng = np.random.default_rng(seed=42)
    white_noise = rng.uniform(-1.0, 1.0, size=n_samples).astype(np.float32)
    # Simple high-pass difference filter for crisp hat texture
    hp_noise = np.diff(white_noise, prepend=0.0) * 0.5
    offbeat_t = np.mod(t + sub_step, beat_sec)
    hat_env = np.exp(-offbeat_t * 55.0) * (offbeat_t < 0.08)
    hihat = hp_noise * hat_env

    # 3. Subtle Hook Chime at 0.0s & Soft Scene Transition Pop/Whoosh at Scene Cuts
    sfx_track = np.zeros(n_samples, dtype=np.float32)
    hook_len = min(int(0.6 * sample_rate), n_samples)
    t_hook = t[:hook_len]
    hook_chime = (
        0.5 * np.sin(2 * np.pi * 523.25 * t_hook)
        + 0.5 * np.sin(2 * np.pi * 783.99 * t_hook)
    ) * np.exp(-t_hook * 7.5)
    sfx_track[:hook_len] += hook_chime * 0.45

    if scene_interval_sec and scene_interval_sec > 1.5:
        cut_time = scene_interval_sec
        pop_samples = int(0.14 * sample_rate)
        while cut_time < duration_sec - 1.0:
            idx_start = int(cut_time * sample_rate)
            idx_end = min(idx_start + pop_samples, n_samples)
            seg_len = idx_end - idx_start
            if seg_len > 100:
                t_seg = np.linspace(0, seg_len / float(sample_rate), seg_len, endpoint=False)
                swish = hp_noise[idx_start:idx_end] * np.sin(np.pi * np.linspace(0, 1, seg_len))
                soft_pop = np.sin(2 * np.pi * (320.0 - 160.0 * (t_seg / 0.14)) * t_seg) * np.exp(-t_seg * 26.0)
                sfx_track[idx_start:idx_end] += (0.20 * swish + 0.18 * soft_pop)
            cut_time += scene_interval_sec

    wave_left = (
        prof["pad_gain"] * pad_left * sidechain_duck
        + prof["kick_gain"] * kick
        + prof["hat_gain"] * hihat
        + prof["arp_gain"] * arp_signal * 0.85
        + sfx_track
    )
    wave_right = (
        prof["pad_gain"] * pad_right * sidechain_duck
        + prof["kick_gain"] * kick
        + prof["hat_gain"] * hihat
        + prof["arp_gain"] * arp_signal * 1.0
        + sfx_track
    )

    fade_in_len = min(int(sample_rate * 0.8), n_samples // 4)
    fade_out_len = min(int(sample_rate * 2.5), n_samples // 4)
    envelope = np.ones(n_samples, dtype=np.float32)
    if fade_in_len > 0:
        envelope[:fade_in_len] = np.linspace(0, 1, fade_in_len)
    if fade_out_len > 0:
        envelope[-fade_out_len:] = np.linspace(1, 0, fade_out_len)

    wave_left *= envelope
    wave_right *= envelope

    peak = max(float(np.max(np.abs(wave_left))), float(np.max(np.abs(wave_right))), 1e-5)
    max_amp = 0.65
    stereo = np.column_stack(((wave_left / peak) * max_amp, (wave_right / peak) * max_amp))
    audio_int16 = np.clip(stereo * 32767, -32768, 32767).astype(np.int16)

    wavfile.write(output_wav_path, sample_rate, audio_int16)


# ------------------------------------------------------------------------------
# Pixabay Stock Media Engine (Vertical-First + Blurred Background Normalization)
# ------------------------------------------------------------------------------
def get_video_dimensions(file_path: str) -> Tuple[int, int]:
    """Uses ffprobe to extract video width and height."""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=s=x:p=0",
        file_path
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        w, h = res.stdout.strip().split("x")
        return int(w), int(h)
    except Exception:
        return 1920, 1080


def normalize_clip_to_vertical(
    raw_clip_path: str,
    output_clip_path: str,
    duration_sec: float = 4.0,
    banner_overlay_path: Optional[str] = None
):
    """
    Normalizes any video clip to 1080x1920 30fps:
    - If clip is vertical (aspect ratio <= 9:16 + 0.05):
      Render it cleanly full-screen (1080x1920) WITHOUT forcing top/bottom banners.
    - If clip is wider than 9:16 (landscape or square):
      Scale to 1080px width (scale=1080:-2) centered over a blurred, darkened 1080x1920
      copy of itself (boxblur=20:5,eq=brightness=-0.15).
      If banner_overlay_path is provided, overlay the high-contrast headline banner
      and key callout onto the top and bottom blurred gaps.
    """
    w, h = get_video_dimensions(raw_clip_path)
    aspect = w / max(1, h)
    target_aspect = 1080.0 / 1920.0  # 0.5625

    if aspect <= (target_aspect + 0.05):
        # Clip is already vertical: render full-screen cleanly without banners
        cmd = [
            "ffmpeg", "-y",
            "-i", raw_clip_path,
            "-an",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30",
            "-t", f"{duration_sec:.2f}",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-pix_fmt", "yuv420p",
            output_clip_path
        ]
    else:
        # Clip is landscape or square: blurred background fit + centered foreground
        if banner_overlay_path and os.path.exists(banner_overlay_path):
            filter_complex = (
                "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                "boxblur=20:5,eq=brightness=-0.15[bg];"
                "[0:v]scale=1080:-2[fg];"
                "[bg][fg]overlay=(W-w)/2:(H-h)/2[composite];"
                "[composite][1:v]overlay=0:0,fps=30[v]"
            )
            cmd = [
                "ffmpeg", "-y",
                "-i", raw_clip_path,
                "-i", banner_overlay_path,
                "-an",
                "-filter_complex", filter_complex,
                "-map", "[v]",
                "-t", f"{duration_sec:.2f}",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-pix_fmt", "yuv420p",
                output_clip_path
            ]
        else:
            filter_complex = (
                "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                "boxblur=20:5,eq=brightness=-0.15[bg];"
                "[0:v]scale=1080:-2[fg];"
                "[bg][fg]overlay=(W-w)/2:(H-h)/2,fps=30[v]"
            )
            cmd = [
                "ffmpeg", "-y",
                "-i", raw_clip_path,
                "-an",
                "-filter_complex", filter_complex,
                "-map", "[v]",
                "-t", f"{duration_sec:.2f}",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-pix_fmt", "yuv420p",
                output_clip_path
            ]

    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def _fetch_pixabay_video(query: str, api_key: str) -> Optional[Dict[str, Any]]:
    """
    Primary: Queries Pixabay Videos API with orientation='vertical' (min_width=1080) first.
    Falls back to general video clips only if fewer than 3 vertical clips are returned.
    """
    if not api_key:
        return None

    # Step 1: Vertical-first query with min_width=1080
    vert_url = (
        f"https://pixabay.com/api/videos/?key={api_key}"
        f"&q={requests.utils.quote(query)}"
        f"&video_type=film&orientation=vertical&min_width=1080&per_page=10"
    )
    try:
        resp = requests.get(vert_url, timeout=12)
        if resp.status_code == 200:
            hits = resp.json().get("hits", [])
            if len(hits) >= 3:
                logger.info(f"Found {len(hits)} vertical video hits for '{query}'.")
                for hit in hits:
                    videos = hit.get("videos", {})
                    chosen = videos.get("large") or videos.get("medium") or videos.get("small")
                    if chosen and chosen.get("url"):
                        return {
                            "type": "video",
                            "source": "Pixabay Video (Vertical)",
                            "id": str(hit.get("id")),
                            "creator": hit.get("user", "Pixabay Creator"),
                            "url": hit.get("pageURL", f"https://pixabay.com/videos/id-{hit.get('id')}"),
                            "download_url": chosen.get("url")
                        }
            else:
                logger.info(f"Only {len(hits)} vertical hits for '{query}'. Falling back to general video search.")
    except Exception as e:
        logger.warning(f"Pixabay Vertical Videos API warning for '{query}': {e}")

    # Step 2: Fall back to general video search
    gen_url = (
        f"https://pixabay.com/api/videos/?key={api_key}"
        f"&q={requests.utils.quote(query)}"
        f"&video_type=film&per_page=10"
    )
    try:
        resp = requests.get(gen_url, timeout=12)
        if resp.status_code == 200:
            hits = resp.json().get("hits", [])
            if len(hits) >= 2:
                for hit in hits:
                    videos = hit.get("videos", {})
                    chosen = videos.get("large") or videos.get("medium") or videos.get("small")
                    if chosen and chosen.get("url"):
                        return {
                            "type": "video",
                            "source": "Pixabay Video",
                            "id": str(hit.get("id")),
                            "creator": hit.get("user", "Pixabay Creator"),
                            "url": hit.get("pageURL", f"https://pixabay.com/videos/id-{hit.get('id')}"),
                            "download_url": chosen.get("url")
                        }
            else:
                logger.info(f"Pixabay returned only {len(hits)} general video hit(s) for '{query}'. Triggering Image fallback.")
    except Exception as e:
        logger.warning(f"Pixabay General Videos API warning for '{query}': {e}")

    return None


def _fetch_pixabay_image(query: str, api_key: str) -> Optional[Dict[str, Any]]:
    """
    Fallback: Queries Pixabay Images API with orientation=vertical
    for high-res photography to animate into smooth 4-second video via FFmpeg zoompan.
    """
    if not api_key:
        return None

    url = f"https://pixabay.com/api/?key={api_key}&q={requests.utils.quote(query)}&orientation=vertical&image_type=photo&per_page=5"
    try:
        resp = requests.get(url, timeout=12)
        if resp.status_code == 200:
            hits = resp.json().get("hits", [])
            if hits:
                hit = hits[0]
                img_url = hit.get("largeImageURL") or hit.get("webformatURL")
                if img_url:
                    return {
                        "type": "image",
                        "source": "Pixabay Image",
                        "id": str(hit.get("id")),
                        "creator": hit.get("user", "Pixabay Photographer"),
                        "url": hit.get("pageURL", f"https://pixabay.com/photos/id-{hit.get('id')}"),
                        "download_url": img_url
                    }
    except Exception as e:
        logger.warning(f"Pixabay Images API warning for '{query}': {e}")

    return None


def _fetch_pixabay_illustration(query: str, api_key: str) -> Optional[Dict[str, Any]]:
    """
    Whiteboard mode: Queries Pixabay for clean, isolated illustrations/vectors on white backgrounds.
    Tries image_type=illustration with colors=white first, then falls back to general illustration.
    """
    if not api_key:
        return None

    encoded_q = requests.utils.quote(query)
    # Step 1: Isolated illustrations on white background
    url_white = (
        f"https://pixabay.com/api/?key={api_key}"
        f"&q={encoded_q}&image_type=illustration&colors=white&per_page=5"
    )
    try:
        resp = requests.get(url_white, timeout=10)
        if resp.status_code == 200:
            hits = resp.json().get("hits", [])
            if hits:
                hit = hits[0]
                img_url = hit.get("largeImageURL") or hit.get("webformatURL")
                if img_url:
                    return {
                        "type": "illustration",
                        "source": "Pixabay Illustration",
                        "id": str(hit.get("id")),
                        "creator": hit.get("user", "Pixabay Illustrator"),
                        "url": hit.get("pageURL", f"https://pixabay.com/illustrations/id-{hit.get('id')}"),
                        "download_url": img_url
                    }
    except Exception as e:
        logger.warning(f"Pixabay white illustration query warning for '{query}': {e}")

    # Step 2: General illustration fallback
    url_gen = (
        f"https://pixabay.com/api/?key={api_key}"
        f"&q={encoded_q}&image_type=illustration&per_page=5"
    )
    try:
        resp2 = requests.get(url_gen, timeout=10)
        if resp2.status_code == 200:
            hits = resp2.json().get("hits", [])
            if hits:
                hit = hits[0]
                img_url = hit.get("largeImageURL") or hit.get("webformatURL")
                if img_url:
                    return {
                        "type": "illustration",
                        "source": "Pixabay Illustration",
                        "id": str(hit.get("id")),
                        "creator": hit.get("user", "Pixabay Illustrator"),
                        "url": hit.get("pageURL", f"https://pixabay.com/illustrations/id-{hit.get('id')}"),
                        "download_url": img_url
                    }
    except Exception as e2:
        logger.warning(f"Pixabay general illustration query warning for '{query}': {e2}")

    return None


def download_broll_clip(
    query: str,
    output_clip_path: str,
    pixabay_key: str,
    duration_sec: float = 4.0,
    banner_overlay_path: Optional[str] = None
) -> Dict[str, Any]:
    """
    Fetches B-roll clip using Pixabay as the primary engine:
    1. Tries Pixabay Videos API (orientation=vertical first, general fallback).
    2. If fewer hits, falls back to Pixabay Images API (orientation=vertical) with Ken Burns zoompan.
    3. Normalizes to 1080x1920:
       - Vertical clips: full-screen, no banners.
       - Wider clips: fit 1080px over blurred background (boxblur=20:5) + overlay top banner and key callouts.
    4. Mutes all audio (-an) and logs provenance ID, creator, and URL.
    5. Fallback: procedural synthetic background if API is offline.
    """
    meta = _fetch_pixabay_video(query, pixabay_key)
    if not meta:
        meta = _fetch_pixabay_image(query, pixabay_key)

    if meta and meta.get("download_url"):
        try:
            logger.info(f"Downloading {meta['source']} for '{query}'...")
            r = requests.get(meta["download_url"], stream=True, timeout=25)
            if r.status_code == 200:
                raw_download_path = f"{output_clip_path}_raw.tmp"
                with open(raw_download_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        f.write(chunk)

                if meta["type"] == "image":
                    logger.info(f"Applying Ken Burns zoompan animation to Pixabay photo (ID: {meta['id']})...")
                    anim_tmp_path = f"{output_clip_path}_anim.tmp.mp4"
                    anim_cmd = [
                        "ffmpeg", "-y", "-loop", "1",
                        "-i", raw_download_path,
                        "-vf", "zoompan=z='min(zoom+0.0015,1.22)':d=120:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30",
                        "-t", f"{duration_sec:.2f}",
                        "-c:v", "libx264",
                        "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p",
                        "-an",
                        anim_tmp_path
                    ]
                    subprocess.run(anim_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                    normalize_clip_to_vertical(anim_tmp_path, output_clip_path, duration_sec, banner_overlay_path=banner_overlay_path)
                    if os.path.exists(anim_tmp_path):
                        os.remove(anim_tmp_path)
                else:
                    logger.info(f"Normalizing Pixabay video stream (ID: {meta['id']}) to vertical...")
                    normalize_clip_to_vertical(raw_download_path, output_clip_path, duration_sec, banner_overlay_path=banner_overlay_path)

                if os.path.exists(raw_download_path):
                    os.remove(raw_download_path)

                return meta
        except Exception as e:
            logger.warning(f"Failed processing Pixabay asset for '{query}': {e}")

    # Fallback to procedural dark slate visual if Pixabay returned 0 hits
    logger.info(f"Generating procedural background for query '{query}'")
    cmd = [
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "color=c=0x0f172a:s=1080x1920:d=6,format=yuv420p",
        "-t", f"{duration_sec:.2f}",
        "-c:v", "libx264", "-preset", "ultrafast",
        output_clip_path
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {
        "type": "synthetic",
        "source": "AutoGram Engine",
        "id": f"syn_{uuid.uuid4().hex[:6]}",
        "creator": "AutoGram Synthetic Engine",
        "url": "https://github.com/autogram-cloud-engine/procedural"
    }


def _get_font(size: int, bold: bool = True):
    possible_fonts = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf" if bold else "C:\\Windows\\Fonts\\arial.ttf"
    ]
    for pf in possible_fonts:
        if os.path.exists(pf):
            try:
                return ImageFont.truetype(pf, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def generate_non_vertical_banner(
    title: str,
    niche: str,
    category_pill: Optional[str],
    key_callout: Optional[str],
    output_png_path: str
):
    """
    Renders an on-screen transparent PNG overlay (1080x1920) used ONLY when a B-roll clip is non-vertical (landscape/square).
    Fills the top blurred gap (y=70–330) with:
    - High-contrast category pill badge (e.g. 'DIY TECH', 'HAIR & SKIN', 'TAX SAVER')
    - 4-6 word headline title in bold uppercase
    - Accent bar
    And fills the bottom blurred gap (y=1380–1440) with:
    - Sleek key info callout pill (e.g. 'SAVE ₹24,000 IN 2026', '3-MIN CHIN TUCK DAILY', 'AUTOMATE IN 3 STEPS')
    """
    palette = NICHE_PALETTES.get(niche, NICHE_PALETTES["indian_finance"])
    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Top Banner Container: y=70 to y=330
    banner_x0, banner_y0 = 60, 70
    banner_x1, banner_y1 = 1020, 330
    draw.rounded_rectangle(
        [(banner_x0, banner_y0), (banner_x1, banner_y1)],
        radius=24,
        fill=(15, 23, 42, 230),
        outline=palette["primary"],
        width=3
    )

    pill_text = (category_pill or palette.get("badge_text", "QUICK GUIDE")).upper()
    font_pill = _get_font(24, bold=True)
    font_title = _get_font(42, bold=True)
    font_callout = _get_font(28, bold=True)

    # Category Pill
    pill_w = max(220, len(pill_text) * 16 + 36)
    draw.rounded_rectangle(
        [(banner_x0 + 30, banner_y0 + 24), (banner_x0 + 30 + pill_w, banner_y0 + 68)],
        radius=12,
        fill=palette["badge_bg"]
    )
    draw.text((banner_x0 + 48, banner_y0 + 32), pill_text, fill=(255, 255, 255, 255), font=font_pill)

    # Accent bar
    draw.line(
        [(banner_x0 + 30 + pill_w + 20, banner_y0 + 46), (banner_x1 - 30, banner_y0 + 46)],
        fill=palette["primary"],
        width=3
    )

    # Headline text wrapped
    clean_title = title.upper()
    words = clean_title.split()
    lines = []
    curr = []
    for w in words:
        curr.append(w)
        if len(" ".join(curr)) > 26:
            lines.append(" ".join(curr[:-1]))
            curr = [w]
    if curr:
        lines.append(" ".join(curr))

    title_y = banner_y0 + 86
    for line in lines[:2]:
        draw.text((banner_x0 + 30, title_y), line, fill=(255, 255, 255, 255), font=font_title)
        title_y += 52

    # Bottom Key Info Callout: y=1380 to y=1440 (placed above kinetic subtitles at y=1500)
    if key_callout:
        callout_text = f"⚡ {key_callout.upper()}"
        callout_w = min(920, len(callout_text) * 18 + 48)
        cx0 = int((1080 - callout_w) / 2)
        cy0 = 1380
        cx1 = cx0 + callout_w
        cy1 = cy0 + 58
        draw.rounded_rectangle(
            [(cx0, cy0), (cx1, cy1)],
            radius=16,
            fill=(15, 23, 42, 230),
            outline=palette["accent"],
            width=2
        )
        draw.text((cx0 + 24, cy0 + 12), callout_text, fill=palette["accent"], font=font_callout)

    img.save(output_png_path, "PNG")


def generate_cover_thumbnail(
    video_path: str,
    topic_title: str,
    niche: str,
    category_pill: Optional[str],
    output_cover_path: str
):
    """
    Generates a crisp 1080x1920 Reel/Shorts cover thumbnail with high-contrast typography,
    accent bar, and category pill over the video frame at 2.5s.
    """
    palette = NICHE_PALETTES.get(niche, NICHE_PALETTES["indian_finance"])

    temp_frame_path = f"{output_cover_path}.tmp_frame.jpg"
    frame_cmd = [
        "ffmpeg", "-y",
        "-ss", "00:00:02.500",
        "-i", video_path,
        "-vframes", "1",
        "-q:v", "2",
        temp_frame_path
    ]
    extracted = False
    try:
        subprocess.run(frame_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        if os.path.exists(temp_frame_path) and os.path.getsize(temp_frame_path) > 1000:
            extracted = True
    except Exception as e:
        logger.warning(f"Frame extraction failed: {e}")

    if extracted:
        try:
            base_img = Image.open(temp_frame_path).convert("RGBA")
            if base_img.size != (1080, 1920):
                base_img = base_img.resize((1080, 1920), Image.Resampling.LANCZOS)
        except Exception:
            base_img = Image.new("RGBA", (1080, 1920), (15, 23, 42, 255))
        try:
            os.remove(temp_frame_path)
        except Exception:
            pass
    else:
        base_img = Image.new("RGBA", (1080, 1920), (15, 23, 42, 255))

    overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Dark glass scrim for text legibility in central region (y=500 to y=1200)
    card_x0, card_y0 = 60, 520
    card_x1, card_y1 = 1020, 1180
    draw.rounded_rectangle(
        [(card_x0, card_y0), (card_x1, card_y1)],
        radius=28,
        fill=(10, 15, 30, 225),
        outline=palette["primary"],
        width=4
    )

    pill_text = (category_pill or palette.get("badge_text", "SMART GUIDE")).upper()
    font_pill = _get_font(26, bold=True)
    font_title = _get_font(58, bold=True)
    font_sub = _get_font(30, bold=True)

    pill_w = max(240, len(pill_text) * 18 + 40)
    draw.rounded_rectangle(
        [(card_x0 + 40, card_y0 + 40), (card_x0 + 40 + pill_w, card_y0 + 92)],
        radius=14,
        fill=palette["badge_bg"]
    )
    draw.text((card_x0 + 60, card_y0 + 50), pill_text, fill=(255, 255, 255, 255), font=font_pill)

    # Accent colored indicator bar
    draw.rectangle(
        [(card_x0 + 40, card_y0 + 115), (card_x0 + 180, card_y0 + 123)],
        fill=palette["primary"]
    )

    # Headline text wrapped in 2-3 lines with high contrast drop shadow
    words = topic_title.upper().split()
    lines = []
    curr = []
    for w in words:
        curr.append(w)
        if len(" ".join(curr)) > 20:
            lines.append(" ".join(curr[:-1]))
            curr = [w]
    if curr:
        lines.append(" ".join(curr))

    y_text = card_y0 + 150
    for line in lines[:3]:
        draw.text((card_x0 + 42, y_text + 2), line, fill=(0, 0, 0, 200), font=font_title)
        draw.text((card_x0 + 40, y_text), line, fill=(255, 255, 255, 255), font=font_title)
        y_text += 72

    draw.text((card_x0 + 40, card_y1 - 65), "TAP TO WATCH • SAVE FOR LATER", fill=palette["accent"], font=font_sub)

    final_img = Image.alpha_composite(base_img, overlay).convert("RGB")
    final_img.save(output_cover_path, "JPEG", quality=95)
    logger.info(f"Generated custom Reel cover thumbnail: {output_cover_path}")


def generate_pillow_visual_card(title: str, body: str, niche: str, output_png_path: str):
    """
    Renders an on-screen data/key-point card with high-definition styling
    (rounded glassmorphism card, glowing border, crisp Indian niche styling).
    Dimensions: 1080 x 1920 with transparent background.
    Safe Zone: Centered between Y=420 and Y=840 so it never overlaps mobile UI controls.
    """
    palette = NICHE_PALETTES.get(niche, NICHE_PALETTES["indian_finance"])

    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    card_x0, card_y0 = 80, 420
    card_x1, card_y1 = 1000, 840
    radius = 32

    draw.rounded_rectangle(
        [(card_x0, card_y0), (card_x1, card_y1)],
        radius=radius,
        fill=palette["card_bg"],
        outline=palette["primary"],
        width=4
    )

    badge_w, badge_h = 360, 48
    badge_x0 = card_x0 + 40
    badge_y0 = card_y0 + 36
    draw.rounded_rectangle(
        [(badge_x0, badge_y0), (badge_x0 + badge_w, badge_y0 + badge_h)],
        radius=14,
        fill=palette["badge_bg"]
    )

    font_bold = None
    font_badge = None
    font_regular = None
    possible_fonts = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf"
    ]
    for pf in possible_fonts:
        if os.path.exists(pf):
            try:
                font_bold = ImageFont.truetype(pf, 38)
                font_badge = ImageFont.truetype(pf, 22)
                reg_path = pf.replace("-Bold", "").replace("bd.ttf", ".ttf")
                font_regular = ImageFont.truetype(reg_path if os.path.exists(reg_path) else pf, 32)
                break
            except Exception:
                pass

    if not font_bold:
        font_bold = ImageFont.load_default()
        font_badge = ImageFont.load_default()
        font_regular = ImageFont.load_default()

    draw.text((badge_x0 + 20, badge_y0 + 12), palette["badge_text"], fill=(255, 255, 255, 255), font=font_badge)

    title_text = title[:45].upper()
    draw.text((card_x0 + 40, card_y0 + 110), title_text, fill=(255, 255, 255, 255), font=font_bold)
    draw.line([(card_x0 + 40, card_y0 + 175), (card_x1 - 40, card_y0 + 175)], fill=(255, 255, 255, 60), width=2)

    body_y = card_y0 + 200
    words = body.split()
    lines = []
    current_line = []

    for word in words:
        current_line.append(word)
        if len(" ".join(current_line)) > 36:
            lines.append(" ".join(current_line[:-1]))
            current_line = [word]
    if current_line:
        lines.append(" ".join(current_line))

    for line in lines[:4]:
        draw.text((card_x0 + 40, body_y), line, fill=(226, 232, 240, 255), font=font_regular)
        body_y += 46

    img.save(output_png_path, "PNG")


def convert_srt_to_dynamic_ass(srt_path: str, ass_path: str):
    """
    Converts raw SRT into a punchy .ass subtitle track
    styled specifically for 9:16 mobile viewers (centered, bold yellow/white, black outline,
    positioned safely above Instagram/Shorts bottom engagement bars at MarginV=430).
    """
    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: AutoGramCaptions,DejaVu Sans,62,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,40,40,430,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    if not os.path.exists(srt_path):
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(ass_header)
        return

    with open(srt_path, "r", encoding="utf-8") as f:
        srt_content = f.read().strip()

    entries = srt_content.split("\n\n")
    for entry in entries:
        lines = entry.strip().split("\n")
        if len(lines) >= 3:
            time_line = lines[1]
            text_lines = " ".join(lines[2:]).strip()

            if "-->" in time_line:
                start_raw, end_raw = time_line.split("-->")
                start_clean = start_raw.strip().replace(",", ".")
                end_clean = end_raw.strip().replace(",", ".")

                def format_ass_time(ts_str):
                    parts = ts_str.split(":")
                    h = int(parts[0])
                    m = int(parts[1])
                    s_ms = parts[2].split(".")
                    s = int(s_ms[0])
                    cs = int(s_ms[1][:2]) if len(s_ms) > 1 else 0
                    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

                start_ass = format_ass_time(start_clean)
                end_ass = format_ass_time(end_clean)
                clean_text = text_lines.replace("\n", " ").upper()
                events.append(f"Dialogue: 0,{start_ass},{end_ass},AutoGramCaptions,,0,0,0,,{clean_text}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(events) + "\n")


def _ensure_pen_sprite(assets_dir: str = "assets") -> str:
    """
    Ensures assets/pen_hand.png exists with a clean tilted drawing stylus sprite.
    Tip is at (20, 140) pointing diagonally down-left at 45 degrees in a 160x160 RGBA canvas.
    """
    os.makedirs(assets_dir, exist_ok=True)
    pen_path = os.path.join(assets_dir, "pen_hand.png")
    if os.path.exists(pen_path) and os.path.getsize(pen_path) > 512:
        return pen_path

    size = 160
    pen_img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(pen_img)

    # Drawing tip: needle point at (20, 140)
    nib_pts = [(20, 140), (28, 126), (34, 132)]
    draw.polygon(nib_pts, fill=(35, 35, 38, 255))

    # Metallic nib collar
    collar_pts = [(28, 126), (34, 132), (48, 118), (42, 112)]
    draw.polygon(collar_pts, fill=(185, 190, 200, 255))

    # Sleek pen barrel (angled at 45 deg)
    barrel_pts = [(42, 112), (48, 118), (124, 42), (118, 36)]
    draw.polygon(barrel_pts, fill=(245, 245, 248, 255))

    # Electric blue accent ring
    ring_pts = [(62, 92), (68, 98), (74, 92), (68, 86)]
    draw.polygon(ring_pts, fill=(37, 99, 235, 255))

    # Stylus cap / top
    rear_pts = [(118, 36), (124, 42), (142, 24), (136, 18)]
    draw.polygon(rear_pts, fill=(70, 75, 85, 255))

    pen_img.save(pen_path)
    logger.info(f"Generated procedural pen sprite at {pen_path}")
    return pen_path


def _simplify_query_for_search(raw_query: str, max_words: int = 4) -> str:
    """
    Extracts 2-4 concrete, literal subject words from a prompt, stripping fillers and punctuation.
    e.g., 'A Close Up Of Fresh Indian Amla Fruit On Table' -> 'amla fruit'
    e.g., 'bowl of roasted chana' -> 'bowl roasted chana'
    e.g., 'Indian Index Fund Growth Chart With Numbers' -> 'index fund growth chart'
    """
    clean = re.sub(r"[#*_\(\)\[\]]", " ", raw_query)
    stop_words = {
        "close", "up", "of", "fresh", "indian", "table", "a", "an", "the", "in", "on", "at",
        "with", "and", "or", "for", "from", "showing", "view", "background",
        "shot", "high", "quality", "hd", "4k", "cinematic", "real", "realistic",
        "isolated", "minimal", "vector", "illustration", "photo", "image", "concept", "person"
    }
    words = [w.strip() for w in clean.split() if w.strip().lower() not in stop_words and len(w.strip()) > 1]
    if not words:
        words = [w.strip() for w in clean.split() if len(w.strip()) > 1]
    return " ".join(words[:max_words]) if words else "concept"


def _extract_core_noun(query: str) -> str:
    """Extracts a tight 2-word core subject noun for reliable fallback retries."""
    words = [w for w in query.split() if len(w) > 2]
    if len(words) >= 2:
        return f"{words[-2]} {words[-1]}"
    elif words:
        return words[0]
    return "concept"


def _is_valid_image(img_path: str) -> bool:
    """Verifies image file exists, opens cleanly in PIL, and has reasonable pixel variance (not blank/X)."""
    if not os.path.exists(img_path) or os.path.getsize(img_path) < 2048:
        return False
    try:
        with Image.open(img_path) as im:
            im.verify()
        with Image.open(img_path) as im:
            gray = im.convert("L")
            arr = np.array(gray, dtype=np.float32)
            if np.var(arr) < 80:
                logger.warning(f"Image {img_path} has low variance ({np.var(arr):.1f}); rejecting blank/flat image.")
                return False
        return True
    except Exception as e:
        logger.warning(f"Image validation check failed for {img_path}: {e}")
        return False


def _draw_procedural_whiteboard_icon(niche: str, query: str, out_path: str):
    """
    Procedurally draws a crisp, high-variance educational line-art illustration matching the topic.
    Guaranteed 100% reliable fallback: NEVER draws a square with diagonal X lines.
    """
    size = 1024
    img = Image.new("RGB", (size, size), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    stroke_color = (38, 40, 48)

    q_lower = query.lower()

    if niche == "desi_fitness" or any(k in q_lower for k in ("fitness", "protein", "diet", "gym", "amla", "paneer", "chana", "sattu", "health", "bowl", "food")):
        if any(food_k in q_lower for food_k in ("chana", "sattu", "paneer", "amla", "bowl", "food", "diet", "meal")):
            # Clean nutrition bowl with legumes/grain dots and rising leaf emblem
            draw.arc([280, 480, 744, 760], 0, 180, fill=stroke_color, width=14)
            draw.line([(280, 620), (744, 620)], fill=stroke_color, width=14)
            # Bowl pedestal base
            draw.line([(420, 755), (604, 755)], fill=stroke_color, width=12)
            draw.line([(450, 720), (420, 755)], fill=stroke_color, width=10)
            draw.line([(574, 720), (604, 755)], fill=stroke_color, width=10)
            # Food grains / roasted legumes inside bowl
            food_dots = [
                (380, 570), (430, 540), (480, 560), (530, 530), (580, 560), (630, 580),
                (410, 590), (470, 595), (520, 580), (570, 595), (460, 520), (500, 510)
            ]
            for dx, dy in food_dots:
                draw.ellipse([dx - 14, dy - 14, dx + 14, dy + 14], fill=stroke_color)
            # Nutrition leaf emblem rising from bowl
            draw.arc([460, 360, 560, 480], 45, 225, fill=stroke_color, width=8)
            draw.arc([460, 360, 560, 480], 225, 45, fill=stroke_color, width=8)
            draw.line([(510, 480), (510, 360)], fill=stroke_color, width=6)
        else:
            # Clean nutrition scale / barbell emblem
            draw.ellipse([260, 260, 764, 764], outline=stroke_color, width=12)
            # Weighing balance needle and pivot
            draw.polygon([(512, 360), (496, 520), (528, 520)], fill=stroke_color)
            draw.ellipse([492, 500, 532, 540], fill=stroke_color)
            # Balance scale beam
            draw.line([(320, 560), (704, 560)], fill=stroke_color, width=14)
            draw.line([(360, 560), (360, 680)], fill=stroke_color, width=8)
            draw.line([(664, 560), (664, 680)], fill=stroke_color, width=8)
            # Scale pans
            draw.arc([310, 640, 410, 720], 0, 180, fill=stroke_color, width=10)
            draw.arc([614, 640, 714, 720], 0, 180, fill=stroke_color, width=10)
            # Calibration ticks
            for angle_deg in range(210, 340, 30):
                rad = math.radians(angle_deg)
                x1 = int(512 + 200 * math.cos(rad))
                y1 = int(512 + 200 * math.sin(rad))
                x2 = int(512 + 230 * math.cos(rad))
                y2 = int(512 + 230 * math.sin(rad))
                draw.line([(x1, y1), (x2, y2)], fill=stroke_color, width=8)

    elif niche == "indian_finance" or any(k in q_lower for k in ("finance", "tax", "money", "rupee", "sip", "sebi", "stock")):
        # Financial growth chart with upward trend arrow & Rupee badge
        draw.rectangle([200, 200, 824, 824], outline=stroke_color, width=12)
        # Axes
        draw.line([(260, 760), (780, 760)], fill=stroke_color, width=10)
        draw.line([(260, 760), (260, 260)], fill=stroke_color, width=10)
        # Upward exponential curve
        curve_pts = [(280, 720), (380, 680), (480, 600), (580, 470), (720, 320)]
        for i in range(len(curve_pts) - 1):
            draw.line([curve_pts[i], curve_pts[i + 1]], fill=stroke_color, width=14)
            draw.ellipse([curve_pts[i][0] - 12, curve_pts[i][1] - 12, curve_pts[i][0] + 12, curve_pts[i][1] + 12], fill=stroke_color)
        # Arrowhead
        draw.polygon([(720, 320), (660, 330), (710, 380)], fill=stroke_color)
        # Rupee symbol circle badge in top-left
        draw.ellipse([310, 280, 430, 400], outline=stroke_color, width=8)
        draw.line([(345, 315), (395, 315)], fill=stroke_color, width=8)
        draw.line([(345, 335), (395, 335)], fill=stroke_color, width=8)
        draw.arc([335, 335, 395, 375], 270, 90, fill=stroke_color, width=8)
        draw.line([(355, 370), (390, 390)], fill=stroke_color, width=8)

    elif niche == "ai_workflows" or any(k in q_lower for k in ("ai", "workflow", "n8n", "tool", "automation", "tech", "code")):
        # Interconnected workflow pipeline diagram + gear icon
        draw.rectangle([200, 200, 824, 824], outline=stroke_color, width=12)
        # Pipeline nodes
        nodes = [(320, 512), (512, 360), (512, 664), (704, 512)]
        for nx, ny in nodes:
            draw.rectangle([nx - 55, ny - 55, nx + 55, ny + 55], outline=stroke_color, width=10)
        # Connecting arrows
        draw.line([(375, 512), (457, 360)], fill=stroke_color, width=8)
        draw.line([(375, 512), (457, 664)], fill=stroke_color, width=8)
        draw.line([(567, 360), (649, 512)], fill=stroke_color, width=8)
        draw.line([(567, 664), (649, 512)], fill=stroke_color, width=8)
        # Mini gear teeth on center nodes
        draw.ellipse([487, 487, 537, 537], outline=stroke_color, width=8)

    else:
        # General Educational Concept: Lightbulb / Checkmark Emblem
        draw.ellipse([260, 260, 764, 764], outline=stroke_color, width=12)
        # Checkmark inside circle
        draw.line([(360, 520), (470, 630)], fill=stroke_color, width=16)
        draw.line([(470, 630), (670, 410)], fill=stroke_color, width=16)
        # Subtle radiating insight lines
        for ang in (30, 75, 120, 165, 210, 255, 300, 345):
            rad = math.radians(ang)
            x1 = int(512 + 270 * math.cos(rad))
            y1 = int(512 + 270 * math.sin(rad))
            x2 = int(512 + 310 * math.cos(rad))
            y2 = int(512 + 310 * math.sin(rad))
            draw.line([(x1, y1), (x2, y2)], fill=stroke_color, width=8)

    img.save(out_path)
    logger.info(f"Generated clean procedural whiteboard vector icon for '{query}' at {out_path}")


def _derive_section_label(idx: int, total_scenes: int, niche: str) -> Tuple[str, str]:
    """
    Returns clean viewer-facing (section_label, callout_text) for scene idx:
    e.g. ('MYTH #1', 'COMMON CLAIM'), ('GROUND TRUTH #1', 'SCIENCE FACT').
    """
    if niche == "desi_fitness":
        labels = [
            ("THE REALITY", "HEALTH CHECK"),
            ("MYTH #1", "COMMON CLAIM"),
            ("GROUND TRUTH #1", "NUTRITION FACT"),
            ("MYTH #2", "WHAT DIETS SAY"),
            ("GROUND TRUTH #2", "ACTUAL SCIENCE"),
            ("STEP #1", "DAILY PORTION"),
            ("STEP #2", "MACRO SPLIT"),
            ("THE VERDICT", "ACTIONABLE RULE"),
        ]
    elif niche == "indian_finance":
        labels = [
            ("MONEY HOOK", "TAX & WEALTH"),
            ("MYTH #1", "OLD ADVICE"),
            ("GROUND TRUTH #1", "THE REAL MATH"),
            ("MYTH #2", "BANK CLAIM"),
            ("GROUND TRUTH #2", "NET RETURNS"),
            ("STEP #1", "SMART SETUP"),
            ("STEP #2", "COMPOUNDING"),
            ("THE VERDICT", "FINANCIAL ACTION"),
        ]
    else:
        labels = [
            ("AI SHORTCUT", "QUICK OVERVIEW"),
            ("STEP #1", "WORKFLOW TRIGGER"),
            ("STEP #2", "AI AUTOMATION"),
            ("STEP #3", "DATA PIPELINE"),
            ("PRO TIP", "AVOID API TRAPS"),
            ("THE RESULT", "10X EFFICIENCY"),
            ("ACTION PLAN", "TEST TODAY"),
        ]
    if idx < len(labels):
        return labels[idx]
    return (f"POINT #{idx + 1}", "KEY TAKEAWAY")


def _get_whiteboard_font(size: int = 52):
    """Loads Patrick Hand or Caveat handwritten font, with local caching and DejaVu fallback."""
    tmp_dir = tempfile.gettempdir()
    font_path = os.path.join(tmp_dir, "PatrickHand-Regular.ttf")
    if not os.path.exists(font_path):
        try:
            url = "https://raw.githubusercontent.com/google/fonts/main/ofl/patrickhand/PatrickHand-Regular.ttf"
            r = requests.get(url, timeout=5)
            if r.status_code == 200 and len(r.content) > 1024:
                with open(font_path, "wb") as f:
                    f.write(r.content)
        except Exception as e:
            logger.warning(f"Could not download PatrickHand font ({e}); falling back to system font.")

    if os.path.exists(font_path):
        try:
            return ImageFont.truetype(font_path, size)
        except Exception:
            pass
    return _get_font(size, bold=True)


def _convert_to_pencil_sketch(image_path: str, output_path: str) -> str:
    """
    Converts visual to a crisp black-and-white line-art sketch:
    - Pure #FFFFFF background (zero grey background haze)
    - Sharp dark charcoal/black strokes (#1A1A1A)
    - Uses OpenCV GaussianBlur + adaptiveThreshold + dodge blend with white-point clipping (>175 -> 255)
    - High-quality PIL/NumPy fallback that produces the exact same pure white + sharp black output
    """
    try:
        import cv2
        img = cv2.imread(image_path)
        if img is not None:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            blurred = cv2.GaussianBlur(gray, (5, 5), 0)
            # Adaptive thresholding extracts clean contours/edges directly
            thresh = cv2.adaptiveThreshold(
                blurred,
                255,
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY,
                15,
                8
            )
            # Inverted blur for dodge blend
            inv = cv2.bitwise_not(gray)
            dodge_blur = cv2.GaussianBlur(inv, (21, 21), 0)
            dodge = cv2.divide(gray, 255 - dodge_blur, scale=256)

            # Combine: strokes exist where thresh is dark or dodge is dark
            combined = np.minimum(thresh, dodge)

            # Force pure #FFFFFF on anything with luminance > 175
            sketch = np.full_like(combined, 255)
            # Map strokes (combined <= 175) to sharp dark charcoal #1A1A1A (value ~ 26 to 48)
            stroke_mask = combined <= 175
            sketch[stroke_mask] = np.clip(combined[stroke_mask] * 0.35, 26, 48).astype(np.uint8)

            cv2.imwrite(output_path, sketch)
            return output_path
    except Exception as e:
        logger.warning(f"OpenCV pencil sketch filter note: {e}. Using PIL fallback.")

    # High quality PIL/Scipy fallback (Identical pure white #FFFFFF + sharp #1A1A1A strokes)
    from PIL import ImageFilter, ImageOps
    pil_img = Image.open(image_path).convert("L")
    arr = np.array(pil_img, dtype=np.float32)

    blur_img = pil_img.filter(ImageFilter.GaussianBlur(radius=2))
    blur_arr = np.array(blur_img, dtype=np.float32)

    inv_img = ImageOps.invert(pil_img).filter(ImageFilter.GaussianBlur(radius=8))
    inv_arr = np.array(inv_img, dtype=np.float32)
    dodge = np.clip((arr * 256.0) / (255.0 - inv_arr + 1e-5), 0, 255)

    # Adaptive edge detection: pixels darker than local blurred neighborhood
    diff = blur_arr - arr
    edge_mask = diff > 4.5

    # Any pixel not a strong edge or with dodge > 175 is clamped to pure 255 (#FFFFFF)
    output = np.full_like(dodge, 255.0)

    # Stroke pixels mapped to sharp dark charcoal #1A1A1A (26 to 48)
    stroke_intensity = np.clip(dodge[edge_mask] / 175.0, 0.0, 1.0)
    output[edge_mask] = 26.0 + stroke_intensity * 22.0
    output[~edge_mask] = 255.0

    output_uint8 = np.clip(output, 0, 255).astype(np.uint8)
    Image.fromarray(output_uint8).save(output_path)
    return output_path


def _fetch_whiteboard_visual(
    query: str,
    out_path: str,
    idx: int,
    niche: str = "",
    pixabay_key: str = ""
) -> Dict[str, str]:
    """
    Multi-tiered visual retriever for whiteboard explainer:
    1. Pollinations.ai line-art (model=turbo, appending 'minimalist black line art illustration white background')
    2. Pixabay Illustrations API (isolated vector/illustration on white background)
    3. Wikimedia Commons public domain diagram/illustration search
    4. Fallback guard: retry with 2-word simplified noun query
    5. Clean procedural vector line art (Guaranteed: zero broken X placeholder)
    Logs exact visual_query and image source URL per scene for easy verification.
    """
    subject_query = _simplify_query_for_search(query, max_words=4)
    raw_download_path = out_path + ".raw.jpg"
    meta = {"source": "Pollinations.ai", "id": f"poll_{idx}", "creator": "AI Line Art", "url": "ai"}

    download_ok = False
    logger.info(f"Scene #{idx} Whiteboard Visual Search: visual_query='{subject_query}' (raw='{query}')")

    # Tier 1: Pollinations AI Turbo line-art
    try:
        encoded_prompt = urllib.parse.quote(
            f"{subject_query} minimalist black line art illustration white background no shading no color no text"
        )
        pollinations_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true&seed={idx + 42}&model=turbo"
        resp = requests.get(pollinations_url, timeout=12)
        if resp.status_code == 200 and len(resp.content) > 2048:
            with open(raw_download_path, "wb") as f:
                f.write(resp.content)
            if _is_valid_image(raw_download_path):
                meta = {
                    "source": "Pollinations.ai",
                    "id": f"poll_{idx}",
                    "creator": "AI Line Art",
                    "url": pollinations_url
                }
                logger.info(f"Scene #{idx} Whiteboard Visual MATCH: visual_query='{subject_query}', source='Pollinations.ai', url='{pollinations_url}'")
                download_ok = True
    except Exception as e:
        logger.warning(f"Pollinations.ai visual fetch error ({e}); falling back to Pixabay...")

    # Tier 2: Pixabay isolated illustrations on white background
    if not download_ok:
        pb_ill = _fetch_pixabay_illustration(subject_query, pixabay_key)
        if pb_ill and pb_ill.get("download_url"):
            try:
                r_pb = requests.get(pb_ill["download_url"], timeout=12)
                if r_pb.status_code == 200 and len(r_pb.content) > 1024:
                    with open(raw_download_path, "wb") as f:
                        f.write(r_pb.content)
                    if _is_valid_image(raw_download_path):
                        meta = pb_ill
                        logger.info(f"Scene #{idx} Whiteboard Visual MATCH: visual_query='{subject_query}', source='Pixabay Illustration', url='{meta['url']}'")
                        download_ok = True
            except Exception as e_pb:
                logger.warning(f"Pixabay illustration download error: {e_pb}")

    # Tier 3: Wikimedia Commons search for high-res encyclopedic diagram/graphic
    if not download_ok:
        try:
            wiki_term = urllib.parse.quote(subject_query)
            wiki_url = f"https://en.wikipedia.org/w/api.php?action=query&format=json&prop=pageimages&pithumbsize=1024&titles={wiki_term}"
            r_w = requests.get(wiki_url, timeout=10)
            if r_w.status_code == 200:
                pages = r_w.json().get("query", {}).get("pages", {})
                for _, p_data in pages.items():
                    thumb = p_data.get("thumbnail", {}).get("source")
                    if thumb:
                        r_img = requests.get(thumb, timeout=12)
                        if r_img.status_code == 200:
                            with open(raw_download_path, "wb") as f:
                                f.write(r_img.content)
                            if _is_valid_image(raw_download_path):
                                meta = {"source": "Wikimedia", "id": f"wiki_{idx}", "creator": "Wikipedia", "url": thumb}
                                logger.info(f"Scene #{idx} Whiteboard Visual MATCH: visual_query='{subject_query}', source='Wikimedia', url='{thumb}'")
                                download_ok = True
                            break
        except Exception as e_wiki:
            logger.debug(f"Wikimedia visual fallback note: {e_wiki}")

    # Fallback Guard: Retry with simplified 2-word noun query if primary visual failed or was single-color
    if not download_ok:
        core_2word_noun = _extract_core_noun(subject_query)
        logger.warning(f"Scene #{idx} Primary search failed for '{subject_query}'. Retrying with simplified 2-word noun: '{core_2word_noun}'")
        try:
            encoded_retry = urllib.parse.quote(
                f"{core_2word_noun} minimalist black line art illustration white background no shading no text"
            )
            retry_url = f"https://image.pollinations.ai/prompt/{encoded_retry}?width=1024&height=1024&nologo=true&seed={idx + 99}&model=turbo"
            r_ret = requests.get(retry_url, timeout=10)
            if r_ret.status_code == 200 and len(r_ret.content) > 2048:
                with open(raw_download_path, "wb") as f:
                    f.write(r_ret.content)
                if _is_valid_image(raw_download_path):
                    meta = {"source": "Pollinations.ai (Retry)", "id": f"poll_retry_{idx}", "creator": "AI Line Art", "url": retry_url}
                    logger.info(f"Scene #{idx} Whiteboard Visual MATCH (Retry): visual_query='{core_2word_noun}', source='Pollinations.ai', url='{retry_url}'")
                    download_ok = True
        except Exception as e_ret:
            logger.debug(f"Pollinations retry error: {e_ret}")

        if not download_ok:
            pb_retry = _fetch_pixabay_illustration(core_2word_noun, pixabay_key)
            if pb_retry and pb_retry.get("download_url"):
                try:
                    r_pb2 = requests.get(pb_retry["download_url"], timeout=10)
                    if r_pb2.status_code == 200 and len(r_pb2.content) > 1024:
                        with open(raw_download_path, "wb") as f:
                            f.write(r_pb2.content)
                        if _is_valid_image(raw_download_path):
                            meta = pb_retry
                            logger.info(f"Scene #{idx} Whiteboard Visual MATCH (Retry): visual_query='{core_2word_noun}', source='Pixabay Illustration', url='{meta['url']}'")
                            download_ok = True
                except Exception as e_pb2:
                    logger.debug(f"Pixabay retry error: {e_pb2}")

    # Guaranteed Procedural Vector Line Art Fallback (never a broken X placeholder)
    if not download_ok:
        core_noun = _extract_core_noun(subject_query)
        logger.info(f"Scene #{idx} Engaging clean procedural vector illustration for '{core_noun}' ({niche}).")
        _draw_procedural_whiteboard_icon(niche, core_noun, raw_download_path)
        meta = {"source": "AutoGram Vector Icon", "id": f"icon_{idx}", "creator": "AutoGram Engine", "url": "local"}
        logger.info(f"Scene #{idx} Whiteboard Visual MATCH: visual_query='{core_noun}', source='AutoGram Vector Icon', url='local'")

    _convert_to_pencil_sketch(raw_download_path, out_path)
    if os.path.exists(raw_download_path):
        os.remove(raw_download_path)

    return meta


def _extract_stroke_reveal_map(
    sketch_path: str,
    target_size: int = 800
) -> Tuple[np.ndarray, np.ndarray, List[Tuple[int, int]]]:
    """
    Extracts ordered contour drawing stroke coordinates from pencil sketch using cv2 or PIL fallback.
    Returns:
    - sketch_roi: float32 normalized sketch array (target_size x target_size)
    - reveal_map: float32 map where each pixel has a reveal time threshold in [0.0, 1.0]
    - stroke_path: ordered list of (x, y) coordinates for pen tip tracking
    """
    sketch_img = Image.open(sketch_path).convert("L")
    sketch_img = sketch_img.resize((target_size, target_size), Image.Resampling.LANCZOS)
    sketch_roi = np.array(sketch_img, dtype=np.float32) / 255.0

    dark_mask = sketch_roi < 0.85
    stroke_path = []

    # 1. Try OpenCV contour extraction
    try:
        import cv2
        binary = ((1.0 - sketch_roi) * 255).astype(np.uint8)
        edges = cv2.Canny(binary, 50, 150)
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        # Sort contours top-to-bottom, slight left-to-right slant
        sorted_contours = sorted(
            contours,
            key=lambda c: (cv2.boundingRect(c)[1] + 0.35 * cv2.boundingRect(c)[0])
        )
        for c in sorted_contours:
            pts = c.reshape(-1, 2)
            for pt in pts[::2]:
                stroke_path.append((int(pt[0]), int(pt[1])))
    except Exception as cv_err:
        logger.debug(f"OpenCV contour extraction note: {cv_err}")

    # 2. PIL/NumPy sorted dark-pixel fallback
    if len(stroke_path) < 30:
        dark_y, dark_x = np.where(dark_mask)
        if len(dark_x) > 0:
            sort_keys = dark_y.astype(np.float32) + 0.35 * dark_x.astype(np.float32)
            order = np.argsort(sort_keys)
            sorted_x = dark_x[order]
            sorted_y = dark_y[order]
            step = max(1, len(sorted_x) // 1500)
            for i in range(0, len(sorted_x), step):
                stroke_path.append((int(sorted_x[i]), int(sorted_y[i])))

    # 3. Default smooth path if line count is very low
    if len(stroke_path) < 10:
        for theta in np.linspace(0, 2 * np.pi, 120):
            stroke_path.append((
                int(target_size / 2 + 180 * math.cos(theta)),
                int(target_size / 2 + 180 * math.sin(theta))
            ))

    # 4. Construct progressive reveal map
    yy, xx = np.mgrid[0:target_size, 0:target_size]
    reveal_map = (0.25 * (xx / float(target_size)) + 0.75 * (yy / float(target_size))).astype(np.float32)

    total_pts = len(stroke_path)
    for i in range(0, total_pts, 3):
        prog = i / float(total_pts)
        px, py = stroke_path[i]
        x1, x2 = max(0, px - 5), min(target_size, px + 6)
        y1, y2 = max(0, py - 5), min(target_size, py + 6)
        reveal_map[y1:y2, x1:x2] = np.minimum(reveal_map[y1:y2, x1:x2], prog)

    return sketch_roi, reveal_map, stroke_path


def _generate_whiteboard_scene_clip(
    query: str,
    output_clip_path: str,
    duration_sec: float,
    scene_num: int,
    category_pill: Optional[str] = None,
    section_label: Optional[str] = None,
    callout_text: Optional[str] = None,
    niche: str = "",
    pixabay_key: str = ""
) -> Dict[str, str]:
    """
    Renders vertical 1080x1920 whiteboard explainer scene:
    - Off-white paper canvas (#FAF9F6)
    - Clean viewer-facing section label (e.g. MYTH #1, GROUND TRUTH #1) and concise Title Case header
    - Progressive contour stroke drawing with pen sprite (assets/pen_hand.png) tracking the active point
    - Concise 2-3 word handwritten key-point callout banner beside the sketch
    - Pen retracts after ~60% of duration, holding the complete visual cleanly.
    """
    out_dir = os.path.dirname(output_clip_path)
    sketch_path = os.path.join(out_dir, f"sketch_{scene_num}.png")
    meta = _fetch_whiteboard_visual(query, sketch_path, scene_num, niche=niche, pixabay_key=pixabay_key)

    # 1. Base Paper Canvas (#FAF9F6)
    width, height = 1080, 1920
    canvas = Image.new("RGB", (width, height), (250, 249, 246))
    draw = ImageDraw.Draw(canvas)

    font_title = _get_whiteboard_font(52)
    font_badge = _get_whiteboard_font(38)
    font_callout = _get_whiteboard_font(42)

    # Top Header: Category Pill & Section Callout (e.g. MYTH #1, GROUND TRUTH #1)
    callout_str = section_label if section_label else (f"#{scene_num}" if scene_num > 0 else "KEY CONCEPT")
    badge_text = f"{callout_str} • {category_pill or 'EXPLAINER'}".upper()

    pill_w = min(len(badge_text) * 22 + 50, 980)
    pill_x1 = (width - pill_w) // 2
    pill_y1 = 170
    pill_x2 = pill_x1 + pill_w
    pill_y2 = pill_y1 + 65
    draw.rounded_rectangle([pill_x1, pill_y1, pill_x2, pill_y2], radius=16, fill=(240, 238, 233), outline=(60, 64, 72), width=3)
    draw.text((width // 2, pill_y1 + 32), badge_text, font=font_badge, fill=(45, 55, 72), anchor="mm")

    # Clean display title derived from simplified keywords (NOT raw prompt)
    clean_kw = _simplify_query_for_search(query)
    display_title = clean_kw.title()
    if len(display_title) > 34:
        display_title = display_title[:32] + "..."
    draw.text((width // 2, 280), display_title, font=font_title, fill=(26, 32, 44), anchor="mm")
    draw.line([(width // 2) - 160, 320, (width // 2) + 160, 320], fill=(80, 85, 95), width=3)

    # Handwritten Key-Point Callout Banner below sketch
    if callout_text:
        callout_clean = callout_text.upper().strip()
        banner_w = min(len(callout_clean) * 24 + 60, 880)
        bx1 = (width - banner_w) // 2
        bx2 = bx1 + banner_w
        by1, by2 = 1330, 1420
        draw.rounded_rectangle([bx1, by1, bx2, by2], radius=14, fill=(255, 252, 230), outline=(190, 175, 110), width=2)
        draw.text((width // 2, (by1 + by2) // 2), callout_clean, font=font_callout, fill=(40, 45, 55), anchor="mm")

    canvas_np = np.array(canvas, dtype=np.uint8)

    # 2. Extract Sketch Stroke Reveal Map & Pen Tip Path
    target_sketch_size = 820
    sketch_roi, reveal_map, stroke_path = _extract_stroke_reveal_map(sketch_path, target_size=target_sketch_size)

    # Position sketch in upper-center region
    sy1, sy2 = 420, 420 + target_sketch_size
    sx1, sx2 = (width - target_sketch_size) // 2, (width - target_sketch_size) // 2 + target_sketch_size

    # Complete finished sketch scene
    sketch_scene = canvas_np.copy()
    roi = sketch_scene[sy1:sy2, sx1:sx2].astype(np.float32)
    blended_roi = roi * sketch_roi[:, :, None]
    sketch_scene[sy1:sy2, sx1:sx2] = np.clip(blended_roi, 0, 255).astype(np.uint8)

    # 3. Ensure Pen Sprite
    pen_sprite_path = _ensure_pen_sprite()
    pen_img = Image.open(pen_sprite_path).convert("RGBA")
    pen_np = np.array(pen_img, dtype=np.uint8)
    pen_w, pen_h = pen_img.size
    pen_tip_x, pen_tip_y = 20, 140

    # 4. Stream progressive frames to FFmpeg
    fps = 30
    total_frames = max(int(duration_sec * fps), 90)
    # Strokes drawn over first 60% of scene duration, holding finished visual for remaining 40%
    reveal_frames = min(int(0.60 * total_frames), total_frames - 25)

    ffmpeg_proc = subprocess.Popen([
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-s", f"{width}x{height}",
        "-pix_fmt", "rgb24",
        "-r", str(fps),
        "-i", "-",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "veryfast",
        "-crf", "22",
        output_clip_path
    ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    raw_canvas_roi = canvas_np[sy1:sy2, sx1:sx2]
    full_sketch_roi = sketch_scene[sy1:sy2, sx1:sx2]
    total_strokes = len(stroke_path)

    for frame_idx in range(total_frames):
        if frame_idx < reveal_frames:
            progress = (frame_idx + 1) / float(reveal_frames)
            mask = (reveal_map <= progress)[:, :, None]
            revealed_roi = np.where(mask, full_sketch_roi, raw_canvas_roi)

            current_frame = canvas_np.copy()
            current_frame[sy1:sy2, sx1:sx2] = revealed_roi

            # Overlay Pen Sprite tracking the active drawing point
            active_idx = min(int(progress * (total_strokes - 1)), total_strokes - 1)
            tx, ty = stroke_path[active_idx]
            tip_world_x = sx1 + tx
            tip_world_y = sy1 + ty

            bx = tip_world_x - pen_tip_x
            by = tip_world_y - pen_tip_y

            cx1 = max(0, bx)
            cy1 = max(0, by)
            cx2 = min(width, bx + pen_w)
            cy2 = min(height, by + pen_h)

            px1 = cx1 - bx
            py1 = cy1 - by
            px2 = px1 + (cx2 - cx1)
            py2 = py1 + (cy2 - cy1)

            if cx2 > cx1 and cy2 > cy1:
                sprite_crop = pen_np[py1:py2, px1:px2]
                alpha = sprite_crop[:, :, 3:4].astype(np.float32) / 255.0
                rgb = sprite_crop[:, :, :3].astype(np.float32)
                bg = current_frame[cy1:cy2, cx1:cx2].astype(np.float32)
                current_frame[cy1:cy2, cx1:cx2] = (rgb * alpha + bg * (1.0 - alpha)).astype(np.uint8)

            ffmpeg_proc.stdin.write(current_frame.tobytes())
        else:
            # Hold finished sketch cleanly without pen sprite
            ffmpeg_proc.stdin.write(sketch_scene.tobytes())

    ffmpeg_proc.stdin.close()
    ffmpeg_proc.wait()

    if os.path.exists(sketch_path):
        os.remove(sketch_path)

    return meta


def render_video(
    job_id: str,
    niche: str,
    topic_title: str,
    full_script: str,
    broll_queries: List[str],
    visual_cards: Optional[List[Dict[str, str]]] = None,
    voice: Optional[str] = None,
    output_dir: Optional[str] = None,
    pixabay_key: Optional[str] = None,
    category_pill: Optional[str] = None,
    key_callout: Optional[str] = None,
    style: str = "stock"
) -> Dict[str, Any]:
    """
    Main entry point to render an original, 100% copyright-compliant 9:16 vertical video:
    - style="stock": B-roll clips normalized without macro-cropping (with blurred background fit)
    - style="whiteboard": Off-white paper canvas with OpenCV pencil sketches and 2.2s hand-drawing reveal
    - Strict duration matching: video track covers audio_duration + 0.5s to completely eliminate end-frame freeze
    - Burned-in word-by-word kinetic subtitles in safe zone (y=1500)
    - Crisp 1080x1920 custom cover thumbnail
    """
    pixabay_key = pixabay_key or os.getenv("PIXABAY_API_KEY", "")
    selected_voice = voice or VOICE_MAP.get(niche, "en-US-AndrewNeural")

    out_dir = output_dir or os.path.join(tempfile.gettempdir(), f"render_{job_id}")
    os.makedirs(out_dir, exist_ok=True)

    voice_audio_path = os.path.join(out_dir, "voiceover.mp3")
    ass_sub_path = os.path.join(out_dir, "captions.ass")
    ambient_audio_path = os.path.join(out_dir, "ambient_pad.wav")
    banner_overlay_path = os.path.join(out_dir, "banner_overlay.png")

    # Generate transparent banner overlay for non-vertical stock clips
    generate_non_vertical_banner(
        title=topic_title,
        niche=niche,
        category_pill=category_pill,
        key_callout=key_callout,
        output_png_path=banner_overlay_path
    )

    # 1. Voiceover synthesis via edge-tts & Word-by-Word Kinetic Subtitle generation
    asyncio.run(_generate_edge_tts_audio(full_script, selected_voice, voice_audio_path, ass_sub_path))
    audio_duration = get_media_duration(voice_audio_path)
    target_video_duration = audio_duration + 0.5
    logger.info(f"Audio Duration: {audio_duration:.2f}s | Target Video Duration: {target_video_duration:.2f}s | Style: {style}")

    # Narrative beat grouping: 6.8s for whiteboard sketch reveals, 3.8s for stock cuts
    clip_slice_duration = 6.8 if style == "whiteboard" else 3.8

    # 2. Niche-matched copyright-free rhythmic BGM + transition SFX synthesis
    synthesize_copyright_free_ambient(
        target_video_duration + 1.0,
        ambient_audio_path,
        niche=niche,
        scene_interval_sec=clip_slice_duration
    )

    # 3. Assemble Scenes (Stock B-roll or Whiteboard Pencil Sketch)
    license_records = []
    processed_clips = []

    # Calculate exact number of scenes required so video track strictly covers audio_duration + 0.5s
    needed_clips_count = max(math.ceil(target_video_duration / clip_slice_duration), 6)
    queries_to_use = list(broll_queries)
    if len(queries_to_use) < needed_clips_count:
        default_niche_queries = {
            "indian_finance": ["indian stock market chart", "rupee money counting", "calculator calculation office", "mumbai financial district", "indian business professional laptop", "smartphone investing app", "tax document savings", "wealth compound interest", "mutual fund portfolio", "gold bullion investment"],
            "ai_workflows": ["coding on computer screen", "artificial intelligence technology", "automation robot arm", "software engineer typing", "digital cloud server", "cyber tech abstract", "workflow pipeline diagram", "data science charts", "robotic process automation", "deep learning neural net"],
            "desi_fitness": ["indian gym workout dumbbell", "paneer high protein food", "running fitness outdoor", "measuring weight scale", "healthy kitchen meal prep", "athletic training sprint", "yoga posture stretch", "protein shake shaker", "clean nutrition bowl", "dumbbells lifting repetition"]
        }
        for q in default_niche_queries.get(niche, []):
            if q not in queries_to_use:
                queries_to_use.append(q)
            if len(queries_to_use) >= needed_clips_count:
                break

    while len(queries_to_use) < needed_clips_count:
        queries_to_use.append(queries_to_use[len(queries_to_use) % max(len(broll_queries), 1)])

    for idx in range(needed_clips_count):
        query = queries_to_use[idx]
        clip_path = os.path.join(out_dir, f"scene_{idx}.mp4")
        if style == "whiteboard":
            raw_card = visual_cards[idx % len(visual_cards)] if visual_cards else {}
            card = raw_card if isinstance(raw_card, dict) else {}
            sec_label = card.get("title")
            call_text = card.get("body")
            if not sec_label:
                sec_label, call_text = _derive_section_label(idx, needed_clips_count, niche)
            meta = _generate_whiteboard_scene_clip(
                query=query,
                output_clip_path=clip_path,
                duration_sec=clip_slice_duration,
                scene_num=idx + 1,
                category_pill=category_pill,
                section_label=sec_label,
                callout_text=call_text,
                niche=niche,
                pixabay_key=pixabay_key
            )
        else:
            meta = download_broll_clip(
                query=query,
                output_clip_path=clip_path,
                pixabay_key=pixabay_key,
                duration_sec=clip_slice_duration,
                banner_overlay_path=banner_overlay_path
            )
        license_records.append(
            f"[{meta.get('source', 'Stock')} ID: {meta.get('id', idx)} | Creator: {meta.get('creator', 'Unknown')} | URL: {meta.get('url', 'N/A')}]"
        )
        processed_clips.append(clip_path)

    media_license_log = " ; ".join(license_records)

    # 4. Assemble Concat Demuxer (Strictly loops clips until cumulative duration covers audio_duration + 0.5s)
    concat_list_path = os.path.join(out_dir, "concat_list.txt")
    total_coverage = 0.0
    clips_to_write = []
    clip_idx = 0
    while total_coverage < target_video_duration and processed_clips:
        c = processed_clips[clip_idx % len(processed_clips)]
        clips_to_write.append(c)
        total_coverage += clip_slice_duration
        clip_idx += 1

    with open(concat_list_path, "w", encoding="utf-8") as f:
        for clip in clips_to_write:
            f.write(f"file '{os.path.abspath(clip)}'\n")
            f.write(f"duration {clip_slice_duration:.2f}\n")

    # 5. Final FFmpeg Composition (Zero End-Frame Freeze)
    output_video_path = os.path.join(out_dir, f"{job_id}.mp4")
    output_cover_path = os.path.join(out_dir, f"{job_id}_cover.jpg")

    inputs = [
        "-f", "concat", "-safe", "0", "-i", concat_list_path,
        "-i", voice_audio_path,
        "-i", ambient_audio_path
    ]

    escaped_ass = ass_sub_path.replace("\\", "/").replace(":", "\\:")
    vf_chain = f"[0:v]ass='{escaped_ass}'[v_out]"
    af_chain = "[1:a]volume=1.0[a_voice];[2:a]volume=0.14[a_amb];[a_voice][a_amb]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a_out]"

    ffmpeg_cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", f"{vf_chain};{af_chain}",
        "-map", "[v_out]",
        "-map", "[a_out]",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "veryfast",
        "-crf", "24",
        "-threads", "2",
        "-c:a", "aac",
        "-b:a", "192k",
        "-t", f"{audio_duration:.2f}",
        "-movflags", "+faststart",
        output_video_path
    ]

    res = subprocess.run(ffmpeg_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg encoding failed: {res.stderr[-400:]}")

    # 6. Generate Custom High-Contrast Reel Cover Thumbnail
    try:
        generate_cover_thumbnail(
            video_path=output_video_path,
            topic_title=topic_title,
            niche=niche,
            category_pill=category_pill,
            output_cover_path=output_cover_path
        )
    except Exception as e:
        logger.warning(f"Custom cover generation fallback: {e}")
        cover_cmd = [
            "ffmpeg", "-y",
            "-ss", "00:00:02.500",
            "-i", output_video_path,
            "-vframes", "1",
            "-q:v", "2",
            output_cover_path
        ]
        subprocess.run(cover_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return {
        "job_id": job_id,
        "video_path": output_video_path,
        "cover_path": output_cover_path,
        "duration": round(audio_duration, 2),
        "media_license_log": media_license_log
    }


def main():
    parser = argparse.ArgumentParser(description="AutoGram Standalone Video Renderer")
    parser.add_argument("--job_id", default=f"test_{int(uuid.uuid4().hex[:6], 16)}")
    parser.add_argument("--niche", choices=["indian_finance", "ai_workflows", "desi_fitness"], default="indian_finance")
    parser.add_argument("--title", default="Smart Guide 2026")
    parser.add_argument("--script", default="Here is the exact step-by-step breakdown. Stop losing money and start optimizing today.")
    parser.add_argument("--style", choices=["stock", "whiteboard"], default="stock")
    args = parser.parse_args()

    res = render_video(
        job_id=args.job_id,
        niche=args.niche,
        topic_title=args.title,
        full_script=args.script,
        broll_queries=["stock market growth", "calculator money", "smart banking app"],
        style=args.style
    )
    print(f"Rendered video: {res['video_path']} (duration: {res['duration']}s)")


if __name__ == "__main__":
    main()
