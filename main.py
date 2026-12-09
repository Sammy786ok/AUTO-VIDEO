#!/usr/bin/env python3
"""
============================================
  YT AUTO AI MAKER - CLOUD EDITION
  Runs on GitHub Actions (No phone needed!)
============================================
"""
import os, sys, json, asyncio, subprocess, requests, hashlib, random, re
from pathlib import Path
import edge_tts
import google.generativeai as genai

BASE = Path(__file__).parent
CONFIG_PATH = BASE / "config.json"

with open(CONFIG_PATH) as f:
    CONFIG = json.load(f)

# Environment variables سے Keys لیں (GitHub Secrets سے)
if os.getenv("GEMINI_KEY"): CONFIG["gemini_key"] = os.getenv("GEMINI_KEY")
if os.getenv("PIXABAY_KEY"): CONFIG["pixabay_key"] = os.getenv("PIXABAY_KEY")
if os.getenv("UNSPLASH_KEY"): CONFIG["unsplash_key"] = os.getenv("UNSPLASH_KEY")
if os.getenv("COVERR_KEY"): CONFIG["coverr_key"] = os.getenv("COVERR_KEY")

MEDIA = BASE / "media"
SEGMENTS = BASE / "segments"
OUTPUT = BASE / "output"
for d in [MEDIA, SEGMENTS, OUTPUT]: d.mkdir(parents=True, exist_ok=True)

genai.configure(api_key=CONFIG["gemini_key"])
model = genai.GenerativeModel('gemini-pro')

seen_hashes = set()
seen_api_ids = set()

def is_duplicate(path):
    if not path.exists(): return True
    with open(path, "rb") as f: h = hashlib.sha256(f.read()).hexdigest()
    if h in seen_hashes: return True
    seen_hashes.add(h); return False

def generate_script_and_seo(niche):
    print(f"🧠 Gemini writing script for: {niche}")
    prompt = f"""Act as a top YouTube documentary scriptwriter and SEO expert.
Niche: {niche}

1. Write a captivating English documentary script (~2500 words, ~20-25 min). 
   Use '...' for natural pauses. Make it engaging and professional.

2. At the very end, provide ONLY this JSON block (no extra text):
```json
{{"title": "A viral trending title under 60 chars", "description": "SEO description with timestamps", "tags": ["tag1","tag2","tag3","tag4","tag5"], "thumbnail_prompt": "Detailed viral thumbnail description"}}
```"""
    response = model.generate_content(prompt).text
    json_match = re.search(r'```json\s*(.*?)\s*```', response, re.DOTALL)
    seo_data = json.loads(json_match.group(1)) if json_match else {"title": f"{niche} Documentary", "description": "", "tags": [niche], "thumbnail_prompt": niche}
    script_text = response.split('```json')[0].strip()
    return script_text, seo_data

async def generate_voice(script_text):
    print("🎙️ Generating voice...")
    voice_path = BASE / "voice.mp3"
    comm = edge_tts.Communicate(script_text, CONFIG["voice_name"], rate=CONFIG["voice_rate"])
    await comm.save(str(voice_path))
    dur = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(voice_path)]).decode().strip()
    return voice_path, float(dur)

def search_media(keyword, is_video=True):
    results = []
    if is_video:
        try:
            r = requests.get("https://pixabay.com/api/videos/", params={"key": CONFIG["pixabay_key"], "q": keyword, "per_page": 15}, timeout=30).json().get("hits", [])
            for h in r:
                aid = str(h["id"])
                if aid in seen_api_ids: continue
                v = h.get("videos", {}).get("large") or h.get("videos", {}).get("medium")
                if v and v.get("url"): results.append({"api_id": aid, "type": "video", "url": v["url"]}); seen_api_ids.add(aid)
        except: pass
    else:
        try:
            r = requests.get("https://api.unsplash.com/search/photos", headers={"Authorization": f"Client-ID {CONFIG['unsplash_key']}"}, params={"query": keyword, "per_page": 15}, timeout=30).json().get("results", [])
            for p in r:
                aid = str(p["id"])
                if aid in seen_api_ids: continue
                results.append({"api_id": aid, "type": "image", "url": p["urls"]["regular"]}); seen_api_ids.add(aid)
        except: pass
    return results

def download_and_sync(voice_duration, niche):
    print("🎬 Fetching media...")
    keywords = [niche] + ["nature", "mystery", "space", "history", "ocean", "forest", "city", "technology", "animals"]
    all_assets = []
    for kw in keywords:
        all_assets.extend(search_media(kw, True))
        all_assets.extend(search_media(kw, False))
    random.shuffle(all_assets)
    
    selected = []
    current_dur = 0.0
    for item in all_assets:
        if current_dur >= voice_duration: break
        ext = ".mp4" if item["type"] == "video" else ".jpg"
        path = MEDIA / f"{item['api_id']}{ext}"
        try:
            r = requests.get(item["url"], headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            if r.status_code != 200 or len(r.content) < 5000: continue
            path.write_bytes(r.content)
            if is_duplicate(path): path.unlink(missing_ok=True); continue
            item["path"] = path
            remaining = voice_duration - current_dur
            if item["type"] == "video":
                item["duration"] = max(2.0, remaining) if remaining <= CONFIG["clip_max"] else random.randint(CONFIG["clip_min"], CONFIG["clip_max"])
            else:
                item["duration"] = CONFIG["image_duration"]
            selected.append(item)
            current_dur += item["duration"]
        except: pass
    return selected

def build_video(assets, voice_path):
    print("🎥 Building video...")
    W, H = CONFIG["width"], CONFIG["height"]
    crop = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={CONFIG['fps']},format=yuv420p"
    scenes = []
    for i, item in enumerate(assets):
        target = SEGMENTS / f"scene_{i:03d}.mp4"
        if item["type"] == "video":
            cmd = ["ffmpeg", "-y", "-i", str(item["path"]), "-t", str(item["duration"]), "-vf", crop, "-an", "-c:v", "libx264", "-preset", "ultrafast", str(target)]
        else:
            kb = f"scale={int(W*1.15)}:{int(H*1.15)},crop={W}:{H},zoompan=z='min(zoom+0.0005,1.15)':d={int(item['duration']*CONFIG['fps'])}:s={W}x{H}:fps={CONFIG['fps']},format=yuv420p"
            cmd = ["ffmpeg", "-y", "-loop", "1", "-framerate", str(CONFIG["fps"]), "-i", str(item["path"]), "-vf", kb, "-t", str(item["duration"]), "-an", "-c:v", "libx264", "-preset", "ultrafast", str(target)]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if target.exists(): scenes.append(str(target))

    list_file = BASE / "scenes.txt"
    list_file.write_text("\n".join(f"file '{s}'" for s in scenes))
    silent = BASE / "silent.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(silent)], stdout=subprocess.DEVNULL)

    final = OUTPUT / "FINAL_VIDEO.mp4"
    subprocess.run(["ffmpeg", "-y", "-i", str(silent), "-i", str(voice_path), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-b:a", "192k", "-shortest", str(final)])
    return final if final.exists() else None

def upload_to_yt(video_path, seo_data):
    print("📤 Uploading to YouTube...")
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
    client_secrets = BASE / "client_secrets.json"
    if not client_secrets.exists():
        print("❌ client_secrets.json missing!"); return

    token_file = BASE / "token.json"
    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES) if token_file.exists() else None
    
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(requests.Request())
        else:
            # GitHub Actions میں browser نہیں کھل سکتا - پہلے سے token.json چاہیے
            print("❌ No valid token. Run locally first to generate token.json"); return

    youtube = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {"title": seo_data["title"], "description": seo_data["description"], "tags": seo_data["tags"], "categoryId": "28"},
        "status": {"privacyStatus": "public"}
    }
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status: print(f"   ⬆️ {int(status.progress() * 100)}%")
    print(f"🎉 Uploaded! Video ID: {response['id']}")

if __name__ == "__main__":
    print("="*50 + "\n  🤖 YT AUTO AI MAKER - CLOUD\n" + "="*50)
    niche = CONFIG.get("niche", "Space Mysteries")
    script_text, seo_data = generate_script_and_seo(niche)
    voice_path, voice_dur = asyncio.run(generate_voice(script_text))
    print(f"⏱️ Duration: {voice_dur/60:.1f} mins")
    assets = download_and_sync(voice_dur, niche)
    final_video = build_video(assets, voice_path)
    if final_video: upload_to_yt(final_video, seo_data)
    print("✅ DONE!")
```

---

## 📝 فائل 3: `requirements.txt`

```
requests
edge-tts
Pillow
google-generativeai
google-api-python-client
google-auth-oauthlib
google-auth-httplib2
