import os
import io
import logging
import sqlite3
import threading
import asyncio

from flask import Flask
from PIL import Image
import numpy as np
import onnxruntime as ort

from huggingface_hub import hf_hub_download
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

# ================= CONFIG =================

BOT_TOKEN = "9123947030:AAHb3D4YvM0VTEvrQo6Ui5DuePN56k2mho0"
OWNER_ID = 8905257741

THRESHOLD = 0.97

MODEL_REPO = "OwenElliott/image-safety-classifier-xs"
MODEL_FILE = "image-safety-classifier-xs.onnx"

DB_FILE = "guard.db"

# ==========================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

app = Flask(__name__)

bot_application = None
model = None

LABELS = ["NSFL", "NSFW", "SFW"]


# ================= DATABASE =================

def database():
    conn = sqlite3.connect(DB_FILE)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS channels (
            chat_id INTEGER PRIMARY KEY,
            title TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            category TEXT,
            confidence REAL,
            action TEXT
        )
    """)

    conn.commit()
    return conn


def save_channel(chat_id, title):
    conn = database()

    conn.execute(
        "INSERT OR REPLACE INTO channels VALUES (?, ?)",
        (chat_id, title)
    )

    conn.commit()
    conn.close()


def save_log(chat_id, category, confidence, action):
    conn = database()

    conn.execute(
        """
        INSERT INTO logs
        (chat_id, category, confidence, action)
        VALUES (?, ?, ?, ?)
        """,
        (chat_id, category, confidence, action)
    )

    conn.commit()
    conn.close()


# ================= AI MODEL =================

def load_model():
    global model

    logger.info("Downloading lightweight AI model...")

    model_path = hf_hub_download(
        repo_id=MODEL_REPO,
        filename=MODEL_FILE
    )

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1

    model = ort.InferenceSession(
        model_path,
        sess_options=options,
        providers=["CPUExecutionProvider"]
    )

    logger.info("AI Model Loaded Successfully")


def analyze_image(image_bytes):

    image = Image.open(
        io.BytesIO(image_bytes)
    ).convert("RGB")

    image = image.resize(
        (224, 224),
        Image.Resampling.BILINEAR
    )

    pixels = np.asarray(
        image,
        dtype=np.float32
    ).transpose(2, 0, 1)[None, ...]

    predictions = model.run(
        None,
        {"image": pixels}
    )[0][0]

    index = int(np.argmax(predictions))

    return (
        LABELS[index],
        float(predictions[index])
    )


# ================= COMMANDS =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id != OWNER_ID:
        return

    await update.message.reply_text(
        "🛡️ PIYUSH AI GUARD\n\n"
        "AI protection bot is running!\n\n"
        "/status - Bot status\n"
        "/channels - Protected channels\n"
        "/stats - Moderation statistics\n"
        "/myid - Your Telegram ID"
    )


async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        f"Your ID: {update.effective_user.id}"
    )


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id != OWNER_ID:
        return

    await update.message.reply_text(
        "🟢 Bot: Online\n"
        "🟢 AI: Loaded\n"
        "🟢 Database: Connected\n"
        "🟢 Web Server: Running"
    )


async def channels(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id != OWNER_ID:
        return

    conn = database()

    rows = conn.execute(
        "SELECT chat_id, title FROM channels"
    ).fetchall()

    conn.close()

    if not rows:
        await update.message.reply_text(
            "No channels registered yet."
        )
        return

    message = "🛡️ PROTECTED CHANNELS\n\n"

    for chat_id, title in rows:
        message += f"• {title}\nID: {chat_id}\n\n"

    await update.message.reply_text(message)


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if update.effective_user.id != OWNER_ID:
        return

    conn = database()

    total = conn.execute(
        "SELECT COUNT(*) FROM logs"
    ).fetchone()[0]

    deleted = conn.execute(
        "SELECT COUNT(*) FROM logs WHERE action='DELETED'"
    ).fetchone()[0]

    conn.close()

    await update.message.reply_text(
        f"📊 PIYUSH AI GUARD STATS\n\n"
        f"Total detections: {total}\n"
        f"Deleted images: {deleted}"
    )


# ================= IMAGE MODERATION =================

async def moderate_image(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.channel_post

    if not message or not message.photo:
        return

    chat = message.chat

    save_channel(
        chat.id,
        chat.title or "Unknown Channel"
    )

    try:

        photo = message.photo[-1]

        telegram_file = await context.bot.get_file(
            photo.file_id
        )

        image_bytes = await telegram_file.download_as_bytearray()

        category, confidence = await asyncio.to_thread(
            analyze_image,
            bytes(image_bytes)
        )

        logger.info(
            "AI Result: %s %.4f",
            category,
            confidence
        )

        if category == "SFW":
            return

        if confidence < THRESHOLD:
            return

        action = "REVIEW"

        try:

            await context.bot.delete_message(
                chat_id=chat.id,
                message_id=message.message_id
            )

            action = "DELETED"

        except Exception as error:

            logger.error(
                "Delete failed: %s",
                error
            )

        save_log(
            chat.id,
            category,
            confidence,
            action
        )

        alert = (
            "🚨 PIYUSH AI GUARD ALERT\n\n"
            f"Channel: {chat.title}\n"
            f"Category: {category}\n"
            f"Confidence: {confidence:.2%}\n"
            f"Action: {action}\n"
            f"Message ID: {message.message_id}\n\n"
            "Image was not saved."
        )

        await context.bot.send_message(
            chat_id=OWNER_ID,
            text=alert
        )

    except Exception:

        logger.exception(
            "Image moderation failed"
        )


# ================= WEB SERVER =================

@app.route("/")
def home():

    return "PIYUSH AI GUARD IS RUNNING", 200


@app.route("/health")
def health():

    return {
        "status": "online",
        "ai": model is not None
    }, 200


def start_web_server():

    port = int(os.environ.get("PORT", 10000))

    app.run(
        host="0.0.0.0",
        port=port,
        use_reloader=False
    )


# ================= MAIN =================

def main():

    global bot_application

    if BOT_TOKEN == "PASTE_NEW_BOT_TOKEN_HERE":
        raise RuntimeError("Please configure your new bot token.")

    database()

    load_model()

    bot_application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    bot_application.add_handler(
        CommandHandler("start", start)
    )

    bot_application.add_handler(
        CommandHandler("myid", myid)
    )

    bot_application.add_handler(
        CommandHandler("status", status)
    )

    bot_application.add_handler(
        CommandHandler("channels", channels)
    )

    bot_application.add_handler(
        CommandHandler("stats", stats)
    )

    bot_application.add_handler(
        MessageHandler(
            filters.ChatType.CHANNEL & filters.PHOTO,
            moderate_image
        )
    )

    threading.Thread(
        target=start_web_server,
        daemon=True
    ).start()

    logger.info("PIYUSH AI GUARD STARTED!")

    bot_application.run_polling(
        drop_pending_updates=False
    )


if __name__ == "__main__":
    main()
