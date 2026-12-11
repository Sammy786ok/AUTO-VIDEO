import asyncio
import json
import os
import random
import shutil
import subprocess
from pathlib import Path

import edge_tts
import google.generativeai as genai
import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from PIL import Image, ImageDraw

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
TOKEN_PATH = BASE_DIR / "token.json"
WORK_DIR = BASE_DIR / "build_temp"

YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def load_config() -> dict:
    cfg = {}
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)

    cfg["gemini_key"] = (cfg.get("gemini_key") or os.getenv("GEMINI_KEY", "")).strip()
    cfg["pixabay_key"] = (cfg.get("pixabay_key") or os.getenv("PIXABAY_KEY", "")).strip()
    cfg["unsplash_key"] = (cfg.get("unsplash_key") or os.getenv("UNSPLASH_KEY", "")).strip()
    cfg["coverr_key"] = (cfg.get("coverr_key") or os.getenv("COVERR_KEY", "")).strip()
    cfg["niche"] = cfg.get("niche", "Mystery and Hidden Things")
    cfg["channel_handle"] = cfg.get("channel_handle", "@IslamicHikmat")
    cfg["privacy_status"] = "private"
    cfg["language"] = cfg.get("language", "en")
    cfg["min_duration_seconds"] = int(cfg.get("min_duration_seconds", 1220))

    clip_rng = cfg.get("clip_duration_range", [4, 5])
    cfg["clip_min"] = float(clip_rng[0]) if len(clip_rng) > 0 else 4.0
    cfg["clip_max"] = float(clip_rng[1]) if len(clip_rng) > 1 else 5.0
    if cfg["clip_max"] < cfg["clip_min"]:
        cfg["clip_max"] = cfg["clip_min"]

    cfg["photo_duration"] = float(cfg.get("photo_duration_seconds", 2))
    cfg["resolution"] = cfg.get("resolution", "1280x720")
    cfg["fps"] = int(cfg.get("fps", 24))
    return cfg


def parse_resolution(res_str: str) -> tuple[int, int]:
    try:
        w, h = res_str.lower().split("x")
        return int(w), int(h)
    except Exception:
        return 1280, 720


def build_fallback_segments(niche: str, target_words: int = 3300) -> list[dict]:
    base_topics = [
        ("Unexplained Phenomena Beneath the Surface", "deep ocean fog mystery"),
        ("Hidden Chambers and Forgotten Archives", "ancient ruins stone corridor"),
        ("Signals That Defy Conventional Explanations", "night sky stars observatory"),
        ("Vanished Places and Silent Footprints", "misty forest abandoned path"),
        ("The Psychology of Secrecy and Discovery", "candlelight library old books"),
        ("What Remains Unanswered Today", "horizon clouds twilight sky"),
    ]
    segments = []
    idx = 0
    word_count = 0

    while word_count < target_words:
        heading, query = base_topics[idx % len(base_topics)]
        part_num = (idx // len(base_topics)) + 1
        para = (
            f"Part {part_num}: {heading}. Within the world of {niche}, certain discoveries linger "
            f"just beyond clear view, inviting careful observation rather than hasty assumptions. "
            f"Researchers, historians, and curious minds have examined similar patterns across different "
            f"eras, noticing subtle clues that connect seemingly unrelated events. When we look closer "
            f"at unexplained anomalies, hidden structures, or overlooked records, every detail matters. "
            f"Some mysteries arise from natural forces we are still learning to measure accurately, while "
            f"others point to deliberate choices, lost archives, or shifting environments over time. "
            f"By separating verified evidence from speculation, we can appreciate both the limits of "
            f"current knowledge and the quiet wonder of what has not yet been fully explained."
        )
        segments.append({"heading": heading, "text": para, "query": query})
        word_count += len(para.split())
        idx += 1

    return segments


def generate_long_script_and_seo(cfg: dict) -> dict:
    niche = cfg["niche"]
    handle = cfg["channel_handle"]
    target_words = max(3200, int((cfg["min_duration_seconds"] / 60.0) * 145))
    gemini_key = cfg["gemini_key"]

    seo_meta = {
        "title": f"What They Never Explained About {niche} (Full Investigation)",
        "description": (
            f"A deep-dive documentary exploration into {niche}. Watch as we examine hidden clues, "
            f"unexplained details, and fascinating patterns.\n\nChannel: {handle}"
        ),
        "tags": [
            niche,
            "Mystery",
            "Hidden Things",
            "Unexplained",
            "Documentary",
            "Deep Dive",
            "Secrets",
        ],
        "segments": [],
    }

    if gemini_key:
        try:
            genai.configure(api_key=gemini_key)
            meta_prompt = (
                f"You are a YouTube growth strategist and documentary writer for the niche '{niche}'. "
                f"Write in clear, engaging English. Return ONLY valid JSON with keys: "
                f"'title' (high-CTR, intriguing, under 90 chars), "
                f"'description' (engaging summary with a short disclaimer that content is for educational/entertainment exploration), "
                f"'tags' (list of 10 relevant tags), "
                f"'opening_query' (3 English visual keywords for background footage)."
            )
            for model_name in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
                try:
                    model = genai.GenerativeModel(model_name)
                    r = model.generate_content(meta_prompt)
                    raw = (r.text or "").strip()
                    if raw.startswith("```"):
                        raw = raw.strip("`")
                        if raw.lower().startswith("json"):
                            raw = raw[4:].strip()
                    parsed = json.loads(raw)
                    if parsed.get("title"):
                        seo_meta["title"] = str(parsed["title"])[:95]
                    if parsed.get("description"):
                        seo_meta["description"] = str(parsed["description"])[:4200]
                    if isinstance(parsed.get("tags"), list) and parsed["tags"]:
                        seo_meta["tags"] = [str(t) for t in parsed["tags"][:12]]
                    break
                except Exception:
                    continue

            collected_words = 0
            chapter_idx = 1
            while collected_words < target_words and chapter_idx <= 14:
                sec_prompt = (
                    f"Write Chapter {chapter_idx} of a long-form English YouTube documentary on '{niche}'. "
                    f"Tone: calm, investigative, vivid, original, non-repetitive, around 320-380 words. "
                    f"Return ONLY valid JSON with keys: 'heading' (short title), 'query' (2-4 English visual search words), "
                    f"'narration' (the spoken script paragraphs without bullet points or stage directions)."
                )
                added = False
                for model_name in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
                    try:
                        model = genai.GenerativeModel(model_name)
                        resp = model.generate_content(sec_prompt)
                        txt = (resp.text or "").strip()
                        if txt.startswith("```"):
                            txt = txt.strip("`")
                            if txt.lower().startswith("json"):
                                txt = txt[4:].strip()
                        sec_data = json.loads(txt)
                        narr = str(sec_data.get("narration", "")).strip()
                        if len(narr.split()) >= 80:
                            seo_meta["segments"].append(
                                {
                                    "heading": str(sec_data.get("heading", f"Chapter {chapter_idx}")),
                                    "query": str(sec_data.get("query", "mysterious landscape fog")),
                                    "text": narr,
                                }
                            )
                            collected_words += len(narr.split())
                            added = True
                            break
                    except Exception:
                        continue
                if not added:
                    break
                chapter_idx += 1
        except Exception as e:
            print(f"⚠️ Gemini generation notice: {e}")

    current_words = sum(len(s["text"].split()) for s in seo_meta["segments"])
    if current_words < target_words:
        extra_segments = build_fallback_segments(niche, target_words=target_words - current_words)
        seo_meta["segments"].extend(extra_segments)

    lines = [seo_meta["description"], "", "Chapters:"]
    running_sec = 0
    for seg in seo_meta["segments"]:
        mins = running_sec // 60
        secs = running_sec % 60
        lines.append(f"{mins:02d}:{secs:02d} - {seg['heading']}")
        est_dur = max(12, int(len(seg["text"].split()) / 2.3))
        running_sec += est_dur
    seo_meta["description"] = "\n".join(lines)[:4800]
    return seo_meta


async def synth_tts(text: str, out_mp3: Path) -> None:
    comm = edge_tts.Communicate(text=text, voice="en-US-ChristopherNeural")
    await comm.save(str(out_mp3))


def get_media_duration(file_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(file_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return max(0.5, float(res.stdout.strip()))


def fetch_stock_assets(cfg: dict, query: str, dest_dir: Path) -> tuple[list[Path], list[Path]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    videos: list[Path] = []
    photos: list[Path] = []

    if cfg["pixabay_key"]:
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": cfg["pixabay_key"], "q": query, "per_page": 6},
                timeout=20,
            )
            if r.ok:
                for i, hit in enumerate(r.json().get("hits", [])[:4]):
                    vids = hit.get("videos", {})
                    url = (
                        vids.get("medium", {}).get("url")
                        or vids.get("small", {}).get("url")
                        or vids.get("large", {}).get("url")
                    )
                    if url:
                        p = dest_dir / f"pb_{random.randint(1000,9999)}_{i}.mp4"
                        blob = requests.get(url, timeout=30).content
                        if len(blob) > 2000:
                            p.write_bytes(blob)
                            videos.append(p)
        except Exception:
            pass

    if cfg["coverr_key"]:
        try:
            r = requests.get(
                "https://api.coverr.co/videos",
                params={"query": query, "apiKey": cfg["coverr_key"], "page_size": 4},
                timeout=20,
            )
            if r.ok:
                items = r.json().get("hits", []) or r.json().get("videos", [])
                for i, item in enumerate(items[:3]):
                    url = item.get("urls", {}).get("mp4") or item.get("mp4")
                    if url:
                        p = dest_dir / f"cv_{random.randint(1000,9999)}_{i}.mp4"
                        blob = requests.get(url, timeout=30).content
                        if len(blob) > 2000:
                            p.write_bytes(blob)
                            videos.append(p)
        except Exception:
            pass

    if cfg["unsplash_key"]:
        try:
            r = requests.get(
                "https://api.unsplash.com/search/photos",
                params={"query": query, "per_page": 6, "orientation": "landscape"},
                headers={"Authorization": f"Client-ID {cfg['unsplash_key']}"},
                timeout=20,
            )
            if r.ok:
                for i, item in enumerate(r.json().get("results", [])[:4]):
                    url = item.get("urls", {}).get("regular")
                    if url:
                        p = dest_dir / f"us_{random.randint(1000,9999)}_{i}.jpg"
                        blob = requests.get(url, timeout=30).content
                        if len(blob) > 2000:
                            p.write_bytes(blob)
                            photos.append(p)
        except Exception:
            pass

    return videos, photos


def make_animated_photo_clip(photo_path: Path, out_clip: Path, dur: float, width: int, height: int, fps: int) -> None:
    total_frames = max(1, int(round(dur * fps)))
    vf = (
        f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
        f"crop={width * 2}:{height * 2},"
        f"zoompan=z='min(zoom+0.0015,1.18)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s={width}x{height}:fps={fps},"
        f"format=yuv420p"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-loop",
        "1",
        "-t",
        str(dur),
        "-i",
        str(photo_path),
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(out_clip),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_video_segment_clip(src_video: Path, out_clip: Path, dur: float, width: int, height: int, fps: int) -> None:
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},fps={fps},format=yuv420p"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-stream_loop",
        "-1",
        "-t",
        str(dur),
        "-i",
        str(src_video),
        "-vf",
        vf,
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(out_clip),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_fallback_card(out_img: Path, width: int, height: int, idx: int) -> Path:
    img = Image.new("RGB", (width, height), color=(12, 18, 28))
    draw = ImageDraw.Draw(img)
    palette = [(16, 24, 38), (24, 20, 36), (14, 30, 34)]
    bg = palette[idx % len(palette)]
    draw.rectangle([0, 0, width, height], fill=bg)
    draw.rectangle([80, 80, width - 80, height - 80], outline=(180, 150, 70), width=3)
    img.save(out_img)
    return out_img
     def build_synced_segment(
    seg: dict,
    seg_index: int,
    cfg: dict,
    width: int,
    height: int,
    fps: int,
) -> Path | None:
    seg_dir = WORK_DIR / f"seg_{seg_index:02d}"
    seg_dir.mkdir(parents=True, exist_ok=True)
    audio_mp3 = seg_dir / "voice.mp3"

    try:
        asyncio.run(synth_tts(seg["text"], audio_mp3))
    except Exception as e:
        print(f"⚠️ TTS failed on segment {seg_index}: {e}")
        return None

    voice_dur = get_media_duration(audio_mp3)
    videos, photos = fetch_stock_assets(cfg, seg["query"], seg_dir / "assets")

    if not videos and not photos:
        fb = make_fallback_card(seg_dir / "fb.jpg", width, height, seg_index)
        photos = [fb]

    subclips: list[Path] = []
    remaining = voice_dur
    step_i = 0
    query_words = {w.lower() for w in seg.get("query", "").split() if len(w) > 2}

    while remaining > 0.25:
        use_photo = bool(photos and (not videos or step_i % 5 == 4))

        if use_photo:
            dur = min(remaining, cfg["photo_duration"])
            p_file = photos[step_i % len(photos)]
            c_path = seg_dir / f"sub_{step_i:03d}.mp4"
            make_animated_photo_clip(p_file, c_path, dur, width, height, fps)
        else:
            v_file = videos[step_i % len(videos)]
            src_name = v_file.stem.lower()
            is_highly_related = any(qw in src_name for qw in query_words) or (step_i % 6 == 0)

            if is_highly_related and remaining > cfg["clip_max"] + 1.5:
                preferred_len = random.uniform(cfg["clip_max"] + 1.5, 9.0)
                dur = min(remaining, preferred_len)
            else:
                target_len = random.uniform(cfg["clip_min"], cfg["clip_max"])
                dur = min(remaining, target_len)

            dur = max(0.3, dur)
            c_path = seg_dir / f"sub_{step_i:03d}.mp4"
            make_video_segment_clip(v_file, c_path, dur, width, height, fps)

        subclips.append(c_path)
        remaining -= dur
        step_i += 1

    concat_txt = seg_dir / "list.txt"
    with open(concat_txt, "w", encoding="utf-8") as f:
        for sc in subclips:
            f.write(f"file '{sc.as_posix()}'\n")

    silent_seg = seg_dir / "silent.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_txt),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(silent_seg),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    muxed_seg = seg_dir / "muxed.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(silent_seg),
            "-i",
            str(audio_mp3),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-t",
            f"{voice_dur:.3f}",
            str(muxed_seg),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return muxed_seg


def concat_final_video(segment_videos: list[Path], out_mp4: Path) -> Path:
    list_file = WORK_DIR / "final_list.txt"
    with open(list_file, "w", encoding="utf-8") as f:
        for sv in segment_videos:
            f.write(f"file '{sv.as_posix()}'\n")

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            str(out_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return out_mp4


def upload_private_video(video_path: Path, seo: dict) -> str:
    if not TOKEN_PATH.exists():
        raise FileNotFoundError("token.json missing; set YT_TOKEN secret in GitHub Actions.")

    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), YOUTUBE_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")

    youtube = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {
            "title": str(seo.get("title", "Mystery & Hidden Things"))[:95],
            "description": str(seo.get("description", ""))[:4900],
            "tags": seo.get("tags", ["Mystery", "Hidden Things"]),
            "categoryId": "24",
        },
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response.get("id", "")


def main() -> None:
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    width, height = parse_resolution(cfg["resolution"])
    fps = cfg["fps"]

    seo = generate_long_script_and_seo(cfg)
    built_segments: list[Path] = []
    total_sec = 0.0

    for idx, seg in enumerate(seo["segments"]):
        muxed = build_synced_segment(seg, idx, cfg, width, height, fps)
        if muxed and muxed.exists():
            built_segments.append(muxed)
            total_sec += get_media_duration(muxed)

    if not built_segments:
        raise RuntimeError("No video segments could be generated.")

    final_video = WORK_DIR / "final_mystery_video.mp4"
    concat_final_video(built_segments, final_video)
    actual_dur = get_media_duration(final_video)
    print(f"🎬 Final duration: {actual_dur:.1f}s ({actual_dur/60:.1f} mins)")

    video_id = upload_private_video(final_video, seo)
    print(f"✅ Uploaded as PRIVATE. Video ID: {video_id}")

    shutil.rmtree(WORK_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()

