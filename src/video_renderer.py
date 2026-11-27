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
                upper_w = w.upper()
                if _is_highlight_word(w):
                    formatted_words.append(f"{{\\c&H0000FFFF&}}{upper_w}{{\\c&H00FFFFFF&}}")
                else:
                    formatted_words.append(upper_w)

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
                    if _is_highlight_word(w):
                        formatted.append(f"{{\\c&H0000FFFF&}}{w.upper()}{{\\c&H00FFFFFF&}}")
                    else:
                        formatted.append(w.upper())

                line_text = " ".join(formatted)
                start_str = format_ass_time(start_t)
                end_str = format_ass_time(end_t)
                events.append(f"Dialogue: 0,{start_str},{end_str},AutoGramCaptions,,0,0,0,,{{\\an5\\pos(540,1500)}}{line_text}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(events) + "\n")


async def _generate_edge_tts_audio(text: str, voice: str, output_audio_path: str, output_ass_path: str):
    """
    Synthesizes speech using edge-tts with rate="+8%", multi-attempt retry,
    en-US crisp neural voice rotation, and guaranteed gTTS fallback.
    Extracts exact word boundary timings to build kinetic 2-3 word uppercase ASS captions.
    """
    import edge_tts

    clean_text = _sanitize_script_for_tts(text)
    if not clean_text:
        logger.warning("Sanitized script text is empty; reverting to stripped raw text.")
        clean_text = text.strip()
    if not clean_text:
        raise ValueError("Cannot synthesize audio: script text is completely empty.")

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
            logger.info(f"Synthesizing voiceover via edge-tts (attempt {attempt + 1}/4) with voice '{current_voice}' at rate +8%...")
            communicate = edge_tts.Communicate(clean_text, current_voice, rate="+8%", pitch="+0Hz")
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
                tts = gTTS(text=clean_text, lang="en", tld="co.in")
                tts.save(output_audio_path)
            except Exception as e_coin:
                logger.warning(f"gTTS with tld='co.in' failed ({e_coin}); falling back to standard tld='com'...")
                tts = gTTS(text=clean_text, lang="en")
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


def synthesize_copyright_free_ambient(duration_sec: float, output_wav_path: str):
    """
    Synthesizes a smooth, warm harmonic pad using NumPy/SciPy.
    Pure mathematical sine waves (432Hz harmonic tuning) guarantee 0% Content ID or Copyright risk.
    """
    sample_rate = 44100
    t = np.linspace(0, duration_sec, int(sample_rate * duration_sec), endpoint=False)

    f0, f1, f2, f3 = 108.0, 216.0, 324.0, 432.0

    lfo1 = 0.5 + 0.5 * np.sin(2 * np.pi * 0.1 * t)
    lfo2 = 0.5 + 0.5 * np.cos(2 * np.pi * 0.05 * t)

    wave_left = (
        0.35 * np.sin(2 * np.pi * f0 * t) +
        0.25 * np.sin(2 * np.pi * f1 * t + 0.2) * lfo1 +
        0.20 * np.sin(2 * np.pi * f2 * t + 0.5) * lfo2 +
        0.15 * np.sin(2 * np.pi * f3 * t)
    )

    wave_right = (
        0.35 * np.sin(2 * np.pi * f0 * t) +
        0.25 * np.sin(2 * np.pi * f1 * t - 0.2) * lfo2 +
        0.20 * np.sin(2 * np.pi * f2 * t - 0.5) * lfo1 +
        0.15 * np.sin(2 * np.pi * f3 * t)
    )

    fade_in_len = int(sample_rate * 2.0)
    fade_out_len = int(sample_rate * 3.0)
    fade_in = np.linspace(0, 1, fade_in_len)
    fade_out = np.linspace(1, 0, fade_out_len)

    envelope = np.ones(len(t))
    envelope[:fade_in_len] = fade_in
    envelope[-fade_out_len:] = fade_out

    wave_left = wave_left * envelope
    wave_right = wave_right * envelope

    # Scaled to subtle background volume (-26dB approx 0.05 max amplitude)
    max_amp = 0.05
    stereo = np.column_stack((wave_left * max_amp, wave_right * max_amp))
    audio_int16 = (stereo * 32767).astype(np.int16)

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
    Converts visual to a crisp black-and-white pencil sketch via OpenCV dodge-blend filter:
    cv2.cvtColor -> cv2.GaussianBlur -> cv2.divide + contrast boost.
    Includes robust PIL fallback if opencv is not yet loaded in local environment.
    """
    try:
        import cv2
        img = cv2.imread(image_path)
        if img is not None:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            inv = cv2.bitwise_not(gray)
            blur = cv2.GaussianBlur(inv, (21, 21), 0)
            sketch = cv2.divide(gray, 255 - blur, scale=256)
            sketch = cv2.normalize(sketch, None, alpha=0, beta=255, norm_type=cv2.NORM_MINMAX)
            sketch = np.clip(sketch.astype(np.float32) * 0.92, 0, 255).astype(np.uint8)
            cv2.imwrite(output_path, sketch)
            return output_path
    except Exception as e:
        logger.warning(f"OpenCV pencil sketch filter note: {e}. Using PIL fallback.")

    # High quality PIL/Scipy fallback
    from PIL import ImageFilter, ImageOps
    pil_img = Image.open(image_path).convert("L")
    inv = ImageOps.invert(pil_img)
    blur = inv.filter(ImageFilter.GaussianBlur(radius=10))
    g = np.array(pil_img, dtype=np.float32)
    b = np.array(blur, dtype=np.float32)
    sketch = np.clip((g * 256.0) / (255.0 - b + 1e-5), 0, 255).astype(np.uint8)
    sketch = np.clip(sketch.astype(np.float32) * 0.92, 0, 255).astype(np.uint8)
    Image.fromarray(sketch).save(output_path)
    return output_path


def _fetch_whiteboard_visual(query: str, out_path: str, idx: int, pixabay_key: str = "") -> Dict[str, str]:
    """
    Fetches visual from Pollinations.ai line-art endpoint with Pixabay image fallback,
    and converts it into a crisp pencil sketch.
    """
    clean_query = query.replace("#", "").strip()
    encoded_prompt = urllib.parse.quote(f"{clean_query} minimalist clean line art pencil sketch black and white pure white background no shading no text")
    pollinations_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true&seed={idx + 42}&model=flux"

    raw_download_path = out_path + ".raw.jpg"
    meta = {"source": "Pollinations.ai", "id": f"poll_{idx}", "creator": "AI Line Art", "url": pollinations_url}

    download_ok = False
    try:
        logger.info(f"Fetching whiteboard visual from Pollinations.ai: {clean_query}")
        resp = requests.get(pollinations_url, timeout=12)
        if resp.status_code == 200 and len(resp.content) > 2048:
            with open(raw_download_path, "wb") as f:
                f.write(resp.content)
            download_ok = True
    except Exception as e:
        logger.warning(f"Pollinations.ai visual fetch error ({e}); falling back to Pixabay image...")

    if not download_ok:
        pb_img = _fetch_pixabay_image(clean_query, pixabay_key)
        if pb_img and pb_img.get("url"):
            try:
                r_pb = requests.get(pb_img["url"], timeout=15)
                if r_pb.status_code == 200 and len(r_pb.content) > 1024:
                    with open(raw_download_path, "wb") as f:
                        f.write(r_pb.content)
                    meta = pb_img
                    download_ok = True
            except Exception as e_pb:
                logger.warning(f"Pixabay image download error: {e_pb}")

    if not download_ok:
        # Generate clean line art canvas if both APIs are unreachable
        blank = Image.new("RGB", (1024, 1024), (255, 255, 255))
        d = ImageDraw.Draw(blank)
        d.rectangle([160, 160, 864, 864], outline=(40, 40, 40), width=8)
        d.line([160, 160, 864, 864], fill=(40, 40, 40), width=6)
        d.line([160, 864, 864, 160], fill=(40, 40, 40), width=6)
        blank.save(raw_download_path)
        meta = {"source": "SyntheticFallback", "id": f"syn_{idx}", "creator": "AutoGram", "url": "local"}

    _convert_to_pencil_sketch(raw_download_path, out_path)
    if os.path.exists(raw_download_path):
        os.remove(raw_download_path)

    return meta


def _generate_whiteboard_scene_clip(
    query: str,
    output_clip_path: str,
    duration_sec: float,
    scene_num: int,
    category_pill: Optional[str] = None,
    pixabay_key: str = ""
) -> Dict[str, str]:
    """
    Renders vertical 1080x1920 whiteboard explainer scene:
    - Off-white paper canvas (#FAF9F6)
    - Scene header + numbered callout (#1, #2, etc.) in handwritten font
    - Center line-art pencil sketch
    - Progressive left-to-right / top-to-bottom 'hand-drawing' reveal over ~2.2s, holding for remaining time.
    """
    out_dir = os.path.dirname(output_clip_path)
    sketch_path = os.path.join(out_dir, f"sketch_{scene_num}.png")
    meta = _fetch_whiteboard_visual(query, sketch_path, scene_num, pixabay_key)

    # 1. Prepare Base Paper Canvas (#FAF9F6)
    width, height = 1080, 1920
    canvas = Image.new("RGB", (width, height), (250, 249, 246))
    draw = ImageDraw.Draw(canvas)

    font_title = _get_whiteboard_font(52)
    font_badge = _get_whiteboard_font(38)

    # Top Header: Category Pill & Numbered Callout (#1, #2, etc.)
    callout_str = f"#{scene_num}" if scene_num > 0 else "KEY CONCEPT"
    badge_text = f"{callout_str} • {category_pill or 'EXPLAINER'}".upper()

    pill_w = len(badge_text) * 22 + 50
    pill_x1 = (width - pill_w) // 2
    pill_y1 = 180
    pill_x2 = pill_x1 + pill_w
    pill_y2 = pill_y1 + 65
    draw.rounded_rectangle([pill_x1, pill_y1, pill_x2, pill_y2], radius=16, fill=(240, 238, 233), outline=(60, 64, 72), width=3)
    draw.text((width // 2, pill_y1 + 32), badge_text, font=font_badge, fill=(45, 55, 72), anchor="mm")

    display_title = query.replace("#", "").strip()
    if len(display_title) > 36:
        display_title = display_title[:34] + "..."
    draw.text((width // 2, 285), display_title.title(), font=font_title, fill=(26, 32, 44), anchor="mm")
    draw.line([(width // 2) - 160, 325, (width // 2) + 160, 325], fill=(80, 85, 95), width=3)

    canvas_np = np.array(canvas, dtype=np.uint8)

    # 2. Multiply-Blend Sketch into Center
    sketch_img = Image.open(sketch_path).convert("L")
    target_sketch_size = 920
    sketch_img = sketch_img.resize((target_sketch_size, target_sketch_size), Image.Resampling.LANCZOS)
    sketch_np = np.array(sketch_img, dtype=np.float32) / 255.0

    sketch_scene = canvas_np.copy()
    sy1, sy2 = 420, 420 + target_sketch_size
    sx1, sx2 = (width - target_sketch_size) // 2, (width - target_sketch_size) // 2 + target_sketch_size

    roi = sketch_scene[sy1:sy2, sx1:sx2].astype(np.float32)
    blended_roi = roi * sketch_np[:, :, None]
    sketch_scene[sy1:sy2, sx1:sx2] = np.clip(blended_roi, 0, 255).astype(np.uint8)

    # 3. Stream frames to FFmpeg with progressive ~2.2s hand-drawing reveal
    fps = 30
    total_frames = max(int(duration_sec * fps), 90)
    reveal_frames = min(int(2.2 * fps), total_frames - 15)

    yy, xx = np.mgrid[0:target_sketch_size, 0:target_sketch_size]
    reveal_ramp = (0.4 * (xx / float(target_sketch_size)) + 0.6 * (yy / float(target_sketch_size))).astype(np.float32)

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

    for frame_idx in range(total_frames):
        if frame_idx < reveal_frames:
            progress = (frame_idx + 1) / float(reveal_frames)
            mask = (reveal_ramp <= progress)[:, :, None]
            revealed_roi = np.where(mask, full_sketch_roi, raw_canvas_roi)
            current_frame = canvas_np.copy()
            current_frame[sy1:sy2, sx1:sx2] = revealed_roi
            ffmpeg_proc.stdin.write(current_frame.tobytes())
        else:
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

    # 2. Copyright-free ambient audio synthesis
    synthesize_copyright_free_ambient(target_video_duration + 1.0, ambient_audio_path)

    # 3. Assemble Scenes (Stock B-roll or Whiteboard Pencil Sketch)
    license_records = []
    processed_clips = []
    clip_slice_duration = 3.8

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
            meta = _generate_whiteboard_scene_clip(
                query=query,
                output_clip_path=clip_path,
                duration_sec=clip_slice_duration,
                scene_num=idx + 1,
                category_pill=category_pill,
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
    af_chain = "[1:a]volume=1.0[a_voice];[2:a]volume=0.05[a_amb];[a_voice][a_amb]amix=inputs=2:duration=first:dropout_transition=2[a_out]"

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
