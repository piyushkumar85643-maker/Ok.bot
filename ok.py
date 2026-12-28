import os
import logging
import threading
import asyncio

import numpy as np
import onnxruntime as ort

from PIL import Image
from io import BytesIO
from flask import Flask
from huggingface_hub import hf_hub_download

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)


# ==========================================
# PIYUSH AI GUARD - CONFIGURATION
# ==========================================

BOT_TOKEN = "9123947030:AAHb3D4YvM0VTEvrQo6Ui5DuePN56k2mho0"

OWNER_ID = 8905257741

CONFIDENCE_LIMIT = 0.995

MODEL_REPO = "OwenElliott/image-safety-classifier-xs"
MODEL_FILE = "onnx/image-safety-classifier-xs.onnx"

LABELS = ["NSFL", "NSFW", "SFW"]

# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

logger = logging.getLogger(__name__)

# ==========================================
# FLASK WEB SERVER
# ==========================================

web = Flask(__name__)


@web.route("/")
def home():
    return "PIYUSH AI GUARD IS RUNNING!"


@web.route("/health")
def health():
    return {
        "status": "online",
        "bot": "PIYUSH AI GUARD"
    }


def start_web_server():
    port = int(os.environ.get("PORT", 10000))

    web.run(
        host="0.0.0.0",
        port=port,
        use_reloader=False
    )


# ==========================================
# AI MODEL
# ==========================================

model = None


def load_ai_model():

    global model

    logger.info("Downloading AI model...")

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

    logger.info("AI MODEL LOADED SUCCESSFULLY!")


# ==========================================
# IMAGE ANALYSIS
# ==========================================

def analyze_image(image_bytes):

    global model

    if model is None:
        raise RuntimeError("AI model is not loaded.")

    image = Image.open(
        BytesIO(image_bytes)
    ).convert("RGB")

    image = image.resize(
        (224, 224),
        Image.BILINEAR
    )

    pixels = np.array(
        image,
        dtype=np.float32
    )

    pixels = pixels.transpose(
        2, 0, 1
    )[np.newaxis, ...]

    input_name = model.get_inputs()[0].name

    result = model.run(
        None,
        {input_name: pixels}
    )[0][0]

    index = int(np.argmax(result))

    label = LABELS[index]

    confidence = float(result[index])

    return label, confidence


# ==========================================
# OWNER NOTIFICATION
# ==========================================

async def notify_owner(context, message):

    try:

        await context.bot.send_message(
            chat_id=OWNER_ID,
            text=message
        )

    except Exception as error:

        logger.error(
            "Owner notification failed: %s",
            error
        )


# ==========================================
# CHANNEL IMAGE MODERATION
# ==========================================

async def moderate_photo(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.channel_post

    if message is None:
        return

    try:

        photo = message.photo[-1]

        telegram_file = await context.bot.get_file(
            photo.file_id
        )

        image_bytes = await telegram_file.download_as_bytearray()

        label, confidence = await asyncio.to_thread(
            analyze_image,
            bytes(image_bytes)
        )

        logger.info(
            "Channel: %s | Result: %s | Confidence: %.4f",
            message.chat.title,
            label,
            confidence
        )

        # Only high-confidence NSFW/NSFL detections
        if (
            label in ["NSFW", "NSFL"]
            and confidence >= CONFIDENCE_LIMIT
        ):

            try:

                await context.bot.delete_message(
                    chat_id=message.chat_id,
                    message_id=message.message_id
                )

                logger.warning(
                    "Suspicious image deleted from %s",
                    message.chat.title
                )

                await notify_owner(
                    context,
                    "🚨 PIYUSH AI GUARD ALERT\n\n"
                    f"Channel: {message.chat.title}\n"
                    f"Detection: {label}\n"
                    f"Confidence: {confidence * 100:.2f}%\n\n"
                    "A high-confidence suspicious image "
                    "was automatically deleted."
                )

            except Exception as error:

                logger.error(
                    "Message deletion failed: %s",
                    error
                )

                await notify_owner(
                    context,
                    "⚠️ PIYUSH AI GUARD WARNING\n\n"
                    f"Channel: {message.chat.title}\n"
                    f"Detection: {label}\n"
                    f"Confidence: {confidence * 100:.2f}%\n\n"
                    "Automatic deletion failed. "
                    "Please check bot permissions."
                )

    except Exception:

        logger.exception("Image moderation error")


# ==========================================
# BOT COMMANDS
# ==========================================

async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    await update.message.reply_text(
        "👑 WELCOME TO PIYUSH AI GUARD\n\n"
        "Your AI channel security bot is online.\n\n"
        "Commands:\n"
        "/myid - Get your Telegram ID\n"
        "/status - Check bot status\n"
        "/channels - Show detected channels"
    )


async def myid_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    await update.message.reply_text(
        f"Your Telegram ID:\n{update.effective_user.id}"
    )


async def status_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if update.effective_user.id != OWNER_ID:
        return

    await update.message.reply_text(
        "🛡 PIYUSH AI GUARD STATUS\n\n"
        "Bot: ONLINE\n"
        f"AI Model: {'LOADED' if model else 'NOT LOADED'}\n"
        "Engine: ONNX Runtime\n"
        "Mode: Photo Moderation\n"
        f"Confidence Limit: {CONFIDENCE_LIMIT * 100}%"
    )


async def channels_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if update.effective_user.id != OWNER_ID:
        return

    channels = context.application.bot_data.get(
        "channels", {}
    )

    if not channels:

        await update.message.reply_text(
            "No channel posts detected yet."
        )

        return

    text = "📢 DETECTED CHANNELS\n\n"

    for chat_id, title in channels.items():

        text += f"• {title}\nID: {chat_id}\n\n"

    await update.message.reply_text(text)


# ==========================================
# TRACK CHANNELS
# ==========================================

async def track_channel(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    message = update.channel_post

    if message is None:
        return

    channels = context.application.bot_data.setdefault(
        "channels", {}
    )

    channels[message.chat_id] = (
        message.chat.title or "Unknown Channel"
    )


# ==========================================
# MAIN APPLICATION
# ==========================================

def main():

    logger.info("Starting PIYUSH AI GUARD...")

    # Start Flask server
    threading.Thread(
        target=start_web_server,
        daemon=True
    ).start()

    # Load AI model
    load_ai_model()

    # Create Telegram application
    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    # Commands
    application.add_handler(
        CommandHandler("start", start_command)
    )

    application.add_handler(
        CommandHandler("myid", myid_command)
    )

    application.add_handler(
        CommandHandler("status", status_command)
    )

    application.add_handler(
        CommandHandler("channels", channels_command)
    )

    # Track channel posts
    application.add_handler(
        MessageHandler(
            filters.ChatType.CHANNEL,
            track_channel
        ),
        group=0
    )

    # Moderate channel photos
    application.add_handler(
        MessageHandler(
            filters.ChatType.CHANNEL & filters.PHOTO,
            moderate_photo
        ),
        group=1
    )

    logger.info("Telegram bot starting...")

    application.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


if __name__ == "__main__":
    main()
