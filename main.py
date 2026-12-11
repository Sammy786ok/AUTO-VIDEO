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
    segments, idx, word_count = [], 0, 0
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
        "tags": [niche, "Mystery", "Hidden Things", "Unexplained", "Documentary", "Deep Dive", "Secrets"],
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
                f"'tags' (list of 10 relevant tags)."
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
            collected_words, chapter_idx = 0, 1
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
                            seo_meta["segments"].append({
                                "heading": str(sec_data.get("heading", f"Chapter {chapter_idx}")),
                                "query": str(sec_data.get("query", "mysterious landscape fog")),
                                "text": narr,
                            })
                            collected_words += len(narr.split())
                            added = True
                            break
                    except Exception:
                        continue
                if not added:
                    break
                chapter_idx += 1
        except Exception as e:
            print(f"⚠️ Gemini notice: {e}")
    current_words = sum(len(s["text"].split()) for s in seo_meta["segments"])
    if current_words < target_words:
        seo_meta["segments"].extend(build_fallback_segments(niche, target_words=target_words - current_words))
    lines = [seo_meta["description"], "", "Chapters:"]
    running_sec = 0
    for seg in seo_meta["segments"]:
        mins, secs = running_sec // 60, running_sec % 60
        lines.append(f"{mins:02d}:{secs:02d} - {seg['heading']}")
        running_sec += max(12, int(len(seg["text"].split()) / 2.3))
    seo_meta["description"] = "\n".join(lines)[:4800]
    return seo_meta
        
