#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import logging
import asyncio
import socket
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from telegram.request import HTTPXRequest
import yt_dlp

# -------------------- SOZLAMALAR --------------------
BOT_TOKEN = "8642136124:AAExGcngA2-T5Ew7MbAsVKXE9KQ5t5__JOA"  # @BotFather dan olingan token (o‘zgartirish shart)
DOWNLOAD_DIR = "downloads"  # Videolar vaqtincha saqlanadigan papka
MAX_FILE_SIZE_LOCAL = 2 * 1024 * 1024 * 1024  # 2 GB (lokal server bilan)
MAX_FILE_SIZE_DEFAULT = 50 * 1024 * 1024  # 50 MB (oddiy rejim)
LOCAL_SERVER_URL = "http://localhost:8081"  # lokal server manzili

# -------------------- LOGLASH --------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# YouTube va Instagram linklarini aniqlash uchun regex
YOUTUBE_REGEX = re.compile(
    r'(https?://)?(www\.)?(youtube|youtu|youtube-nocookie)\.(com|be)/\S+'
)
INSTAGRAM_REGEX = re.compile(
    r'(https?://)?(www\.)?instagram\.com/(p|reel|tv)/[a-zA-Z0-9_-]+/?\S*'
)


# -------------------- LOKAL SERVERNI TEKSHIRISH --------------------
def is_local_server_running(host='localhost', port=8081):
    """Lokal server mavjudligini tekshirish (portni ochish orqali)"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(2)
    result = sock.connect_ex((host, port))
    sock.close()
    return result == 0


# -------------------- BOT HANDLERLARI --------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start komandasi – bot haqida ma'lumot"""
    local_mode = context.bot_data.get('local_mode', False)
    max_size_info = "2 GB" if local_mode else "50 MB"

    await update.message.reply_text(
        f"🎬 *Universal Video Yuklovchi Bot*\n\n"
        f"Quyidagi platformalardan video yuklab beraman:\n"
        f"• YouTube (video, shorts)\n"
        f"• Instagram (post, reel, TV)\n\n"
        f"📌 Hajm chegarasi: {max_size_info}\n\n"
        f"Menga link yuboring, men videoni yuklab beraman.\n"
        f"Misol: `https://youtu.be/...` yoki `https://instagram.com/reel/...`",
        parse_mode="Markdown"
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Foydalanuvchi xabari – linkni aniqlash va yuklab olish"""
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()

    # Qaysi platforma ekanligini aniqlash
    youtube_match = YOUTUBE_REGEX.search(text)
    instagram_match = INSTAGRAM_REGEX.search(text)

    if not youtube_match and not instagram_match:
        await update.message.reply_text(
            "❌ Iltimos, to‘g‘ri YouTube yoki Instagram linkini yuboring.\n"
            "Masalan:\n"
            "• `https://youtu.be/...`\n"
            "• `https://instagram.com/reel/...`",
            parse_mode="Markdown"
        )
        return

    # Linkni olish va platformani aniqlash
    if youtube_match:
        url = youtube_match.group()
        platform = "YouTube"
    else:
        url = instagram_match.group()
        platform = "Instagram"

    status_msg = await update.message.reply_text(f"⏳ {platform} videosi yuklanmoqda, biroz kuting...")

    try:
        # Hajm cheklovini aniqlash (lokal server yoki oddiy)
        max_size = "2G" if context.bot_data.get('local_mode', False) else "50M"

        # yt-dlp parametrlari (Instagram va YouTube uchun bir xil ishlaydi)
        ydl_opts = {
            'format': f'best[filesize<{max_size}]',
            'outtmpl': os.path.join(DOWNLOAD_DIR, '%(title)s_%(id)s.%(ext)s'),
            'merge_output_format': 'mp4',
            'quiet': True,
            'no_warnings': True,
            'ignoreerrors': True,
            # Instagram uchun qo'shimcha parametrlar
            'extract_flat': False,
            'force_generic_extractor': False,
        }

        loop = asyncio.get_event_loop()
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            # Yuklab olish (bloklanmasligi uchun alohida threadda)
            info = await loop.run_in_executor(None, lambda: ydl.extract_info(url, download=True))
            filename = ydl.prepare_filename(info)

            # Agar yt-dlp mp4 ga o‘tkazgan bo‘lsa, kengaytmani to‘g‘rilash
            if not filename.endswith('.mp4'):
                filename = filename.rsplit('.', 1)[0] + '.mp4'

        # Fayl hajmini tekshirish
        file_size = os.path.getsize(filename)
        max_allowed = MAX_FILE_SIZE_LOCAL if context.bot_data.get('local_mode', False) else MAX_FILE_SIZE_DEFAULT

        if file_size > max_allowed:
            os.remove(filename)
            await status_msg.edit_text(
                f"❌ Video hajmi {file_size / (1024 ** 2):.1f} MB, bu {max_allowed / (1024 ** 2):.1f} MB dan katta.\n"
                "Kichikroq videoni sinab ko‘ring."
            )
            return

        # Videoni yuborish
        with open(filename, 'rb') as video_file:
            await update.message.reply_video(
                video=video_file,
                caption=f"✅ {platform} videosi tayyor!",
                supports_streaming=True
            )

        # Yuklab olingan faylni o‘chirish
        os.remove(filename)
        await status_msg.delete()
        logger.info(f"Fayl yuborildi va o‘chirildi: {filename}")

    except Exception as e:
        logger.error(f"Xatolik: {e}", exc_info=True)
        await status_msg.edit_text(
            f"❌ {platform} videosini yuklab bo‘lmadi.\n"
            "Sabablari:\n"
            "• Video juda katta (cheklovdan oshib ketgan)\n"
            "• Platforma videoni yuklab olishga ruxsat bermayapti\n"
            "• Internetda muammo bor\n"
            "• Instagram posti (rasm bo‘lsa) video emas\n\n"
            "Iltimos, boshqa videoni sinab ko‘ring."
        )


# -------------------- ASOSIY --------------------
def main():
    # Yuklab olish papkasini yaratish
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)

    # So‘rov vaqtlarini oshirish (katta videolar uchun)
    request = HTTPXRequest(connect_timeout=120, read_timeout=120)

    # Lokal serverni tekshirish
    local_server_available = is_local_server_running()
    if local_server_available:
        logger.info(f"Lokal server topildi: {LOCAL_SERVER_URL}")
        builder = Application.builder().token(BOT_TOKEN).request(request)
        builder = builder.base_url(f"{LOCAL_SERVER_URL}/bot").local_mode(True)
        app = builder.build()
        app.bot_data['local_mode'] = True
        logger.info("2 GB gacha videolarni yuborish rejimi yoqildi")
    else:
        logger.warning("Lokal server mavjud emas. Oddiy Telegram API bilan ishlaymiz (50 MB chegarasi).")
        app = Application.builder().token(BOT_TOKEN).request(request).build()
        app.bot_data['local_mode'] = False

    # Handlerlarni ulash
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    print("🤖 Universal Video Yuklovchi Bot ishga tushdi. Kutilmoqda...")
    print("📱 Qo'llab-quvvatlanadigan platformalar: YouTube, Instagram")
    app.run_polling(timeout=120, drop_pending_updates=True)


if __name__ == "__main__":
    main()