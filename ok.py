import os
import io
import sqlite3
import asyncio
import logging
from datetime import datetime

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

from openmoderate import Moderator


# ==========================================
# CONFIGURATION
# ==========================================

BOT_TOKEN = "9123947030:AAHb3D4YvM0VTEvrQo6Ui5DuePN56k2mho0"

OWNER_ID = 8905257741

# Auto delete threshold
CONFIDENCE_LIMIT = 0.93

DB_NAME = "guard_database.db"


# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

logger = logging.getLogger(__name__)


# ==========================================
# DATABASE
# ==========================================

def init_database():

    conn = sqlite3.connect(DB_NAME)

    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS channels (
            chat_id INTEGER PRIMARY KEY,
            title TEXT,
            username TEXT,
            added_at TEXT
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            category TEXT,
            confidence REAL,
            message_id INTEGER,
            action TEXT,
            created_at TEXT
        )
    """)

    conn.commit()
    conn.close()


def register_channel(chat):

    conn = sqlite3.connect(DB_NAME)

    conn.execute("""
        INSERT OR REPLACE INTO channels
        (chat_id, title, username, added_at)
        VALUES (?, ?, ?, ?)
    """, (
        chat.id,
        chat.title or "Unknown",
        chat.username,
        datetime.now().isoformat()
    ))

    conn.commit()
    conn.close()


def save_log(chat_id, category, confidence, message_id, action):

    conn = sqlite3.connect(DB_NAME)

    conn.execute("""
        INSERT INTO logs
        (chat_id, category, confidence, message_id, action, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        chat_id,
        category,
        confidence,
        message_id,
        action,
        datetime.now().isoformat()
    ))

    conn.commit()
    conn.close()


# ==========================================
# AI ENGINE
# ==========================================

moderator = None


def get_ai():

    global moderator

    if moderator is None:

        logger.info("Loading AI Model...")

        moderator = Moderator()

        logger.info("AI Model Loaded Successfully")

    return moderator


def analyze_image(image_data):

    ai = get_ai()

    result = ai.analyze(image_data)

    violations = []

    for item in result.violations:

        category = item.name.lower()
        confidence = float(item.confidence)

        # Only selected categories
        if category in ("drugs", "weapons"):

            violations.append({
                "category": category,
                "confidence": confidence
            })

    return violations


# ==========================================
# OWNER NOTIFICATION
# ==========================================

async def send_alert(context, text):

    try:

        await context.bot.send_message(
            chat_id=OWNER_ID,
            text=text
        )

    except Exception as error:

        logger.error(f"Alert Error: {error}")


# ==========================================
# PHOTO MODERATION
# ==========================================

async def scan_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = update.effective_message

    if not message:
        return

    chat = message.chat

    # Only channel posts
    if chat.type != "channel":
        return

    register_channel(chat)

    if not message.photo:
        return

    try:

        # Get highest resolution photo
        photo = message.photo[-1]

        telegram_file = await context.bot.get_file(photo.file_id)

        image_data = await telegram_file.download_as_bytearray()

        # Run AI without blocking Telegram event loop
        violations = await asyncio.to_thread(
            analyze_image,
            bytes(image_data)
        )

        for violation in violations:

            category = violation["category"]
            confidence = violation["confidence"]

            logger.info(
                f"Detected {category}: {confidence}"
            )

            # High confidence only
            if confidence < CONFIDENCE_LIMIT:
                continue

            try:

                await context.bot.delete_message(
                    chat_id=chat.id,
                    message_id=message.message_id
                )

                save_log(
                    chat.id,
                    category,
                    confidence,
                    message.message_id,
                    "DELETED"
                )

                await send_alert(
                    context,
                    "🚨 AI SECURITY ALERT\n\n"
                    f"Channel: {chat.title}\n"
                    f"Channel ID: {chat.id}\n"
                    f"Category: {category.upper()}\n"
                    f"Confidence: {confidence:.2%}\n"
                    f"Message ID: {message.message_id}\n\n"
                    "Action: Photo Deleted"
                )

                return

            except Exception as error:

                save_log(
                    chat.id,
                    category,
                    confidence,
                    message.message_id,
                    "DELETE_FAILED"
                )

                await send_alert(
                    context,
                    "⚠️ SECURITY WARNING\n\n"
                    f"Channel: {chat.title}\n"
                    f"Category: {category}\n"
                    f"Error: {error}"
                )

    except Exception as error:

        logger.exception("Photo scanning failed")

        await send_alert(
            context,
            f"⚠️ AI SCANNER ERROR\n\n{error}"
        )


# ==========================================
# START COMMAND
# ==========================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user

    if user.id == OWNER_ID:

        await update.message.reply_text(
            "🛡️ PIYUSH AI GUARD\n\n"
            "AI Security System is Online!\n\n"
            "Available Commands:\n\n"
            "/channels - Registered Channels\n"
            "/stats - Security Statistics\n"
            "/status - Bot Status\n"
            "/myid - Your Telegram ID\n\n"
            "Add this bot as Channel Admin with "
            "Delete Messages permission."
        )

    else:

        await update.message.reply_text(
            "🛡️ PIYUSH AI GUARD\n\n"
            "Channel Security System is Active."
        )


# ==========================================
# CHANNEL LIST
# ==========================================

async def channels(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id != OWNER_ID:
        return

    conn = sqlite3.connect(DB_NAME)

    rows = conn.execute(
        "SELECT chat_id, title FROM channels"
    ).fetchall()

    conn.close()

    if not rows:

        await update.message.reply_text(
            "No channels registered yet."
        )

        return

    text = "🛡️ REGISTERED CHANNELS\n\n"

    for index, row in enumerate(rows, 1):

        text += (
            f"{index}. {row[1]}\n"
            f"ID: {row[0]}\n\n"
        )

    await update.message.reply_text(text)


# ==========================================
# STATISTICS
# ==========================================

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id != OWNER_ID:
        return

    conn = sqlite3.connect(DB_NAME)

    channel_count = conn.execute(
        "SELECT COUNT(*) FROM channels"
    ).fetchone()[0]

    deleted_count = conn.execute(
        "SELECT COUNT(*) FROM logs WHERE action='DELETED'"
    ).fetchone()[0]

    failed_count = conn.execute(
        "SELECT COUNT(*) FROM logs WHERE action='DELETE_FAILED'"
    ).fetchone()[0]

    conn.close()

    await update.message.reply_text(
        "📊 SECURITY STATISTICS\n\n"
        f"Protected Channels: {channel_count}\n"
        f"Deleted Photos: {deleted_count}\n"
        f"Failed Deletions: {failed_count}\n"
    )


# ==========================================
# BOT STATUS
# ==========================================

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id != OWNER_ID:
        return

    await update.message.reply_text(
        "🟢 PIYUSH AI GUARD\n\n"
        "Telegram Bot: Online\n"
        "AI Engine: Loaded on first scan\n"
        "Database: Active\n"
        "Photo Scanner: Enabled\n"
        "Drug Detection: Enabled\n"
        "Weapon Detection: Enabled\n"
    )


# ==========================================
# MY TELEGRAM ID
# ==========================================

async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        f"Your Telegram ID: {update.effective_user.id}"
    )


# ==========================================
# ERROR HANDLER
# ==========================================

async def error_handler(update, context):

    logger.error(
        "Telegram Error",
        exc_info=context.error
    )


# ==========================================
# MAIN
# ==========================================

def main():

    if BOT_TOKEN == "PASTE_YOUR_BOT_TOKEN_HERE":

        print("Please add your Telegram Bot Token!")

        return

    init_database()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .concurrent_updates(1)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("channels", channels)
    )

    application.add_handler(
        CommandHandler("stats", stats)
    )

    application.add_handler(
        CommandHandler("status", status)
    )

    application.add_handler(
        CommandHandler("myid", myid)
    )

    # Channel photo scanner
    application.add_handler(
        MessageHandler(
            filters.ChatType.CHANNEL & filters.PHOTO,
            scan_photo
        )
    )

    application.add_error_handler(error_handler)

    print("PIYUSH AI GUARD STARTED!")

    application.run_polling(
        allowed_updates=[
            "message",
            "channel_post",
            "edited_channel_post"
        ]
    )


if __name__ == "__main__":
    main()
