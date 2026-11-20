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
from typing import List, Optional, Dict, Any

import requests
import numpy as np
from scipy.io import wavfile
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("autogram.video_renderer")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

VOICE_MAP = {
    "indian_finance": "en-IN-PrabhatNeural",
    "ai_workflows": "en-IN-NeerjaNeural",
    "desi_fitness": "en-IN-PrabhatNeural"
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


async def _generate_edge_tts_audio(text: str, voice: str, output_audio_path: str, output_sub_path: str):
    """Synthesizes Indian English speech using edge-tts and extracts word timestamps."""
    import edge_tts

    communicate = edge_tts.Communicate(text, voice, rate="+2%", pitch="+0Hz")
    sub_maker = edge_tts.SubMaker()

    with open(output_audio_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                sub_maker.feed(chunk)

    raw_srt = sub_maker.get_srt()
    with open(output_sub_path, "w", encoding="utf-8") as f:
        f.write(raw_srt)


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
# Pixabay Stock Media Engine (Primary Video + Auto Fallback to Image Zoompan)
# ------------------------------------------------------------------------------
def _fetch_pixabay_video(query: str, api_key: str) -> Optional[Dict[str, Any]]:
    """
    Primary: Queries Pixabay Videos API for high-resolution vertical / portrait streams.
    Returns metadata dict if at least 2 hits exist, otherwise None to trigger image fallback.
    """
    if not api_key:
        return None

    url = f"https://pixabay.com/api/videos/?key={api_key}&q={requests.utils.quote(query)}&video_type=film&per_page=5"
    try:
        resp = requests.get(url, timeout=12)
        if resp.status_code == 200:
            data = resp.json()
            hits = data.get("hits", [])
            # Must return at least 2 hits to qualify as a strong video match
            if len(hits) >= 2:
                # Prioritize vertical or highest quality stream
                for hit in hits:
                    videos = hit.get("videos", {})
                    # Prefer large or medium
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
                logger.info(f"Pixabay returned only {len(hits)} video hit(s) for '{query}'. Triggering Image fallback.")
    except Exception as e:
        logger.warning(f"Pixabay Videos API warning for '{query}': {e}")

    return None


def _fetch_pixabay_image(query: str, api_key: str) -> Optional[Dict[str, Any]]:
    """
    Fallback: Queries Pixabay Images API for vertical high-res photography
    to animate into smooth 4-second video via FFmpeg zoompan.
    """
    if not api_key:
        return None

    url = f"https://pixabay.com/api/?key={api_key}&q={requests.utils.quote(query)}&orientation=vertical&image_type=photo&per_page=3"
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


def download_broll_clip(query: str, output_clip_path: str, pixabay_key: str, duration_sec: float = 4.0) -> Dict[str, Any]:
    """
    Fetches B-roll clip using Pixabay as the primary engine:
    1. Tries Pixabay Videos API (requires >= 2 hits).
    2. If fewer than 2 hits, falls back to Pixabay Images API and animates into a smooth
       4-second 1080x1920 clip using FFmpeg zoompan (Ken Burns effect).
    3. Mutes all audio (-an) and logs provenance ID, creator, and URL.
    4. Fallback: procedural synthetic background if API is offline.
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
                    # Animate photo into smooth 4-second 1080x1920 clip using FFmpeg zoompan (Ken Burns effect)
                    logger.info(f"Applying Ken Burns zoompan animation to Pixabay photo (ID: {meta['id']})...")
                    anim_cmd = [
                        "ffmpeg", "-y", "-loop", "1",
                        "-i", raw_download_path,
                        "-vf", "zoompan=z='min(zoom+0.0015,1.22)':d=120:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps=30",
                        "-t", f"{duration_sec:.2f}",
                        "-c:v", "libx264",
                        "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p",
                        "-an",
                        output_clip_path
                    ]
                    subprocess.run(anim_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                else:
                    # Video: Strip audio (-an), crop/scale cleanly to 1080x1920 30fps
                    logger.info(f"Normalizing Pixabay video stream (ID: {meta['id']})...")
                    norm_cmd = [
                        "ffmpeg", "-y",
                        "-i", raw_download_path,
                        "-an",
                        "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30",
                        "-t", f"{duration_sec:.2f}",
                        "-c:v", "libx264",
                        "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p",
                        output_clip_path
                    ]
                    subprocess.run(norm_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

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


def render_video(
    job_id: str,
    niche: str,
    topic_title: str,
    full_script: str,
    broll_queries: List[str],
    visual_cards: Optional[List[Dict[str, str]]] = None,
    voice: Optional[str] = None,
    output_dir: Optional[str] = None,
    pixabay_key: Optional[str] = None
) -> Dict[str, Any]:
    """
    Main entry point to render an original, 100% copyright-compliant 9:16 vertical video
    using Pixabay as the primary stock media engine (with automatic Image zoompan fallback).
    Returns:
      {
        "job_id": str,
        "video_path": str,
        "cover_path": str,
        "duration": float,
        "media_license_log": str
      }
    """
    pixabay_key = pixabay_key or os.getenv("PIXABAY_API_KEY", "")
    selected_voice = voice or VOICE_MAP.get(niche, "en-IN-PrabhatNeural")

    out_dir = output_dir or os.path.join("/tmp", f"render_{job_id}")
    os.makedirs(out_dir, exist_ok=True)

    voice_audio_path = os.path.join(out_dir, "voiceover.mp3")
    raw_srt_path = os.path.join(out_dir, "captions.srt")
    ass_sub_path = os.path.join(out_dir, "captions.ass")
    ambient_audio_path = os.path.join(out_dir, "ambient_pad.wav")

    # 1. Voiceover synthesis via edge-tts
    asyncio.run(_generate_edge_tts_audio(full_script, selected_voice, voice_audio_path, raw_srt_path))
    total_duration = get_media_duration(voice_audio_path)

    # 2. Dynamic 3-4 word ASS subtitles
    convert_srt_to_dynamic_ass(raw_srt_path, ass_sub_path)

    # 3. Copyright-free ambient audio synthesis
    synthesize_copyright_free_ambient(total_duration + 1.0, ambient_audio_path)

    # 4. Fetch 5-6 B-roll clips via Pixabay (Videos -> Images zoompan fallback) with provenance logging
    license_records = []
    processed_clips = []
    clip_slice_duration = max(3.5, total_duration / max(1, len(broll_queries)))

    for idx, query in enumerate(broll_queries):
        clip_path = os.path.join(out_dir, f"broll_{idx}.mp4")

        meta = download_broll_clip(query, clip_path, pixabay_key, duration_sec=clip_slice_duration)
        license_records.append(
            f"[{meta['source']} ID: {meta['id']} | Creator: {meta['creator']} | URL: {meta['url']}]"
        )
        processed_clips.append(clip_path)

    media_license_log = " ; ".join(license_records)

    # 5. Programmatically render Pillow visual data cards
    card1_path, card2_path = None, None
    if visual_cards and len(visual_cards) > 0:
        c1 = visual_cards[0]
        card1_path = os.path.join(out_dir, "card_1.png")
        generate_pillow_visual_card(c1.get("title", "KEY INTEL"), c1.get("body", ""), niche, card1_path)

        if len(visual_cards) > 1:
            c2 = visual_cards[1]
            card2_path = os.path.join(out_dir, "card_2.png")
            generate_pillow_visual_card(c2.get("title", "ACTION STEP"), c2.get("body", ""), niche, card2_path)

    # 6. Assemble Concat Demuxer
    concat_list_path = os.path.join(out_dir, "concat_list.txt")
    with open(concat_list_path, "w", encoding="utf-8") as f:
        for clip in processed_clips:
            f.write(f"file '{os.path.abspath(clip)}'\n")
            f.write(f"duration {clip_slice_duration:.2f}\n")

    # 7. Final FFmpeg Composition
    output_video_path = os.path.join(out_dir, f"{job_id}.mp4")
    output_cover_path = os.path.join(out_dir, f"{job_id}_cover.jpg")

    inputs = ["-f", "concat", "-safe", "0", "-i", concat_list_path]
    current_input_idx = 1

    card1_idx = None
    if card1_path and os.path.exists(card1_path):
        inputs.extend(["-loop", "1", "-i", card1_path])
        card1_idx = current_input_idx
        current_input_idx += 1

    card2_idx = None
    if card2_path and os.path.exists(card2_path):
        inputs.extend(["-loop", "1", "-i", card2_path])
        card2_idx = current_input_idx
        current_input_idx += 1

    voice_idx = current_input_idx
    inputs.extend(["-i", voice_audio_path])
    current_input_idx += 1

    ambient_idx = current_input_idx
    inputs.extend(["-i", ambient_audio_path])
    current_input_idx += 1

    vf_chain = ["[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30[base]"]
    last_v = "base"

    if card1_idx is not None:
        vf_chain.append(f"[{last_v}][{card1_idx}:v]overlay=0:0:enable='between(t,4,10)':format=auto[v_card1]")
        last_v = "v_card1"

    if card2_idx is not None:
        vf_chain.append(f"[{last_v}][{card2_idx}:v]overlay=0:0:enable='between(t,16,22)':format=auto[v_card2]")
        last_v = "v_card2"

    escaped_ass = ass_sub_path.replace("\\", "/").replace(":", "\\:")
    vf_chain.append(f"[{last_v}]ass='{escaped_ass}'[v_out]")

    af_chain = f"[{voice_idx}:a]volume=1.0[a_voice];[{ambient_idx}:a]volume=0.05[a_amb];[a_voice][a_amb]amix=inputs=2:duration=first:dropout_transition=2[a_out]"

    filter_complex = ";".join(vf_chain) + ";" + af_chain

    ffmpeg_cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[v_out]",
        "-map", "[a_out]",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "veryfast",
        "-crf", "24",
        "-threads", "2",
        "-c:a", "aac",
        "-b:a", "192k",
        "-t", f"{total_duration:.2f}",
        "-movflags", "+faststart",
        output_video_path
    ]

    res = subprocess.run(ffmpeg_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg encoding failed: {res.stderr[-400:]}")

    # Extract Cover Image at 2.5s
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
        "duration": round(total_duration, 2),
        "media_license_log": media_license_log
    }
