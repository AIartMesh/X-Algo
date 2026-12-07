import logging
import os
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import db
import radar
from orchestrator import SkillOrchestrator, append_voice_example

load_dotenv()
logging.basicConfig(format="%(asctime)s [%(levelname)s] %(name)s: %(message)s", level=logging.INFO)
logger = logging.getLogger("x-growth-bot")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_USER_ID = int(os.getenv("ALLOWED_USER_ID", "0") or 0)
XFLUX_API_KEY = os.getenv("XFLUX_API_KEY", "").strip()
AUTO_SCAN_HOURS = int(os.getenv("AUTO_SCAN_HOURS", "6") or 6)
DAILY_BACKUP_HOURS = int(os.getenv("DAILY_BACKUP_HOURS", "24") or 24)

orchestrator = SkillOrchestrator()
X_URL_RE = re.compile(r"https?://(?:x\.com|twitter\.com)/\S+", re.I)


def authorized(update: Update) -> bool:
    if not ALLOWED_USER_ID:
        return False
    user = update.effective_user
    return bool(user and user.id == ALLOWED_USER_ID)


async def send_long(update: Update, text: str) -> None:
    for i in range(0, len(text), 3900):
        await update.message.reply_text(text[i : i + 3900])


async def cmd_myid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else "unknown"
    await update.message.reply_text(
        f"Your Telegram User ID: {uid}\n"
        f"Paste this into ALLOWED_USER_ID inside .env and restart the server."
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        await update.message.reply_text("Locked bot. If you are the owner, run /myid and set ALLOWED_USER_ID in .env.")
        return
    await update.message.reply_text(
        "X Growth System Online.\n\n"
        "NICHE & RADAR:\n"
        "/seed_niches — Load 5 starter English niches\n"
        "/niches — View tracked niches\n"
        "/add_niche name | x_query | sub1,sub2 — Add/update niche\n"
        "/remove_niche name — Delete niche\n"
        "/scan — Run Stage 0 viral & trend scan now\n"
        "/niche_report — Ranked niche scorecard + CSV export\n\n"
        "WRITING & REPLIES:\n"
        "/post <idea> — Run 5-stage human post pipeline\n"
        "Send any Photo or Short Video — Auto-deconstructs media & writes 3 posts\n"
        "/reply <X URL or text> — Write 3 human replies (or send screenshot with caption /reply)\n\n"
        "LEARNING & SAFETY:\n"
        "/save_voice <post> — Add a winning post to voice-bible.md\n"
        "/log <niche> <views> <replies> <quotes> <follows> — Log live test metrics\n"
        "/backup — Download SQLite DB + refs ZIP right now"
    )


async def cmd_seed_niches(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    count = db.seed_default_niches()
    await update.message.reply_text(f"Seeded {count} starter English niches. Run /niches to inspect or /scan to start gathering data.")


async def cmd_niches(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    items = db.list_niches()
    if not items:
        await update.message.reply_text("No niches yet. Run /seed_niches or /add_niche.")
        return
    msg = "\n\n".join(f"• {n['name']}\n  X: {n['x_query']}\n  Reddit: {n['subreddits']}" for n in items)
    await send_long(update, msg)


async def cmd_add_niche(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 2:
        await update.message.reply_text("Usage:\n/add_niche finance | (\"personal finance\" OR \"investing\") min_faves:400 lang:en | personalfinance,investing")
        return
    name = parts[0]
    x_query = parts[1]
    subs = parts[2] if len(parts) >= 3 else ""
    db.add_niche(name, x_query, subs)
    await update.message.reply_text(f"Saved niche '{name.lower()}'.")


async def cmd_remove_niche(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    if not context.args:
        await update.message.reply_text("Usage: /remove_niche <name>")
        return
    ok = db.remove_niche(context.args[0])
    await update.message.reply_text("Removed." if ok else "Niche not found.")


async def cmd_scan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    await update.message.reply_text("Running Stage 0 Opportunity & Trend Radar...")
    report, _ = await radar.run_full_scan(XFLUX_API_KEY)
    await send_long(update, report)


async def cmd_niche_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    report = db.build_niche_report()
    await send_long(update, report)
    csv_path = db.export_viral_csv()
    if csv_path and csv_path.exists():
        with open(csv_path, "rb") as f:
            await update.message.reply_document(document=f, filename="viral_posts_export.csv")


async def cmd_post(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    idea = " ".join(context.args).strip()
    if not idea:
        await update.message.reply_text("Usage: /post <your idea, topic, or rough draft>\nOr simply send an image/short video directly.")
        return
    await update.message.reply_text("Running 5-stage X pipeline (Strategist -> Writer -> Linter -> Humanizer -> Phoenix Critic)...")
    try:
        result = await orchestrator.run_post_pipeline(idea)
        db.save_generation("post", idea, result)
        await send_long(update, result)
    except Exception as e:
        logger.exception("Post pipeline error")
        await update.message.reply_text(f"Error running pipeline: {e}")


async def cmd_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    raw = " ".join(context.args).strip()
    if not raw:
        await update.message.reply_text("Usage: /reply <X post URL or pasted text>\nOr send a screenshot/clip with caption /reply.")
        return

    await update.message.reply_text("Drafting 3 human reply options...")
    post_text = raw
    url_match = X_URL_RE.search(raw)
    if url_match:
        try:
            fetched = await radar.fetch_x_oembed(url_match.group(0))
            post_text = f"{fetched}\n\nExtra context: {raw}"
        except Exception:
            pass

    try:
        result = await orchestrator.run_reply_pipeline(post_text)
        db.save_generation("reply", post_text, result)
        await send_long(update, result)
    except Exception as e:
        logger.exception("Reply pipeline error")
        await update.message.reply_text(f"Error generating replies: {e}")


async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    msg = update.message
    caption = (msg.caption or "").strip()

    tg_file = None
    mime = None
    suffix = ".bin"

    if msg.photo:
        tg_file = await msg.photo[-1].get_file()
        mime = "image/jpeg"
        suffix = ".jpg"
    elif msg.video:
        if msg.video.file_size and msg.video.file_size > 19 * 1024 * 1024:
            await msg.reply_text("Clip is over 19 MB (Telegram bot download cap is 20 MB). Trim/compress it slightly and resend.")
            return
        tg_file = await msg.video.get_file()
        mime = msg.video.mime_type or "video/mp4"
        suffix = ".mp4"
    elif msg.animation:
        tg_file = await msg.animation.get_file()
        mime = msg.animation.mime_type or "video/mp4"
        suffix = ".mp4"
    else:
        return

    is_reply_mode = caption.lower().startswith("/reply")
    clean_note = caption[6:].strip() if is_reply_mode else caption

    await msg.reply_text(
        "Reading media & drafting 3 human replies..."
        if is_reply_mode
        else "Watching/inspecting media & running full 5-stage X pipeline..."
    )

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name
        await tg_file.download_to_drive(custom_path=tmp_path)

        if is_reply_mode:
            result = await orchestrator.run_reply_pipeline(clean_note, media_path=tmp_path, media_mime=mime)
            db.save_generation("media_reply", clean_note or mime, result)
        else:
            result = await orchestrator.run_post_pipeline(clean_note, media_path=tmp_path, media_mime=mime)
            db.save_generation("media_post", clean_note or mime, result)

        await send_long(update, result)
    except Exception as e:
        logger.exception("Media pipeline error")
        await msg.reply_text(f"Media pipeline error: {e}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


async def cmd_save_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    sample = " ".join(context.args).strip()
    if not sample:
        await update.message.reply_text("Usage: /save_voice <paste a human post you want the bot to learn from>")
        return
    append_voice_example(sample)
    await update.message.reply_text("Added to refs/voice-bible.md. Future drafts will reflect this cadence immediately.")


async def cmd_log(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    if len(context.args) < 5:
        await update.message.reply_text("Usage: /log <niche> <views> <replies> <quotes> <follows> [optional notes]")
        return
    try:
        niche = context.args[0]
        views, replies, quotes, follows = map(int, context.args[1:5])
        notes = " ".join(context.args[5:])
        db.log_live_result(niche, views, replies, quotes, follows, notes)
        await update.message.reply_text(f"Logged live result for '{niche}'. Check /niche_report anytime.")
    except ValueError:
        await update.message.reply_text("Views, replies, quotes, and follows must be numbers.")


def create_backup_zip() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    zip_path = db.DATA_DIR / f"backup_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        if db.DB_PATH.exists():
            zf.write(db.DB_PATH, arcname="data/x_growth.db")
        for folder in (Path("refs"), Path("skills")):
            if folder.exists():
                for file in folder.glob("*.md"):
                    zf.write(file, arcname=str(file))
    return zip_path


async def cmd_backup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    zp = create_backup_zip()
    try:
        with open(zp, "rb") as f:
            await update.message.reply_document(document=f, filename=zp.name, caption="X Growth Bot backup (DB + refs + skills)")
    finally:
        if zp.exists():
            zp.unlink()


async def scheduled_scan_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not ALLOWED_USER_ID:
        return
    try:
        report, count = await radar.run_full_scan(XFLUX_API_KEY)
        if count > 0:
            await context.bot.send_message(chat_id=ALLOWED_USER_ID, text=report[:3900])
    except Exception:
        logger.exception("Scheduled radar scan failed")


async def scheduled_backup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not ALLOWED_USER_ID:
        return
    zp = create_backup_zip()
    try:
        with open(zp, "rb") as f:
            await context.bot.send_document(
                chat_id=ALLOWED_USER_ID,
                document=f,
                filename=zp.name,
                caption="Daily auto-backup (reminder: renew HidenCloud free server weekly!).",
            )
    except Exception:
        logger.exception("Scheduled backup failed")
    finally:
        if zp.exists():
            zp.unlink()


def main() -> None:
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN in .env")
    db.init_db()

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("myid", cmd_myid))
    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("seed_niches", cmd_seed_niches))
    app.add_handler(CommandHandler("niches", cmd_niches))
    app.add_handler(CommandHandler("add_niche", cmd_add_niche))
    app.add_handler(CommandHandler("remove_niche", cmd_remove_niche))
    app.add_handler(CommandHandler("scan", cmd_scan))
    app.add_handler(CommandHandler("niche_report", cmd_niche_report))
    app.add_handler(CommandHandler("post", cmd_post))
    app.add_handler(CommandHandler("reply", cmd_reply))
    app.add_handler(CommandHandler("save_voice", cmd_save_voice))
    app.add_handler(CommandHandler("log", cmd_log))
    app.add_handler(CommandHandler("backup", cmd_backup))
    app.add_handler(MessageHandler(filters.PHOTO | filters.VIDEO | filters.ANIMATION, handle_media))

    if app.job_queue:
        app.job_queue.run_repeating(scheduled_scan_job, interval=AUTO_SCAN_HOURS * 3600, first=300)
        app.job_queue.run_repeating(scheduled_backup_job, interval=DAILY_BACKUP_HOURS * 3600, first=3600)

    logger.info("Starting X Growth Bot...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
