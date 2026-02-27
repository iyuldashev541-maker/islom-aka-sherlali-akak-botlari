import logging
import sqlite3
import asyncio
import aiohttp
import re
import io
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
from typing import Optional
from cachetools import TTLCache

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from aiogram.client.session.aiohttp import AiohttpSession

# ==================== KONFIGURATSIYA ====================
BOT_TOKEN = "8711499107:AAFVEjdDul09WhSa1rDke8lI9uQdLyVmAaI"          # @BotFather dan olingan yangi token
ADMIN_IDS = [123456789]                       # O‘z Telegram ID-ingiz
MAX_AMOUNT = 10_000_000_000                    # Maksimal qarz miqdori
PROXY_URL = None                               # Proxy kerak bo‘lsa o‘zgartiring

logging.basicConfig(level=logging.INFO)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

stats_cache = TTLCache(maxsize=100, ttl=120)   # Statistika keshi (2 daqiqa)
plt.figure()
plt.close()

# ==================== MAʼLUMOTLAR BAZASI ====================
def init_db():
    conn = sqlite3.connect("debts.db")
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS debts")
    cur.execute("DROP TABLE IF EXISTS users")

    cur.execute("""
        CREATE TABLE debts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            debtor_name TEXT NOT NULL,
            debtor_phone TEXT NOT NULL,
            amount REAL NOT NULL,
            date TEXT NOT NULL,
            reminder_datetime TEXT,
            reminder_sent INTEGER DEFAULT 0,
            status TEXT DEFAULT 'active',
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            last_name TEXT,
            registered_at TEXT NOT NULL,
            is_blocked INTEGER DEFAULT 0
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_debts_user_status ON debts(user_id, status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_debts_reminder ON debts(reminder_datetime, reminder_sent)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_debts_date ON debts(date)")
    conn.commit()
    conn.close()
    print("✅ Baza yaratildi (indekslar bilan).")

# ==================== FSM HOLATLAR ====================
class DebtForm(StatesGroup):
    debtor_name = State()
    debtor_phone = State()
    amount = State()
    reminder_date = State()
    reminder_time = State()

# ==================== MENYU TUGMALARI ====================
def get_main_keyboard(user_id: int = None):
    kb = [
        [KeyboardButton(text="📝 Qarz yozish")],
        [KeyboardButton(text="📋 Qarzlarim"), KeyboardButton(text="💰 Qarz statistikasi")],
        [KeyboardButton(text="📞 Yordam")]
    ]
    if user_id and user_id in ADMIN_IDS:
        kb.append([KeyboardButton(text="👑 Admin panel")])
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)

def get_admin_keyboard():
    kb = [
        [KeyboardButton(text="📊 Umumiy statistika")],
        [KeyboardButton(text="👥 Foydalanuvchilar")],
        [KeyboardButton(text="🔙 Asosiy menyu")]
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)

# ==================== BOT HANDLERLARI ====================
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_id = message.from_user.id
    conn = sqlite3.connect("debts.db")
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO users (user_id, username, first_name, last_name, registered_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, message.from_user.username, message.from_user.first_name,
         message.from_user.last_name, datetime.now().isoformat())
    )
    conn.commit()
    conn.close()
    await message.answer(
        "👋 Assalomu alaykum! Qarz daftar botiga xush kelibsiz!\n\n"
        "✅ Qarzlarni yozish\n✅ Grafik statistika\n✅ Eslatmalar (Telegram orqali)\n\n"
        "Quyidagi tugmalardan foydalaning:",
        reply_markup=get_main_keyboard(user_id)
    )

# ============= QARZ YOZISH =============
@dp.message(F.text == "📝 Qarz yozish")
async def add_debt_start(message: types.Message, state: FSMContext):
    await state.set_state(DebtForm.debtor_name)
    await message.answer("👤 Qarzdorning ismini kiriting:", reply_markup=ReplyKeyboardRemove())

@dp.message(DebtForm.debtor_name)
async def process_name(message: types.Message, state: FSMContext):
    name = message.text.strip()
    if not name or len(name) > 50:
        await message.answer("❌ Ism noto‘g‘ri yoki juda uzun (max 50). Qayta kiriting:")
        return
    await state.update_data(debtor_name=name)
    await state.set_state(DebtForm.debtor_phone)
    await message.answer("📞 Telefon raqam: +998901234567 formatida kiriting:")

@dp.message(DebtForm.debtor_phone)
async def process_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip()
    if not re.match(r'^\+?998\d{9}$', phone.replace(' ', '')):
        await message.answer("❌ Noto‘g‘ri format. Masalan: +998901234567")
        return
    phone = re.sub(r'\s+', '', phone)
    await state.update_data(debtor_phone=phone)
    await state.set_state(DebtForm.amount)
    await message.answer(f"💵 Qarz miqdori (so‘m, max {MAX_AMOUNT:,.0f}):")

@dp.message(DebtForm.amount)
async def process_amount(message: types.Message, state: FSMContext):
    text = message.text.strip()
    # Tugma matnlarini tekshirish
    if text == "⏰ 1 kundan keyin":
        await reminder_1day(message, state)
        return
    elif text == "⏰ 3 kundan keyin":
        await reminder_3day(message, state)
        return
    elif text == "⏰ 7 kundan keyin":
        await reminder_7day(message, state)
        return
    elif text == "⏰ Boshqa vaqt":
        await reminder_custom(message, state)
        return
    elif text == "❌ Eslatma kerak emas":
        await reminder_none(message, state)
        return

    try:
        amount = float(text.replace(' ', '').replace(',', ''))
        if amount <= 0 or amount > MAX_AMOUNT or amount != int(amount):
            raise ValueError
    except ValueError:
        await message.answer("❌ Noto‘g‘ri miqdor. Iltimos, butun musbat son kiriting.")
        return
    await state.update_data(amount=int(amount))

    # Eslatma vaqtini tanlash tugmalari
    kb = [
        [KeyboardButton(text="⏰ 1 kundan keyin")],
        [KeyboardButton(text="⏰ 3 kundan keyin")],
        [KeyboardButton(text="⏰ 7 kundan keyin")],
        [KeyboardButton(text="⏰ Boshqa vaqt")],
        [KeyboardButton(text="❌ Eslatma kerak emas")]
    ]
    await message.answer("📅 Eslatma vaqtini tanlang:", reply_markup=ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True))

@dp.message(F.text == "⏰ 1 kundan keyin")
async def reminder_1day(message: types.Message, state: FSMContext):
    await save_debt(message, state, datetime.now() + timedelta(days=1))

@dp.message(F.text == "⏰ 3 kundan keyin")
async def reminder_3day(message: types.Message, state: FSMContext):
    await save_debt(message, state, datetime.now() + timedelta(days=3))

@dp.message(F.text == "⏰ 7 kundan keyin")
async def reminder_7day(message: types.Message, state: FSMContext):
    await save_debt(message, state, datetime.now() + timedelta(days=7))

@dp.message(F.text == "❌ Eslatma kerak emas")
async def reminder_none(message: types.Message, state: FSMContext):
    await save_debt(message, state, None)

@dp.message(F.text == "⏰ Boshqa vaqt")
async def reminder_custom(message: types.Message, state: FSMContext):
    await state.set_state(DebtForm.reminder_date)
    await message.answer("📅 Sanani kiriting (YYYY-MM-DD):", reply_markup=ReplyKeyboardRemove())

@dp.message(DebtForm.reminder_date)
async def process_date(message: types.Message, state: FSMContext):
    try:
        date = datetime.strptime(message.text.strip(), "%Y-%m-%d").date()
        if date < datetime.now().date():
            await message.answer("❌ Sana o‘tib ketgan. Kelajakdagi sanani kiriting:")
            return
        await state.update_data(reminder_date=message.text.strip())
        await state.set_state(DebtForm.reminder_time)
        await message.answer("⏰ Vaqtni kiriting (HH:MM, masalan 14:30):")
    except ValueError:
        await message.answer("❌ Noto‘g‘ri format. YYYY-MM-DD shaklida kiriting.")

@dp.message(DebtForm.reminder_time)
async def process_time(message: types.Message, state: FSMContext):
    try:
        time = datetime.strptime(message.text.strip(), "%H:%M").time()
        data = await state.get_data()
        reminder_date = datetime.strptime(data['reminder_date'], "%Y-%m-%d").date()
        reminder_dt = datetime.combine(reminder_date, time)
        if reminder_dt < datetime.now():
            await message.answer("❌ Bu vaqt o‘tib ketgan. Qayta kiriting:")
            return
        await save_debt(message, state, reminder_dt)
    except ValueError:
        await message.answer("❌ Noto‘g‘ri format. HH:MM shaklida kiriting.")

async def save_debt(message: types.Message, state: FSMContext, reminder_dt: Optional[datetime] = None):
    data = await state.get_data()
    user_id = message.from_user.id

    conn = sqlite3.connect("debts.db")
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO debts 
           (user_id, debtor_name, debtor_phone, amount, date, reminder_datetime, created_at) 
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user_id, data['debtor_name'], data['debtor_phone'], data['amount'],
         datetime.now().isoformat(), reminder_dt.isoformat() if reminder_dt else None,
         datetime.now().isoformat())
    )
    conn.commit()
    conn.close()
    await state.clear()

    amount_fmt = f"{data['amount']:,}".replace(',', ' ')
    response = (
        f"✅ Qarz yozildi!\n\n"
        f"👤 {data['debtor_name']}\n📞 {data['debtor_phone']}\n💰 {amount_fmt} so‘m\n"
    )
    if reminder_dt:
        response += f"⏰ Eslatma: {reminder_dt.strftime('%Y-%m-%d %H:%M')}\n"
    else:
        response += "⏰ Eslatma yo‘q\n"

    await message.answer(response, reply_markup=get_main_keyboard(user_id))

# ============= QARZLARIM =============
@dp.message(F.text == "📋 Qarzlarim")
async def show_debts(message: types.Message):
    user_id = message.from_user.id
    conn = sqlite3.connect("debts.db")
    cur = conn.cursor()
    cur.execute(
        "SELECT id, debtor_name, debtor_phone, amount, date, reminder_datetime, reminder_sent FROM debts "
        "WHERE user_id = ? AND status = 'active' ORDER BY date DESC",
        (user_id,)
    )
    debts = cur.fetchall()
    conn.close()
    if not debts:
        await message.answer("📭 Hali qarz yo‘q.")
        return
    text = "📋 **Sizning qarzlaringiz:**\n\n"
    for d in debts:
        rem = f" (Eslatma: {datetime.fromisoformat(d[5]).strftime('%Y-%m-%d %H:%M')} {'✓' if d[6] else ''})" if d[5] else ""
        amount_fmt = f"{d[3]:,.0f}".replace(',', ' ')
        text += f"🆔 {d[0]}\n👤 {d[1]}\n📞 {d[2]}\n💰 {amount_fmt} so‘m\n📅 {datetime.fromisoformat(d[4]).strftime('%Y-%m-%d %H:%M')}{rem}\n{'-'*20}\n"
    await message.answer(text, parse_mode="Markdown")

# ============= STATISTIKA (GRAFIK) =============
@dp.message(F.text == "💰 Qarz statistikasi")
async def show_stats(message: types.Message):
    user_id = message.from_user.id
    cache_key = f"stats_{user_id}"
    if cache_key in stats_cache:
        await message.answer_photo(
            photo=types.BufferedInputFile(stats_cache[cache_key].getvalue(), filename="stats.png"),
            caption="📊 Sizning qarz statistikangiz (keshlangan)"
        )
        return
    conn = sqlite3.connect("debts.db")
    cur = conn.cursor()
    cur.execute("SELECT SUM(amount), COUNT(*) FROM debts WHERE user_id = ? AND status = 'active'", (user_id,))
    total_amount, total_count = cur.fetchone() or (0, 0)
    total_amount = total_amount or 0
    cur.execute("SELECT COUNT(*) FROM debts WHERE user_id = ? AND status = 'active' AND reminder_datetime IS NOT NULL AND reminder_sent = 0", (user_id,))
    pending = cur.fetchone()[0]
    week_ago = (datetime.now() - timedelta(days=7)).date().isoformat()
    cur.execute("""
        SELECT date(date) as day, SUM(amount) 
        FROM debts 
        WHERE user_id = ? AND status = 'active' AND date(date) >= ?
        GROUP BY date(date)
        ORDER BY day
    """, (user_id, week_ago))
    weekly = cur.fetchall()
    conn.close()

    plt.style.use('seaborn-v0_8-darkgrid')
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 6))
    sizes = [total_amount / 1e6, pending]
    labels = ['Jami qarz (mln so‘m)', 'Kutilayotgan eslatmalar']
    colors = ['#ff6b6b', '#4ecdc4']
    ax1.pie(sizes, labels=labels, colors=colors, autopct=lambda p: f'{p:.1f}%' if p>0 else '',
            startangle=90, explode=(0.05,0))
    ax1.set_title('Qarz va eslatmalar nisbati', fontsize=14, fontweight='bold')
    ax1.axis('equal')

    if weekly:
        days = [r[0] for r in weekly]
        amounts = [r[1]/1e6 for r in weekly]
        ax2.plot(days, amounts, marker='o', linestyle='-', linewidth=2, color='#1e90ff')
        ax2.fill_between(days, amounts, alpha=0.3, color='#1e90ff')
        ax2.set_xlabel('Sana')
        ax2.set_ylabel('Million so‘m')
        ax2.set_title('Oxirgi 7 kunlik qarz dinamikasi')
        plt.setp(ax2.xaxis.get_majorticklabels(), rotation=45)
    else:
        ax2.text(0.5, 0.5, 'Maʼlumot yo‘q', ha='center', va='center', fontsize=14, color='gray')
        ax2.set_title('Oxirgi 7 kunlik qarz dinamikasi')

    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format='png', dpi=100)
    buf.seek(0)
    plt.close(fig)
    stats_cache[cache_key] = buf

    caption = (
        f"📊 **Sizning statistikangiz**\n\n"
        f"💰 Jami qarz: {total_amount:,.0f} so‘m\n"
        f"📋 Qarzlar soni: {total_count}\n"
        f"⏰ Kutilayotgan eslatmalar: {pending}"
    )
    await message.answer_photo(
        photo=types.BufferedInputFile(buf.getvalue(), filename="stats.png"),
        caption=caption
    )

# ============= ADMIN PANEL =============
@dp.message(F.text == "👑 Admin panel")
async def admin_panel(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    await message.answer("👑 Admin panel", reply_markup=get_admin_keyboard())

@dp.message(F.text == "📊 Umumiy statistika")
async def admin_stats(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    conn = sqlite3.connect("debts.db")
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM users")
    total_users = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*), SUM(amount) FROM debts WHERE status = 'active'")
    cnt, amt = cur.fetchone() or (0, 0)
    cur.execute("SELECT COUNT(*) FROM debts WHERE reminder_sent = 0 AND reminder_datetime IS NOT NULL")
    pending = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM debts WHERE reminder_sent = 1")
    sent = cur.fetchone()[0]
    conn.close()
    await message.answer(
        f"📊 **Umumiy statistika**\n\n"
        f"👥 Foydalanuvchilar: {total_users}\n"
        f"💰 Faol qarzlar: {cnt} ta, {amt:,.0f} so‘m\n"
        f"⏰ Kutilayotgan: {pending}\n"
        f"✅ Yuborilgan eslatmalar: {sent}"
    )

@dp.message(F.text == "👥 Foydalanuvchilar")
async def admin_users(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    conn = sqlite3.connect("debts.db")
    cur = conn.cursor()
    cur.execute("SELECT user_id, username, first_name, registered_at FROM users ORDER BY registered_at DESC LIMIT 20")
    users = cur.fetchall()
    conn.close()
    text = "📋 **Oxirgi 20 foydalanuvchi:**\n\n"
    for u in users:
        text += f"🆔 {u[0]}\n👤 {u[2]} (@{u[1] if u[1] else ''})\n📅 {datetime.fromisoformat(u[3]).strftime('%Y-%m-%d %H:%M')}\n{'-'*20}\n"
    await message.answer(text, parse_mode="Markdown")

@dp.message(F.text == "🔙 Asosiy menyu")
async def back_to_main(message: types.Message):
    await message.answer("🔙 Asosiy menyu", reply_markup=get_main_keyboard(message.from_user.id))

@dp.message(F.text == "📞 Yordam")
async def help_command(message: types.Message):
    await message.answer(
        "🤖 **Botdan foydalanish**\n\n"
        "📝 **Qarz yozish** – ism, telefon, miqdor, eslatma vaqti\n"
        "📋 **Qarzlarim** – barcha qarzlarni ko‘rish\n"
        "💰 **Qarz statistikasi** – grafik va raqamli maʼlumot\n"
        "⏰ **Eslatmalar** – belgilangan vaqtda sizga Telegram orqali eslatma yuboriladi\n"
        "👑 Admin panel – maxsus buyruqlar"
    )

# ============= ESLATMA TEKSHIRUVI (FON) =============
async def reminder_checker():
    while True:
        try:
            now = datetime.now().isoformat()
            conn = sqlite3.connect("debts.db")
            cur = conn.cursor()
            cur.execute(
                "SELECT id, user_id, debtor_name, amount FROM debts "
                "WHERE reminder_datetime IS NOT NULL AND reminder_sent = 0 AND reminder_datetime <= ?",
                (now,)
            )
            rows = cur.fetchall()
            for r in rows:
                debt_id, uid, name, amount = r
                try:
                    await bot.send_message(
                        uid,
                        f"⏰ **Eslatma!**\n\n"
                        f"Qarzdor: {name}\n"
                        f"Miqdor: {amount:,.0f} so‘m"
                    )
                    cur.execute("UPDATE debts SET reminder_sent = 1 WHERE id = ?", (debt_id,))
                    conn.commit()
                except Exception as e:
                    logging.error(f"Eslatma yuborishda xatolik (user {uid}): {e}")
            conn.close()
        except Exception as e:
            logging.error(f"Reminder checker: {e}")
        await asyncio.sleep(60)

# ==================== BOTNI ISHGA TUSHIRISH ====================
async def main():
    global bot
    print("🤖 Bot ishga tushmoqda...")
    init_db()
    if PROXY_URL:
        session = AiohttpSession(proxy=PROXY_URL)
        bot = Bot(token=BOT_TOKEN, session=session)
        print(f"🔌 Proxy yoqilgan: {PROXY_URL}")
    else:
        bot = Bot(token=BOT_TOKEN)
    asyncio.create_task(reminder_checker())
    print(f"✅ Bot ishga tushdi. Token: {BOT_TOKEN[:10]}...")
    print(f"👑 Adminlar: {ADMIN_IDS}")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())