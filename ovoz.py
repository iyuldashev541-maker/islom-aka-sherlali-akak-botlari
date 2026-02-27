import asyncio
import os
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, FSInputFile
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.storage.memory import MemoryStorage
import edge_tts

TOKEN = "8621556358:AAHJWE7_Jng10A_5g84ylKG6m4LGx9Gjs2w"

bot = Bot(TOKEN)
dp = Dispatcher(storage=MemoryStorage())

main_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="🎙 Ovozga aylantirish")]],
    resize_keyboard=True
)

class TextState(StatesGroup):
    text = State()

@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer("Matn yubor 😎", reply_markup=main_kb)

@dp.message(F.text == "🎙 Ovozga aylantirish")
async def ask_text(message: Message, state: FSMContext):
    await message.answer("Matnni kiriting:")
    await state.set_state(TextState.text)

@dp.message(TextState.text)
async def make_voice(message: Message, state: FSMContext):
    text = message.text
    file_name = "voice.mp3"

    try:
        communicate = edge_tts.Communicate(
            text=text,
            voice="uz-UZ-SardorNeural"   # 🔥 O‘zbek erkak ovozi
        )
        await communicate.save(file_name)

        audio = FSInputFile(file_name)
        await message.answer_audio(audio)

        os.remove(file_name)

    except Exception as e:
        await message.answer(f"Xatolik: {e}")

    await state.clear()

async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())