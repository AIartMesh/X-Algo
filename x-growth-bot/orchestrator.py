import asyncio
import os
import re
import time
from pathlib import Path

from google import genai
from google.genai import types
from openai import AsyncOpenAI

REFS_DIR = Path("refs")
SKILLS_DIR = Path("skills")

BANNED_PHRASES = [
    "delve", "tapestry", "testament", "game-changer", "game changer",
    "revolutionize", "elevate", "unlock", "supercharge", "unleash",
    "brutal truth", "harsh reality", "unpopular opinion:", "hot take:",
    "let's dive in", "here's the thing", "in today's fast-paced world",
    "at the end of the day", "it's worth noting", "needless to say",
    "bookmark this", "save this", "repost if", "what do you think?",
    "let me know below", "drop a",
]

NOT_X_BUT_Y_RE = re.compile(r"\bit(?:'s| is) not (?:just )?[^.?!\n]{2,50}[—,-]\s*(?:it(?:'s| is)|but)\b", re.I)
HASHTAG_RE = re.compile(r"(?<!\w)#\w+")
URL_RE = re.compile(r"https?://\S+", re.I)
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def append_voice_example(example: str) -> None:
    vb_path = REFS_DIR / "voice-bible.md"
    existing = read_text(vb_path)
    clean = example.strip().replace("\n", " ")
    updated = f'{existing}\n- "{clean}"\n'
    vb_path.write_text(updated, encoding="utf-8")


def lint_drafts(text: str) -> list[str]:
    """Deterministic Python linter that catches AI clichés & X reach killers."""
    issues: list[str] = []
    lower = text.lower()

    for phrase in BANNED_PHRASES:
        if phrase in lower:
            issues.append(f"Contains banned AI phrase: '{phrase}'")

    if NOT_X_BUT_Y_RE.search(text):
        issues.append("Uses AI 'It's not X, it's Y' contrast template")

    if HASHTAG_RE.search(text):
        issues.append("Contains hashtags (#) — remove all hashtags")

    if URL_RE.search(text):
        issues.append("Contains external URL — never put links in main post")

    # Check per-draft em-dash and emoji count
    drafts = re.split(r"DRAFT\s+\d+:|REPLY\s+\d+:", text)
    for idx, chunk in enumerate(drafts[1:], start=1):
        if chunk.count("—") > 1:
            issues.append(f"Item {idx} has {chunk.count('—')} em-dashes (max 1)")
        if len(EMOJI_RE.findall(chunk)) > 2:
            issues.append(f"Item {idx} has too many emojis (prefer 0-1)")

    return issues


class SkillOrchestrator:
    def __init__(self) -> None:
        self.gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()
        self.gemini_fast = os.getenv("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite").strip()
        self.client = genai.Client(api_key=self.gemini_key) if self.gemini_key else None

        self.fb_key = os.getenv("FALLBACK_API_KEY", "").strip()
        self.fb_url = os.getenv("FALLBACK_BASE_URL", "").strip()
        self.fb_model = os.getenv("FALLBACK_MODEL", "").strip()
        self.fallback = (
            AsyncOpenAI(api_key=self.fb_key, base_url=self.fb_url)
            if self.fb_key and self.fb_url
            else None
        )

    def _call_gemini_sync(
        self,
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        media_path: str | None = None,
        media_mime: str | None = None,
        temperature: float = 0.7,
    ) -> str:
        if not self.client:
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        uploaded_file = None
        contents: list = []

        try:
            if media_path and media_mime:
                if media_mime.startswith("video/"):
                    uploaded_file = self.client.files.upload(file=media_path)
                    # Wait for video processing to finish before calling generate_content
                    deadline = time.time() + 90
                    while getattr(uploaded_file.state, "name", "") == "PROCESSING":
                        if time.time() > deadline:
                            raise TimeoutError("Timed out waiting for Gemini video processing.")
                        time.sleep(2)
                        uploaded_file = self.client.files.get(name=uploaded_file.name)
                    if getattr(uploaded_file.state, "name", "") == "FAILED":
                        raise RuntimeError("Gemini failed to process the uploaded video.")
                    contents.append(uploaded_file)
                else:
                    data = Path(media_path).read_bytes()
                    contents.append(types.Part.from_bytes(data=data, mime_type=media_mime))

            contents.append(user_prompt)

            resp = self.client.models.generate_content(
                model=model_id,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=temperature,
                ),
            )
            return (resp.text or "").strip()
        finally:
            if uploaded_file is not None:
                try:
                    self.client.files.delete(name=uploaded_file.name)
                except Exception:
                    pass

    async def call_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        media_path: str | None = None,
        media_mime: str | None = None,
        temperature: float = 0.7,
        use_fast: bool = False,
    ) -> str:
        primary_model = self.gemini_fast if use_fast else self.gemini_model
        try:
            return await asyncio.to_thread(
                self._call_gemini_sync,
                primary_model,
                system_prompt,
                user_prompt,
                media_path,
                media_mime,
                temperature,
            )
        except Exception as primary_err:
            # Try secondary Gemini model first (supports media too)
            alt_model = self.gemini_model if use_fast else self.gemini_fast
            try:
                return await asyncio.to_thread(
                    self._call_gemini_sync,
                    alt_model,
                    system_prompt,
                    user_prompt,
                    media_path,
                    media_mime,
                    temperature,
                )
            except Exception:
                # Text-only fallback to Groq / OpenRouter if configured
                if self.fallback and not media_path:
                    resp = await self.fallback.chat.completions.create(
                        model=self.fb_model,
                        temperature=temperature,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    )
                    return (resp.choices[0].message.content or "").strip()
                raise primary_err

    async def run_post_pipeline(
        self,
        idea_text: str,
        media_path: str | None = None,
        media_mime: str | None = None,
    ) -> str:
        algo_rules = read_text(REFS_DIR / "x-algo-rules.md")
        voice_bible = read_text(REFS_DIR / "voice-bible.md")
        banned = read_text(REFS_DIR / "banned-patterns.md")

        # Stage 1: Media Deconstructor (if photo or short video attached)
        media_json = "No media attached (text-only post)."
        if media_path and media_mime:
            skill_1 = read_text(SKILLS_DIR / "01_media_deconstructor.md")
            media_json = await self.call_llm(
                system_prompt=skill_1,
                user_prompt=f"Analyze this media thoroughly. User note: {idea_text or 'None'}",
                media_path=media_path,
                media_mime=media_mime,
                temperature=0.2,
                use_fast=False,
            )

        # Stage 2: Algo Strategist
        skill_2 = read_text(SKILLS_DIR / "02_algo_strategist.md")
        angles = await self.call_llm(
            system_prompt=f"{skill_2}\n\n---\n{algo_rules}",
            user_prompt=f"USER IDEA / TOPIC:\n{idea_text or 'Derive best angles directly from the media.'}\n\nMEDIA ANALYSIS:\n{media_json}",
            temperature=0.6,
            use_fast=True,
        )

        # Stage 3: Human Voice Writer
        skill_3 = read_text(SKILLS_DIR / "03_human_writer.md")
        raw_drafts = await self.call_llm(
            system_prompt=f"{skill_3}\n\n---\n{voice_bible}",
            user_prompt=f"STRATEGIC ANGLES:\n{angles}\n\nMEDIA ANALYSIS:\n{media_json}",
            temperature=0.85,
            use_fast=False,
        )

        # Deterministic Python Anti-AI Linter -> Stage 4: Anti-AI Humanizer
        violations = lint_drafts(raw_drafts)
        violation_text = "\n".join(f"- {v}" for v in violations) if violations else "None flagged by regex, still tighten cadence and remove any subtle AI polish."
        skill_4 = read_text(SKILLS_DIR / "04_anti_ai_humanizer.md")
        human_drafts = await self.call_llm(
            system_prompt=f"{skill_4}\n\n---\n{banned}\n\n---\n{voice_bible}",
            user_prompt=f"RAW DRAFTS:\n{raw_drafts}\n\nAUTOMATED LINTER VIOLATIONS:\n{violation_text}",
            temperature=0.7,
            use_fast=False,
        )

        # Stage 5: Phoenix Critic & Gatekeeper
        skill_5 = read_text(SKILLS_DIR / "05_phoenix_critic.md")
        critique = await self.call_llm(
            system_prompt=f"{skill_5}\n\n---\n{algo_rules}",
            user_prompt=f"CLEANED DRAFTS:\n{human_drafts}\n\nMEDIA ANALYSIS:\n{media_json}",
            temperature=0.3,
            use_fast=True,
        )

        return f"=== HUMANIZED DRAFTS ===\n{human_drafts}\n\n=== PHOENIX CRITIC ===\n{critique}"

    async def run_reply_pipeline(
        self,
        post_text: str,
        media_path: str | None = None,
        media_mime: str | None = None,
    ) -> str:
        voice_bible = read_text(REFS_DIR / "voice-bible.md")
        banned = read_text(REFS_DIR / "banned-patterns.md")

        media_json = ""
        if media_path and media_mime:
            skill_1 = read_text(SKILLS_DIR / "01_media_deconstructor.md")
            media_json = await self.call_llm(
                system_prompt=skill_1,
                user_prompt=f"Extract text and visual details from this X post screenshot/clip. Extra note: {post_text or 'None'}",
                media_path=media_path,
                media_mime=media_mime,
                temperature=0.2,
                use_fast=False,
            )

        skill_6 = read_text(SKILLS_DIR / "06_reply_sniper.md")
        replies = await self.call_llm(
            system_prompt=f"{skill_6}\n\n---\n{voice_bible}\n\n---\n{banned}",
            user_prompt=f"ORIGINAL POST:\n{post_text}\n\nVISUAL CONTEXT:\n{media_json or 'None'}",
            temperature=0.8,
            use_fast=False,
        )

        violations = lint_drafts(replies)
        if violations:
            skill_4 = read_text(SKILLS_DIR / "04_anti_ai_humanizer.md")
            replies = await self.call_llm(
                system_prompt=f"{skill_4}\n\n---\n{banned}\n\n---\n{voice_bible}",
                user_prompt=f"RAW REPLIES (keep REPLY 1/2/3 format and under 180 chars each):\n{replies}\n\nVIOLATIONS TO FIX:\n" + "\n".join(violations),
                temperature=0.6,
                use_fast=True,
            )

        return replies
