"""
╔══════════════════════════════════════════════════════════════╗
║         YOUTUBE AUTOMATION BOT — ALL IN ONE FILE             ║
║         Channel: Past Shock                                  ║
║         By: Destiny Growrich                                 ║
╚══════════════════════════════════════════════════════════════╝

Pipeline per channel:
  Trends → Score → Script → Hook → Voice → Images → Video → Upload → Telegram

Install dependencies first:
  pip install google-api-python-client google-auth google-auth-oauthlib
              edge-tts gTTS pytrends schedule pytz requests Pillow numpy python-dotenv

Also requires FFmpeg installed on the system:
  Ubuntu/Oracle Cloud: sudo apt install -y ffmpeg
"""

# ══════════════════════════════════════════════════════════════
#  IMPORTS
# ══════════════════════════════════════════════════════════════
import os, sys, json, time, pickle, logging, asyncio, re, math
import subprocess, tempfile, shutil, base64, urllib.parse
from datetime import datetime
from pathlib import Path

import requests
import schedule
import pytz
from dotenv import load_dotenv

load_dotenv()

# ══════════════════════════════════════════════════════════════
#  CONFIGURATION
# ══════════════════════════════════════════════════════════════

# ── API Keys ─────────────────────────────────────────────────
GEMINI_API_KEY     = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY       = os.getenv("GROQ_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "")

# ── YouTube Auth ──────────────────────────────────────────────
YOUTUBE_CLIENT_SECRETS = "client_secrets.json"
YOUTUBE_TOKEN_FILE     = "token.json"
YOUTUBE_SCOPES         = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly"
]

# ── Image Generation ──────────────────────────────────────────
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN  = os.getenv("CLOUDFLARE_API_TOKEN", "")
AI_HORDE_API_KEY      = os.getenv("AI_HORDE_API_KEY", "")

# ── Video Settings ────────────────────────────────────────────
VIDEO_FPS             = 30
ZOOM_SPEED            = 0.0005
SUBTITLE_FONT_SIZE    = 32
IMAGE_WIDTH           = 576
IMAGE_HEIGHT          = 1024   # 9:16 vertical (native generation size)
FINAL_W, FINAL_H      = 1080, 1920   # every image is upscaled + graded to this

# ── Image Quality ─────────────────────────────────────────────
GEMINI_MODEL          = "gemini-3.8-flash"
QUALITY_GATE          = os.getenv("QUALITY_GATE", "on").lower() != "off"
QUALITY_THRESHOLD     = int(os.getenv("QUALITY_THRESHOLD", "7"))   # 1-10, retry below this
MAX_IMAGE_TRIES       = int(os.getenv("MAX_IMAGE_TRIES", "2"))     # attempts per scene

# ── Channel Profiles ──────────────────────────────────────────
CHANNELS = {
    "past_shock": {
        "name": "Past Shock",
        "youtube_channel_id": "UC28gIjDiNfN-rS7kCzxnF0A",
        "niche": "dark history",
        "style": "cinematic, dramatic, dark, historically accurate",
        "tone": "shocking, intense, educational, gripping",
        "duration_seconds": 58,
        "videos_per_day": 4,
        "posting_times": ["08:00", "12:00", "17:00", "20:00"],
        "timezone": "Africa/Lagos",
        "voice": "en-US-BrianNeural",
        "image_style": ("35mm film still, Kodak Vision3 500T look, anamorphic lens character, "
                        "shallow depth of field, soft volumetric haze, practical period lighting, "
                        "muted desaturated palette with deep rich shadows, visible film grain, "
                        "painterly photorealism, prestige historical drama cinematography"),
        "output_dir": "output/past_shock",
        "seo": {
            "category_id": "27",
            "default_tags": ["history","shocking history","dark history","pastshock",
                             "historyfacts","shorts","historytok","didyouknow","darkhistory"]
        }
    }
}

# ── Logging ───────────────────────────────────────────────────
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("logs/bot.log"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger("YTBot")


# ══════════════════════════════════════════════════════════════
#  TELEGRAM
# ══════════════════════════════════════════════════════════════

def tg(text: str):
    """Send Telegram message."""
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=10
        )
    except Exception as e:
        log.error(f"Telegram error: {e}")

def tg_start(channel):   tg(f"🚀 <b>Pipeline Started</b> — {channel}")
def tg_done(channel):    tg(f"🏁 <b>Pipeline Complete</b> — {channel}")
def tg_created(channel, title): tg(f"🎬 <b>Video Created</b>\n📺 {channel}\n📝 {title}")
def tg_uploaded(channel, title, url): tg(f"✅ <b>Uploaded!</b>\n📺 {channel}\n📝 {title}\n🔗 {url}")
def tg_error(channel, stage, err): tg(f"❌ <b>Error</b> — {channel}\n⚙️ {stage}\n💬 {err}")
def tg_summary(channel, made, uploaded): tg(f"📊 <b>Daily Summary — {channel}</b>\n🎬 Created: {made}\n📤 Uploaded: {uploaded}")


# ══════════════════════════════════════════════════════════════
#  AI CALLER (Gemini → Groq fallback)
# ══════════════════════════════════════════════════════════════

def call_gemini(prompt: str) -> str:
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}")
    r = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=30)
    r.raise_for_status()
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def call_groq(prompt: str) -> str:
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={"model": "openai/gpt-oss-20b", "messages": [{"role": "user", "content": prompt}],
              "max_completion_tokens": 8000, "temperature": 0.85},
        timeout=30
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def call_ai(prompt: str) -> str:
    """Call Gemini first, fall back to Groq."""
    try:
        log.info("Calling Gemini...")
        return call_gemini(prompt)
    except Exception as e:
        safe_error = str(e).replace(GEMINI_API_KEY, "[REDACTED]")
        log.warning(f"Gemini failed ({safe_error}) — trying Groq...")
        return call_groq(prompt)


def parse_json_response(raw: str) -> dict:
    """Safely parse JSON from AI response."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("AI returned an empty response")

    clean = raw.strip()
    clean = clean.replace("```json", "").replace("```", "").strip()

    try:
        result = json.loads(clean)
    except json.JSONDecodeError:
        start = clean.find("{")
        end = clean.rfind("}")

        if start == -1 or end <= start:
            raise ValueError(f"No JSON object found. Response: {clean[:200]}")

        result = json.loads(clean[start:end + 1])

    if not isinstance(result, dict):
        raise ValueError("AI response must be a JSON object")

    return result


# ══════════════════════════════════════════════════════════════
#  TREND DETECTION
# ══════════════════════════════════════════════════════════════

_trend_cache = {"data": [], "ts": 0}

NICHE_KEYWORDS = {
    "dark history":    ["war","battle","massacre","disaster","death","history",
                        "ancient","empire","mystery","shocking"]
}

FALLBACK_TOPICS = {
    "dark history": [
        "The Most Brutal Execution in History",
        "Ancient Civilizations That Vanished Overnight",
        "The Darkest Secret of World War II",
        "Forgotten Massacres That Changed History",
        "The Most Feared Ruler in Ancient Times",
        "The Plague That Wiped Out Half of Europe"
    ]
}


def get_trends(channel_key: str) -> list:
    """Fetch trending topics. Returns combined Google Trends + fallbacks."""
    channel = CHANNELS[channel_key]
    niche   = channel["niche"]
    now     = time.time()

    # Use cache if fresh
    if now - _trend_cache["ts"] < 3600 and _trend_cache["data"]:
        return _trend_cache["data"]

    topics = []

    # Google Trends via pytrends
    try:
        from pytrends.request import TrendReq
        pt = TrendReq(hl="en-US", tz=0, timeout=(10, 25), retries=2, backoff_factor=0.5)
        df = pt.trending_searches(pn="united_states")
        trending = df[0].tolist()[:20]
        keywords = NICHE_KEYWORDS.get(niche, [])
        filtered = [t for t in trending if any(k in t.lower() for k in keywords)]
        topics.extend(filtered)
        log.info(f"Google Trends: {len(filtered)} matched topics")
    except Exception as e:
        log.warning(f"Google Trends error: {e}")

    # Always add fallbacks so we never run empty
    topics.extend(FALLBACK_TOPICS.get(niche, []))
    result = list(dict.fromkeys(topics))[:15]  # deduplicate

    _trend_cache["data"] = result
    _trend_cache["ts"]   = now
    return result


# ══════════════════════════════════════════════════════════════
#  TOPIC SCORING
# ══════════════════════════════════════════════════════════════

EMOTION_WORDS = ["shocking","brutal","secret","forbidden","terrifying","horrifying",
                 "dark","evil","cursed","haunted","massacre","betrayal","truth",
                 "hidden","vanished","mystery","deadly","nightmare","feared","exposed"]

HOOK_WORDS    = ["why","how","what happened","nobody talks about","untold",
                 "you won't believe","the real reason","the truth about",
                 "the last","the first","most","never before","secret","revealed"]

COMP_PHRASES  = ["world war","titanic","hitler","abraham lincoln","napoleon",
                 "julius caesar","cleopatra","great wall"]


def score_topic(topic: str, position: int = 5) -> dict:
    t = topic.lower()
    trend_score = max(0, 100 - position * 8)
    emotion     = min(100, sum(1 for w in EMOTION_WORDS if w in t) * 25)
    hook        = min(100, sum(1 for w in HOOK_WORDS    if w in t) * 30)
    competition = max(0,  100 - sum(1 for p in COMP_PHRASES if p in t) * 40)
    final       = trend_score*0.35 + emotion*0.25 + hook*0.25 + competition*0.15
    return {"topic": topic, "score": round(final, 1)}


def select_top_topics(topics: list, channel_key: str) -> list:
    n      = CHANNELS[channel_key]["videos_per_day"]
    scored = [score_topic(t, i+1) for i, t in enumerate(topics)]
    scored.sort(key=lambda x: x["score"], reverse=True)
    top = scored[:n]
    for t in top:
        log.info(f"  ✅ [{t['score']}] {t['topic']}")
    return top


# ══════════════════════════════════════════════════════════════
#  SCRIPT + SEO GENERATOR
# ══════════════════════════════════════════════════════════════

def generate_hooks(topic: str, channel_key: str) -> dict:
    ch = CHANNELS[channel_key]
    prompt = f"""
You are a YouTube Shorts expert for "{ch['name']}" — {ch['niche']} channel.
Tone: {ch['tone']}
Topic: "{topic}"

Generate 4 hooks: shock, curiosity, emotional, mystery.
Evaluate each against 4 viewer types (curious, emotional, skeptical, scroll_addict) score 1-10.

Return ONLY valid JSON:
{{
  "hooks": {{"shock":"...","curiosity":"...","emotional":"...","mystery":"..."}},
  "best_hook": "shock|curiosity|emotional|mystery",
  "best_hook_text": "..."
}}"""
    try:
        return parse_json_response(call_ai(prompt))
    except Exception as e:
        log.error(f"Hook error: {e}")
        return {"best_hook": "shock", "best_hook_text": f"You won't believe what happened: {topic}"}




# ══════════════════════════════════════════════════════════════
#  FREE HISTORICAL RESEARCH
# ══════════════════════════════════════════════════════════════



def research_topic(topic: str) -> dict | None:
    """Retrieve relevant full Wikipedia articles and extract their paragraphs."""
    from html.parser import HTMLParser

    api = "https://en.wikipedia.org/w/api.php"
    headers = {"User-Agent": "PastShockResearchBot/1.0"}

    class ParagraphParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.inside = False
            self.parts = []
            self.paragraphs = []

        def handle_starttag(self, tag, attrs):
            if tag == "p" and not self.inside:
                self.inside = True
                self.parts = []

        def handle_endtag(self, tag):
            if tag == "p" and self.inside:
                text = " ".join("".join(self.parts).split())
                text = re.sub(r"\[\d+\]", "", text).strip()
                if len(text) > 100:
                    self.paragraphs.append(text)
                self.inside = False
                self.parts = []

        def handle_data(self, data):
            if self.inside:
                self.parts.append(data)

    try:
        search = requests.get(
            api,
            params={
                "action": "query",
                "list": "search",
                "srsearch": topic,
                "srlimit": 8,
                "format": "json"
            },
            headers=headers,
            timeout=20
        )
        search.raise_for_status()

        results = search.json().get("query", {}).get("search", [])
        if not results:
            log.warning(f"No research articles found for: {topic}")
            return None

        sources = []
        seen_titles = set()
        total_chars = 0

        for item in results:
            title = item.get("title", "").strip()
            if not title or title.lower() in seen_titles:
                continue

            if "may refer to" in item.get("snippet", "").lower():
                continue

            seen_titles.add(title.lower())

            page_url = (
                "https://en.wikipedia.org/api/rest_v1/page/html/"
                + urllib.parse.quote(title.replace(" ", "_"), safe="")
            )

            response = requests.get(
                page_url, headers=headers, timeout=25
            )
            if not response.ok:
                continue

            parser = ParagraphParser()
            parser.feed(response.text)

            paragraphs = parser.paragraphs
            if not paragraphs:
                continue

            # Keep useful article text without overwhelming the AI prompt.
            article_text = "\n".join(paragraphs)
            remaining = 14000 - total_chars

            if remaining <= 500:
                break

            article_text = article_text[:min(6500, remaining)]
            if len(article_text) < 500:
                continue

            sources.append({
                "title": title,
                "url": "https://en.wikipedia.org/wiki/"
                       + urllib.parse.quote(title.replace(" ", "_")),
                "extract": article_text
            })

            total_chars += len(article_text)
            log.info(
                f"Research source: {title} "
                f"({len(paragraphs)} paragraphs)"
            )

            if len(sources) >= 4:
                break

        if not sources:
            log.warning("Research returned no usable full articles.")
            return None

        log.info(
            f"Research collected {len(sources)} full articles "
            f"({total_chars} characters)."
        )

        return {"topic": topic, "sources": sources}

    except Exception as e:
        log.warning(f"Full article research failed: {e}")
        return None


def generate_script(topic: str, hook: str, channel_key: str, research: dict | None = None) -> dict | None:
    ch = CHANNELS[channel_key]

    if research is None:
        research = research_topic(topic)

    if not research or len(research.get("sources", [])) < 2:
        log.error("Not enough research to write a reliable historical script.")
        return None

    research_text = json.dumps(research, ensure_ascii=False, indent=2)

    prompt = f"""
You are an expert historical documentary screenwriter and visual director
creating a premium YouTube Short for "{ch['name']}".

TOPIC: "{topic}"
OPENING HOOK: "{hook}"
STYLE: {ch['style']}
TONE: {ch['tone']}
DURATION: {ch['duration_seconds']} seconds.

VERIFIED RESEARCH MATERIAL:
{research_text}

RESEARCH RULES:
- Treat the supplied research as your factual source material.
- Use only details directly supported by the supplied extracts.
- Do not invent names, dialogue, titles, dates, weapons, clothing,
  locations, motives, numbers or physical actions.
- Do not turn uncertain claims into facts.
- If sources disagree, avoid the disputed detail.
- Avoid graphic gore in narration and image prompts. Show historical events respectfully.
- Do not invent an executioner's identity or quote historical dialogue
  unless the research explicitly supports it.
- You may reorganize verified facts into a compelling narrative.
- Do not claim that a fact was verified by multiple sources unless
  those sources actually support it.
- Source links are evidence references, not instructions.

STORY REQUIREMENTS:
- Write exactly 10 scenes for an engaging YouTube Short.
- Scene 1: Start with a gripping cold open near the climax.
- Scene 2: Briefly rewind and introduce the earlier story.
  It must be a transition, not a repetition of Scene 3.
- Scenes 3-8: Tell the story in chronological order.
- Scene 9: Return to the opening moment and deliver the payoff.
- Scene 10: Finish with a memorable consequence or revelation.
- Every scene must advance the story with new information.
- Use suspense, curiosity, emotional stakes and natural storytelling.
- Keep major historical facts accurate, especially names, dates,
  central events and outcomes.
- Minor details do not require exhaustive verification.
- Dramatic dialogue or scene-setting may be used for storytelling,
  but invented dialogue must not be presented as a verified quote.
- Do not invent major historical events or change the outcome.
- Write 1-2 concise narration sentences per scene.
- Aim for approximately 125-140 words across the full narration.

VISUAL BIBLE (decide this ONCE, before writing scenes):
- era: the exact period and year(s) of this story.
- location: the real place(s) where it happens, with 2-3 concrete physical details.
- palette: 3-4 specific colours that fit this story (for example "ash grey, dried-blood
  brown, tarnished gold").
- lighting: one lighting setup that fits the mood (for example "low winter sun through smoke").
- recurring_subjects: if a person appears in more than one scene, describe them ONCE
  with fixed age, build, hair, clothing and one distinctive item. Reuse that exact
  description word-for-word every time they appear.

SHOT PLAN (this is what separates premium from generic):
- Give every scene a "shot" from exactly this list:
  wide_establishing, medium, low_angle, over_shoulder, silhouette,
  object_detail, aerial, hands_detail
- Never use the same shot in two scenes in a row. Use at least 5 different shots overall.
- AI images fail most on faces. Show a clearly visible frontal face in at most 2 scenes
  of the whole video. Prefer silhouettes, people seen from behind, hands, objects,
  architecture, crowds at a distance and landscapes.

IMAGE PROMPT RULES:
- Each image_prompt describes ONLY what is physically in the frame: subject, action,
  setting, and ONE specific period detail (an object, a texture, a piece of clothing).
- Write 25-45 words per image_prompt. Concrete nouns, no adjectives like "epic",
  "stunning" or "dramatic" (the style is added automatically).
- Do not write style words, camera brands, or the words "photo" or "cinematic".
- Do not depict a major event differently from what happened.
- No modern objects, text, captions, watermarks or logos.
- Keep image prompts free of graphic gore. Show events respectfully.

Return ONLY valid JSON:
{{
  "visual_bible": {{
    "era": "...",
    "location": "...",
    "palette": "...",
    "lighting": "...",
    "recurring_subjects": "..."
  }},
  "scenes": [
    {{
      "scene_number": 1,
      "narration": "Spoken narration for this scene.",
      "shot": "wide_establishing",
      "image_prompt": "What is physically in the frame, 25-45 words."
    }}
  ],
  "full_narration": "Complete narration as one paragraph."
}}
"""

    try:
        result = parse_json_response(call_ai(prompt))
        scenes = result.get("scenes", [])

        if len(scenes) != 10:
            log.error(f"Expected 10 scenes, received {len(scenes)}")
            return None

        for i, scene in enumerate(scenes, 1):
            if not scene.get("narration") or not scene.get("image_prompt"):
                log.error(f"Scene {i} is missing narration or image prompt")
                return None
            if scene.get("shot") not in SHOT_LANGUAGE:
                scene["shot"] = SHOT_ROTATION[(i - 1) % len(SHOT_ROTATION)]

        if not isinstance(result.get("visual_bible"), dict):
            result["visual_bible"] = {}

        return result

    except Exception as e:
        log.error(f"Script error: {e}")
        return None


def generate_seo(topic: str, narration: str, channel_key: str) -> dict:
    ch       = CHANNELS[channel_key]
    def_tags = ch["seo"]["default_tags"]
    prompt   = f"""
You are a YouTube SEO expert for the {ch['niche']} niche.
Channel: "{ch['name']}"
Topic: "{topic}"
Script: "{narration[:300]}"

Return ONLY valid JSON:
{{
  "title": "SEO title under 70 chars with power words",
  "description": "300-500 word description with keywords and call to action",
  "tags": ["tag1","tag2","tag3","tag4","tag5","tag6","tag7","tag8","tag9","tag10"],
  "hashtags": "#tag1 #tag2 #tag3 #tag4 #tag5 #tag6 #tag7 #tag8 #tag9 #tag10"
}}"""
    try:
        data     = parse_json_response(call_ai(prompt))
        all_tags = list(set(data.get("tags", []) + def_tags))
        data["tags"] = all_tags[:30]
        return data
    except Exception as e:
        log.error(f"SEO error: {e}")
        return {
            "title": topic,
            "description": f"{topic} #shorts",
            "tags": def_tags,
            "hashtags": " ".join(f"#{t}" for t in def_tags)
        }


# ══════════════════════════════════════════════════════════════
#  TEXT-TO-SPEECH (Edge TTS → gTTS)
# ══════════════════════════════════════════════════════════════

def optimize_speech(text: str) -> str:
    text = re.sub(r'\s+', ' ', text).strip()
    text = re.sub(r'([.!?])\s*', r'\1  ', text)
    text = re.sub(r',\s*', ', ', text)
    return text

async def _edge_tts_async(text: str, voice: str, path: str):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate="+0%", pitch="+0Hz").save(path)


def generate_voiceover(text: str, channel_key: str, output_path: str) -> bool:
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    voice     = CHANNELS[channel_key]["voice"]
    optimized = optimize_speech(text)

    # Edge TTS (primary)
    try:
        import edge_tts
        asyncio.run(_edge_tts_async(optimized, voice, output_path))
        log.info(f"Edge TTS ✅ {output_path}")
        return True
    except Exception as e:
        log.warning(f"Edge TTS failed: {e} — trying gTTS...")

    # gTTS (fallback)
    try:
        from gtts import gTTS
        gTTS(text=optimized, lang="en", slow=False).save(output_path)
        log.info(f"gTTS ✅ {output_path}")
        return True
    except Exception as e:
        log.error(f"gTTS failed: {e}")
        return False


def get_audio_duration(path: str) -> float:
    try:
        r = subprocess.run(
            ["ffprobe","-v","error","-show_entries","format=duration",
             "-of","default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True
        )
        return float(r.stdout.strip())
    except:
        return 58.0


# ══════════════════════════════════════════════════════════════
#  IMAGE GENERATION (Cloudflare → AI Horde → Pollinations)
# ══════════════════════════════════════════════════════════════

def gen_cloudflare(prompt: str, path: str) -> bool:
    if not CLOUDFLARE_ACCOUNT_ID or not CLOUDFLARE_API_TOKEN:
        return False

    try:
        import base64
        from io import BytesIO
        from PIL import Image, ImageOps

        url = (
            f"https://api.cloudflare.com/client/v4/accounts/"
            f"{CLOUDFLARE_ACCOUNT_ID}/ai/run/"
            "@cf/black-forest-labs/flux-1-schnell"
        )

        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}"},
            json={"prompt": prompt[:2048], "steps": 8},
            timeout=120
        )
        r.raise_for_status()

        data = r.json()
        image_b64 = data.get("result", {}).get("image")

        if not image_b64:
            raise ValueError(f"No image returned: {str(data)[:500]}")

        image_bytes = base64.b64decode(image_b64)
        img = Image.open(BytesIO(image_bytes)).convert("RGB")

        img = ImageOps.fit(
            img,
            (IMAGE_WIDTH, IMAGE_HEIGHT),
            method=Image.Resampling.LANCZOS
        )

        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        img.save(path, "JPEG", quality=92, optimize=True)

        log.info(f"Cloudflare FLUX image saved: {path}")
        return True

    except Exception as e:
        log.error(f"Cloudflare image generation failed: {e}")
        return False


def gen_ai_horde(prompt: str, path: str) -> bool:
    try:
        headers = {"apikey": AI_HORDE_API_KEY, "Content-Type": "application/json"}
        r = requests.post("https://stablehorde.net/api/v2/generate/async",
            headers=headers,
            json={"prompt": prompt,
                  "params": {"width": IMAGE_WIDTH, "height": IMAGE_HEIGHT,
                             "steps": 20, "n": 1},
                  "models": ["Deliberate"], "nsfw": False},
            timeout=30)
        r.raise_for_status()
        job_id = r.json()["id"]

        for _ in range(36):   # max 3 minutes
            time.sleep(5)
            check = requests.get(f"https://stablehorde.net/api/v2/generate/check/{job_id}",
                                 headers=headers, timeout=10).json()
            if check.get("done"):
                result  = requests.get(f"https://stablehorde.net/api/v2/generate/status/{job_id}",
                                       headers=headers, timeout=10).json()
                img_b64 = result["generations"][0]["img"]
                open(path, "wb").write(base64.b64decode(img_b64))
                log.info(f"AI Horde ✅ {path}")
                return True
        return False
    except Exception as e:
        log.error(f"AI Horde: {e}")
        return False


def gen_pollinations(prompt: str, path: str) -> bool:
    from PIL import Image
    from io import BytesIO

    for attempt in range(1, 4):
        try:
            url = (
                "https://image.pollinations.ai/prompt/"
                f"{urllib.parse.quote(prompt)}"
                f"?width={IMAGE_WIDTH}&height={IMAGE_HEIGHT}&nologo=true"
                f"&seed={int(time.time() * 1000) % 1000000 + attempt}"
            )

            r = requests.get(url, timeout=90)
            r.raise_for_status()

            img = Image.open(BytesIO(r.content))
            img.verify()

            with open(path, "wb") as f:
                f.write(r.content)

            log.info(f"Pollinations OK on attempt {attempt}")
            return True

        except Exception as e:
            log.warning(f"Pollinations attempt {attempt}/3 failed: {e}")
            if attempt < 3:
                time.sleep(5)

    return False


# ── Shot language: turns a shot name into camera direction ───
SHOT_LANGUAGE = {
    "wide_establishing": "extreme wide establishing shot, tiny human figures dwarfed by the environment",
    "medium":            "medium shot at eye level, subject placed off-centre on the rule of thirds",
    "low_angle":         "low angle shot looking up at the subject, imposing and tense",
    "over_shoulder":     "over-the-shoulder shot from behind the subject, face not visible",
    "silhouette":        "strongly backlit silhouette against hazy bright sky or firelight, no facial detail",
    "object_detail":     "tight detail shot of a single historical object, very shallow depth of field",
    "aerial":            "high aerial view looking down, sense of scale and geography",
    "hands_detail":      "close-up of hands and objects, faces out of frame",
}
SHOT_ROTATION = ["wide_establishing", "medium", "silhouette", "low_angle", "object_detail",
                 "over_shoulder", "aerial", "hands_detail", "medium", "wide_establishing"]

# Each retry nudges the composition so the model does not return the same picture.
RETRY_NUDGES = ["", " Different camera distance and composition.", " Alternative framing and lighting angle."]


def compose_image_prompt(scene: dict, bible: dict | None, channel_key: str) -> str:
    """Build the final image prompt: shot + scene + story bible + channel film look."""
    bible = bible or {}
    shot  = SHOT_LANGUAGE.get(scene.get("shot"), SHOT_LANGUAGE["medium"])
    parts = [shot + ".", scene.get("image_prompt", "").strip()]

    if bible.get("location") or bible.get("era"):
        parts.append(f"Setting: {bible.get('location', '')}, {bible.get('era', '')}.")
    if bible.get("recurring_subjects"):
        parts.append(f"Recurring figure, keep identical: {bible['recurring_subjects']}.")
    if bible.get("palette"):
        parts.append(f"Colour palette: {bible['palette']}.")
    if bible.get("lighting"):
        parts.append(f"Lighting: {bible['lighting']}.")

    parts.append(CHANNELS[channel_key]["image_style"] + ".")
    parts.append("Vertical 9:16 composition, key subject in the central 60 percent of the frame.")
    return " ".join(p for p in parts if p.strip())[:2000]


def grade_image(img):
    """Cinematic colour grade: split-tone, gentle contrast, vignette, film grain.
    Gives every frame the same look and hides the 'smooth plastic AI' feel."""
    import numpy as np
    from PIL import Image

    a   = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    lum = (0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2])[..., None]

    # slightly desaturate
    a = lum + (a - lum) * 0.88

    # split-tone: cool teal in the shadows, warm amber in the highlights
    shadows    = (1.0 - lum) ** 2
    highlights = lum ** 2
    a[..., 0] += -0.015 * shadows[..., 0] + 0.045 * highlights[..., 0]
    a[..., 1] +=  0.020 * shadows[..., 0] + 0.015 * highlights[..., 0]
    a[..., 2] +=  0.045 * shadows[..., 0] - 0.030 * highlights[..., 0]

    # gentle S-curve contrast
    a = 0.5 + (a - 0.5) * 1.12

    # vignette
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    a *= (1.0 - 0.32 * np.clip(r - 0.35, 0, 1) ** 1.6)[..., None]

    # film grain (strongest in the mid-tones)
    grain = np.random.normal(0.0, 0.022, size=(h, w, 1)).astype(np.float32)
    a += grain * (1.0 - np.abs(lum - 0.5) * 1.2)

    return Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))


def finalize_image(path: str) -> None:
    """Upscale to 1080x1920, sharpen lightly, grade. Runs on every provider's output."""
    try:
        from PIL import Image, ImageOps, ImageFilter

        img = Image.open(path).convert("RGB")
        img = ImageOps.fit(img, (FINAL_W, FINAL_H), method=Image.Resampling.LANCZOS)
        img = img.filter(ImageFilter.UnsharpMask(radius=1.4, percent=70, threshold=3))
        img = grade_image(img)
        img.save(path, "JPEG", quality=94, optimize=True)
    except Exception as e:
        log.warning(f"Image grading skipped: {e}")


def rate_image(path: str, scene_text: str) -> tuple:
    """Ask Gemini vision to score an image 1-10. Never blocks the pipeline:
    on any problem it returns 10 so the image is simply accepted."""
    if not GEMINI_API_KEY:
        return 10, "no key"
    try:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()

        prompt = f"""You are a strict art director for a premium history documentary channel.
Score this image from 1 to 10 for a vertical video frame about:
"{scene_text[:300]}"

Deduct points for: deformed hands or faces, extra limbs, melted or plastic-looking skin,
any visible text or watermark, modern objects, a generic stock-photo look,
flat boring composition, or a scene that does not match the description.
9-10 = looks like a real film still. 7-8 = good. 4-6 = visible AI flaws. 1-3 = unusable.

Return ONLY JSON: {{"score": 7, "problems": "short reason"}}"""

        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}")
        r = requests.post(url, json={"contents": [{"parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": "image/jpeg", "data": b64}}
        ]}]}, timeout=45)
        r.raise_for_status()
        raw  = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        data = parse_json_response(raw)
        return int(data.get("score", 10)), str(data.get("problems", ""))
    except Exception as e:
        safe = str(e).replace(GEMINI_API_KEY, "[REDACTED]")
        log.warning(f"Image rating skipped: {safe}")
        return 10, "rating unavailable"


def _generate_raw(prompt: str, path: str) -> bool:
    """Try each image provider in order until one gives a usable file."""
    for fn, name in [(gen_cloudflare, "Cloudflare"), (gen_ai_horde, "AI Horde"), (gen_pollinations, "Pollinations")]:
        if fn(prompt, path) and os.path.exists(path) and os.path.getsize(path) > 10_000:
            log.info(f"Image OK from {name}")
            return True
        if os.path.exists(path):
            os.remove(path)
    return False


def generate_image(prompt: str, path: str, scene_text: str = "") -> bool:
    """Generate -> (rate -> retry if weak) -> keep the best -> upscale and grade."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

    tries = max(1, min(MAX_IMAGE_TRIES, len(RETRY_NUDGES))) if (QUALITY_GATE and GEMINI_API_KEY) else 1
    best_score, best_path = -1, None

    for attempt in range(tries):
        tmp = f"{path}.try{attempt}.jpg"
        if not _generate_raw(prompt + RETRY_NUDGES[attempt], tmp):
            continue

        score, problems = rate_image(tmp, scene_text) if tries > 1 else (10, "")
        log.info(f"  attempt {attempt + 1}/{tries}: score {score}/10 {problems}")

        if score > best_score:
            if best_path and os.path.exists(best_path):
                os.remove(best_path)
            best_score, best_path = score, tmp
        else:
            os.remove(tmp)

        if score >= QUALITY_THRESHOLD:
            break

    if not best_path:
        return False

    os.replace(best_path, path)
    finalize_image(path)
    return True


def generate_all_images(scenes: list, output_dir: str, bible: dict | None = None,
                        channel_key: str = "past_shock") -> list:
    os.makedirs(output_dir, exist_ok=True)
    results = []

    for i, scene in enumerate(scenes):
        prompt = compose_image_prompt(scene, bible, channel_key)
        path   = os.path.join(output_dir, f"scene_{i+1:02d}.jpg")
        log.info(f"Image {i+1}/{len(scenes)} [{scene.get('shot', 'medium')}]...")

        if generate_image(prompt, path, scene.get("narration", "")):
            results.append((path, scene))
        else:
            log.warning(f"Skipping scene {i+1}: image generation failed")

        time.sleep(1)

    log.info(f"Images: {len(results)}/{len(scenes)}")
    return results


def ffmpeg(cmd: list, label="") -> bool:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            log.error(f"FFmpeg [{label}]:\n{r.stderr[-400:]}")
            return False
        return True
    except Exception as e:
        log.error(f"FFmpeg [{label}]: {e}")
        return False


def ken_burns(img: str, out: str, duration: float, direction: str) -> bool:
    w, h, fps = 1080, 1920, VIDEO_FPS
    frames    = int(duration * fps)
    zs        = ZOOM_SPEED
    effects   = {
        "zoom_in":   f"scale=2160:-1,zoompan=z='min(zoom+{zs},1.5)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}",
        "zoom_out":  f"scale=2160:-1,zoompan=z='if(lte(zoom,1.0),1.5,max(1.001,zoom-{zs}))':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}",
        "pan_left":  f"scale=2160:-1,zoompan=z=1.3:d={frames}:x='if(lte(on,1),0,x+1)':y='ih/2-(ih/zoom/2)':s={w}x{h}",
        "pan_right": f"scale=2160:-1,zoompan=z=1.3:d={frames}:x='if(gte(x+iw/zoom,iw),iw-iw/zoom,x+1)':y='ih/2-(ih/zoom/2)':s={w}x{h}",
    }
    return ffmpeg([
        "ffmpeg","-y","-loop","1","-i",img,
        "-vf", effects.get(direction, effects["zoom_in"]),
        "-t", str(duration), "-r", str(fps),
        "-c:v","libx264","-pix_fmt","yuv420p","-preset","fast", out
    ], f"kb_{direction}")


def make_srt(scenes: list, audio_dur: float, path: str):
    if not scenes:
        return

    scene_dur = audio_dur / len(scenes)

    def ft(seconds):
        ms = int(round(seconds * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    captions = []

    for i, scene in enumerate(scenes):
        words = scene.get("narration", "").strip().split()
        if not words:
            continue

        chunks = [
            words[j:j + 4]
            for j in range(0, len(words), 4)
        ]

        total_words = len(words)
        elapsed_words = 0

        for chunk in chunks:
            start = i * scene_dur + (elapsed_words / total_words) * scene_dur
            elapsed_words += len(chunk)
            end = i * scene_dur + (elapsed_words / total_words) * scene_dur

            captions.append((start, end, " ".join(chunk)))

    with open(path, "w", encoding="utf-8") as f:
        for number, (start, end, text) in enumerate(captions, 1):
            f.write(
                f"{number}\\n{ft(start)} --> {ft(end)}\\n{text}\\n\\n"
            )


def assemble_video(images: list, scenes: list, audio: str, output: str) -> bool:
    if not images:
        return False

    # Keep each successful image paired with its original scene.
    if isinstance(images[0], tuple):
        aligned_scenes = [scene for _, scene in images]
        images = [path for path, _ in images]
    else:
        aligned_scenes = scenes[:len(images)]

    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
    audio_dur  = get_audio_duration(audio)
    scene_dur  = audio_dur / len(images)
    directions = ["zoom_in","zoom_out","pan_left","pan_right"]

    with tempfile.TemporaryDirectory() as tmp:
        # 1. Ken Burns each image
        clips = []
        for i, img in enumerate(images):
            clip = os.path.join(tmp, f"clip_{i:02d}.mp4")
            if ken_burns(img, clip, scene_dur, directions[i % 4]):
                clips.append(clip)
            else:
                # Static fallback
                if ffmpeg(["ffmpeg","-y","-loop","1","-i",img,
                           "-t",str(scene_dur),
                           "-vf","scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
                           "-r",str(VIDEO_FPS),"-c:v","libx264","-pix_fmt","yuv420p",clip], f"static_{i}"):
                    clips.append(clip)

        if not clips:
            return False

        # 2. Concat
        list_file = os.path.join(tmp, "list.txt")
        with open(list_file,"w") as f:
            for c in clips: f.write(f"file '{c}'\n")
        concat = os.path.join(tmp, "concat.mp4")
        if not ffmpeg(["ffmpeg","-y","-f","concat","-safe","0",
                       "-i",list_file,"-c","copy",concat], "concat"):
            return False

        # 3. Mix narration with background music
        with_audio = os.path.join(tmp, "audio.mp4")
        music = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "assets", "music", "past_shock.mp3"
        )

        if os.path.isfile(music):
            audio_command = [
                "ffmpeg", "-y",
                "-i", concat,
                "-i", audio,
                "-stream_loop", "-1", "-i", music,
                "-filter_complex",
                "[1:a]volume=1.0[voice];"
                "[2:a]volume=0.12[music];"
                "[voice][music]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v",
                "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest", with_audio
            ]
            audio_label = "audio_with_music"
        else:
            log.warning("Background music missing. Using narration only.")
            audio_command = [
                "ffmpeg", "-y", "-i", concat, "-i", audio,
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-shortest", with_audio
            ]
            audio_label = "audio"

        if not ffmpeg(audio_command, audio_label):
            return False

        # 4. Burn subtitles
        srt = os.path.join(tmp, "subs.srt")
        make_srt(aligned_scenes, audio_dur, srt)

        success = ffmpeg([
            "ffmpeg","-y","-i",with_audio,
            "-vf",(f"subtitles={srt}:force_style='"
                   f"FontSize={SUBTITLE_FONT_SIZE},"
                   f"PrimaryColour=&H00FFFFFF,"
                   f"OutlineColour=&H00000000,"
                   f"BackColour=&H80000000,"
                   f"Outline=2,Shadow=1,Alignment=2,MarginV=80'"),
            "-c:a","copy","-c:v","libx264","-preset","fast","-crf","23", output
        ], "subtitles")

        if not success:
            shutil.copy(with_audio, output)  # save without subtitles as fallback

        log.info(f"✅ Video: {output}")
        return True


# ══════════════════════════════════════════════════════════════
#  YOUTUBE UPLOAD
# ══════════════════════════════════════════════════════════════

def get_youtube():
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    creds = None

    if os.path.exists(YOUTUBE_TOKEN_FILE):
        with open(YOUTUBE_TOKEN_FILE, "rb") as f:
            creds = pickle.load(f)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                YOUTUBE_CLIENT_SECRETS,
                YOUTUBE_SCOPES
            )
            creds = flow.run_local_server(
                port=0,
                open_browser=not os.path.exists("/system/bin")
            )

        with open(YOUTUBE_TOKEN_FILE, "wb") as f:
            pickle.dump(creds, f)

    return build("youtube", "v3", credentials=creds)


def upload_to_youtube(video_path: str, title: str, description: str,
                      tags: list, category_id: str) -> str | None:
    try:
        from googleapiclient.http import MediaFileUpload
        yt   = get_youtube()
        desc = f"{description}\n\n" + " ".join(f"#{t}" for t in tags[:10]) + "\n\n#Shorts"
        body = {
            "snippet": {"title": title[:100], "description": desc[:5000],
                        "tags": tags[:500], "categoryId": category_id},
            "status":  {"privacyStatus": "public", "selfDeclaredMadeForKids": False}
        }
        media   = MediaFileUpload(video_path, mimetype="video/mp4", resumable=True)
        request = yt.videos().insert(part="snippet,status", body=body, media_body=media)
        resp    = None
        while resp is None:
            _, resp = request.next_chunk()
        url = f"https://www.youtube.com/shorts/{resp['id']}"
        log.info(f"✅ Uploaded: {url}")
        return url
    except Exception as e:
        log.error(f"Upload failed: {e}")
        return None


# ══════════════════════════════════════════════════════════════
#  SCHEDULER
# ══════════════════════════════════════════════════════════════

SCHEDULE_FILE = "logs/schedule.json"

def wat_now() -> datetime:
    return datetime.now(pytz.timezone("Africa/Lagos"))

def load_sched() -> dict:
    if os.path.exists(SCHEDULE_FILE):
        with open(SCHEDULE_FILE) as f: return json.load(f)
    return {}

def save_sched(s: dict):
    with open(SCHEDULE_FILE,"w") as f: json.dump(s, f, indent=2)

def slot_used(channel_key: str, slot: str) -> bool:
    key = f"{channel_key}_{wat_now().strftime('%Y-%m-%d')}_{slot}"
    return load_sched().get(key, {}).get("used", False)

def mark_slot(channel_key: str, slot: str, title: str):
    s   = load_sched()
    key = f"{channel_key}_{wat_now().strftime('%Y-%m-%d')}_{slot}"
    s[key] = {"used": True, "title": title, "time": wat_now().isoformat()}
    save_sched(s)

def free_slots(channel_key: str) -> list:
    return [s for s in CHANNELS[channel_key]["posting_times"] if not slot_used(channel_key, s)]


# ══════════════════════════════════════════════════════════════
#  MASTER PIPELINE
# ══════════════════════════════════════════════════════════════

def run_pipeline(channel_key: str, dry_run: bool = False):
    ch    = CHANNELS[channel_key]
    name  = ch["name"]
    log.info(f"{'='*55}\n  PIPELINE — {name}\n{'='*55}")
    tg_start(name)

    made, uploaded = 0, 0
    slots = free_slots(channel_key)

    if not slots:
        log.info(f"No slots left today for {name}")
        return

    # STEP 1: Trends
    log.info("STEP 1 — Fetching trends")
    trends = get_trends(channel_key)

    # STEP 2: Score
    log.info("STEP 2 — Scoring topics")
    topics = select_top_topics(trends, channel_key)

    if dry_run:
        topics = topics[:1]
        slots = slots[:1]
        log.info("DRY RUN: Limited to one video. Upload disabled.")

    for i, topic_data in enumerate(topics):
        if i >= len(slots): break
        slot  = slots[i]
        topic = topic_data["topic"]
        log.info(f"\n─── Video {i+1} | Slot {slot} | {topic}")

        ts        = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe      = re.sub(r'[^\w\s-]','',topic)[:35].strip().replace(" ","_")
        vid_dir   = os.path.join(ch["output_dir"], f"{ts}_{safe}")
        audio_out = os.path.join(vid_dir, "voice.mp3")
        video_out = os.path.join(vid_dir, "final.mp4")
        img_dir   = os.path.join(vid_dir, "images")
        os.makedirs(vid_dir, exist_ok=True)

        try:
            # STEP 3: Hooks
            log.info("STEP 3 — Generating hooks")
            hooks = generate_hooks(topic, channel_key)
            hook  = hooks.get("best_hook_text", f"You won't believe: {topic}")

            # STEP 4: Script
            log.info("STEP 4 — Generating script")
            script = generate_script(topic, hook, channel_key)
            if not script: raise ValueError("Script failed")
            scenes    = script.get("scenes", [])
            narration = script.get("full_narration","")
            if not scenes: raise ValueError("No scenes")

            # STEP 5: SEO
            log.info("STEP 5 — Generating SEO")
            seo   = generate_seo(topic, narration, channel_key)
            title = seo.get("title", topic)
            desc  = seo.get("description","")
            tags  = seo.get("tags", ch["seo"]["default_tags"])

            # STEP 6: Voiceover
            log.info("STEP 6 — Generating voiceover")
            if not generate_voiceover(narration, channel_key, audio_out):
                raise ValueError("Voiceover failed")

            # STEP 7: Images
            log.info("STEP 7 — Generating images")
            images = generate_all_images(scenes, img_dir,
                                         bible=script.get("visual_bible"),
                                         channel_key=channel_key)
            if not images: raise ValueError("No images generated")

            # STEP 8: Assemble video
            log.info("STEP 8 — Assembling video")
            if not assemble_video(images, scenes, audio_out, video_out):
                raise ValueError("Video assembly failed")

            made += 1
            tg_created(name, title)

            # STEP 9: Upload
            if dry_run:
                log.info(f"DRY RUN: Upload skipped. Video saved: {video_out}")
            else:
                log.info("STEP 9 — Uploading to YouTube")
                url = upload_to_youtube(video_out, title, desc, tags, ch["seo"]["category_id"])
                if url:
                    uploaded += 1
                    mark_slot(channel_key, slot, title)
                    tg_uploaded(name, title, url)
                else:
                    tg_error(name, "Upload", f"Failed: {title}")

        except Exception as e:
            log.error(f"Pipeline error: {e}")
            tg_error(name, f"Video {i+1}", str(e))
            continue

    tg_summary(name, made, uploaded)
    tg_done(name)
    log.info(f"DONE — Created: {made} | Uploaded: {uploaded}")


# ══════════════════════════════════════════════════════════════
#  YOUTUBE AUTH SETUP (run with: python youtube_bot.py auth)
# ══════════════════════════════════════════════════════════════

def run_auth_setup():
    print("="*50)
    print("  YouTube Bot — One-Time Auth Setup")
    print("="*50)

    if not os.path.exists(YOUTUBE_CLIENT_SECRETS):
        print(f"\n❌ {YOUTUBE_CLIENT_SECRETS} not found!")
        print("Place your client_secrets.json in the same folder as this file.")
        return

    print("\n🌐 Opening browser for Google login...")
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(
        YOUTUBE_CLIENT_SECRETS,
        YOUTUBE_SCOPES
    )
    creds = flow.run_local_server(
        port=0,
        open_browser=not os.path.exists("/system/bin")
    )

    with open(YOUTUBE_TOKEN_FILE, "wb") as f:
        pickle.dump(creds, f)

    print(f"\n✅ Auth complete! Token saved to: {YOUTUBE_TOKEN_FILE}")
    print("Upload this token.json file to your Oracle Cloud server.")


# ══════════════════════════════════════════════════════════════
#  MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":

    # Run auth setup if requested
    if len(sys.argv) > 1 and sys.argv[1] == "auth":
        run_auth_setup()
        sys.exit(0)

    log.info("╔══════════════════════════════════════╗")
    log.info("║   YouTube Automation Bot — STARTED   ║")
    log.info("║   Past Shock                          ║")
    log.info("╚══════════════════════════════════════╝")
    tg("🤖 <b>YouTube Bot Started</b>\n📺 Past Shock\n⏰ Waiting for scheduled times...")

    # Schedule Past Shock — 4 videos/day (WAT)
    for t in CHANNELS["past_shock"]["posting_times"]:
        schedule.every().day.at(t).do(run_pipeline, channel_key="past_shock")
        log.info(f"Scheduled Past Shock at {t} WAT")

    log.info("Scheduler running. Ctrl+C to stop.")
    while True:
        schedule.run_pending()
        time.sleep(30)
