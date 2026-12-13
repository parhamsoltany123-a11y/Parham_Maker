import asyncio
import logging
import os
import sqlite3
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from aiogram.exceptions import TelegramAPIError
from cryptography.fernet import Fernet
from dotenv import load_dotenv

load_dotenv()
MASTER_TOKEN = os.getenv("MASTER_BOT_TOKEN", "").strip()
FERNET_KEY = os.getenv("FERNET_KEY", "").strip()
DB_PATH = os.getenv("DATABASE_PATH", "parham_maker.db")

if not MASTER_TOKEN or not FERNET_KEY:
    raise RuntimeError("Set MASTER_BOT_TOKEN and FERNET_KEY in environment variables.")

cipher = Fernet(FERNET_KEY.encode())
logging.basicConfig(level=logging.INFO)
dp = Dispatcher()

class AddBot(StatesGroup):
    token = State()

class WelcomeFlow(StatesGroup):
    bot_id = State()
    welcome = State()

def connect():
    return sqlite3.connect(DB_PATH)

def init_db():
    with connect() as db:
        db.execute("""
        CREATE TABLE IF NOT EXISTS child_bots (
            bot_id INTEGER PRIMARY KEY,
            owner_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            token_encrypted TEXT NOT NULL,
            welcome TEXT NOT NULL DEFAULT 'سلام! به ربات من خوش آمدی 🌟'
        )
        """)

def save_child(bot_id, owner_id, username, token):
    encrypted = cipher.encrypt(token.encode()).decode()
    with connect() as db:
        db.execute("""
        INSERT INTO child_bots(bot_id, owner_id, username, token_encrypted)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(bot_id) DO UPDATE SET
          owner_id=excluded.owner_id,
          username=excluded.username,
          token_encrypted=excluded.token_encrypted
        """, (bot_id, owner_id, username, encrypted))

def get_children(owner_id):
    with connect() as db:
        return db.execute(
            "SELECT bot_id, username, welcome FROM child_bots WHERE owner_id=?",
            (owner_id,)
        ).fetchall()

def get_active_children():
    with connect() as db:
        return db.execute(
            "SELECT bot_id, username, token_encrypted FROM child_bots"
        ).fetchall()

def set_welcome(owner_id, bot_id, welcome):
    with connect() as db:
        cur = db.execute(
            "UPDATE child_bots SET welcome=? WHERE owner_id=? AND bot_id=?",
            (welcome, owner_id, bot_id)
        )
        return cur.rowcount > 0

def read_welcome(bot_id):
    with connect() as db:
        row = db.execute(
            "SELECT welcome FROM child_bots WHERE bot_id=?", (bot_id,)
        ).fetchone()
        return row[0] if row else "سلام! به ربات من خوش آمدی 🌟"

child_tasks = {}

async def run_child(bot_id, username, encrypted_token):
    token = cipher.decrypt(encrypted_token.encode()).decode()
    child = Bot(token=token)
    child_dp = Dispatcher()

    @child_dp.message(CommandStart())
    async def child_start(message: Message):
        await message.answer(read_welcome(bot_id))

    @child_dp.message()
    async def child_reply(message: Message):
        await message.answer("پیامت دریافت شد 🌟")

    try:
        logging.info("Starting child bot @%s", username)
        await child_dp.start_polling(child)
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.exception("Child bot stopped: @%s", username)
    finally:
        await child.session.close()

async def start_all_children():
    for bot_id, username, encrypted in get_active_children():
        if bot_id not in child_tasks or child_tasks[bot_id].done():
            child_tasks[bot_id] = asyncio.create_task(
                run_child(bot_id, username, encrypted)
            )

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "سلام! به Parham Maker خوش آمدی 🤖\n\n"
        "/addbot - افزودن ربات\n"
        "/mybots - ربات‌های من\n"
        "/setwelcome - تنظیم پیام خوشامدگویی\n"
        "/cancel - لغو عملیات\n\n"
        "توکن ربات‌ها را فقط در گفت‌وگوی خصوصی با این ربات ارسال کن."
    )

@dp.message(Command("addbot"))
async def add_bot(message: Message, state: FSMContext):
    if message.chat.type != "private":
        await message.answer("برای امنیت، این دستور را در گفت‌وگوی خصوصی اجرا کن.")
        return
    await state.set_state(AddBot.token)
    await message.answer("توکن ربات فرزند را بفرست. آن را برای هیچ‌کس دیگری ارسال نکن.")

@dp.message(AddBot.token, F.text)
async def receive_token(message: Message, state: FSMContext):
    token = message.text.strip()
    try:
        await message.delete()
    except TelegramAPIError:
        pass

    test_bot = Bot(token=token)
    try:
        info = await test_bot.get_me()
        username = info.username or str(info.id)
        save_child(info.id, message.from_user.id, username, token)
        await state.clear()
        await message.answer(
            f"✅ ربات @{username} ثبت شد. اگر اولین بار است، کمی برای راه‌اندازی صبر کن."
        )
        encrypted = cipher.encrypt(token.encode()).decode()
        if info.id not in child_tasks or child_tasks[info.id].done():
            child_tasks[info.id] = asyncio.create_task(
                run_child(info.id, username, encrypted)
            )
    except Exception:
        await state.clear()
        await message.answer("❌ توکن معتبر نبود یا تلگرام پاسخ نداد. دوباره /addbot را بزن.")
    finally:
        await test_bot.session.close()

@dp.message(Command("mybots"))
async def my_bots(message: Message):
    rows = get_children(message.from_user.id)
    if not rows:
        await message.answer("هنوز رباتی ثبت نکرده‌ای. برای شروع /addbot را بزن.")
        return
    lines = ["📋 ربات‌های تو:"]
    for bot_id, username, welcome in rows:
        lines.append(f"• @{username} | شناسه: {bot_id}")
    await message.answer("\n".join(lines))

@dp.message(Command("setwelcome"))
async def set_welcome_start(message: Message, state: FSMContext):
    await state.set_state(WelcomeFlow.bot_id)
    await message.answer("شناسه عددی ربات را بفرست. برای دیدن شناسه‌ها /mybots را بزن.")

@dp.message(WelcomeFlow.bot_id, F.text)
async def choose_bot(message: Message, state: FSMContext):
    try:
        bot_id = int(message.text.strip())
    except ValueError:
        await message.answer("شناسه باید عددی باشد. دوباره بفرست یا /cancel را بزن.")
        return
    await state.update_data(bot_id=bot_id)
    await state.set_state(WelcomeFlow.welcome)
    await message.answer("متن پیام خوشامدگویی جدید را بفرست.")

@dp.message(WelcomeFlow.welcome, F.text)
async def save_welcome(message: Message, state: FSMContext):
    data = await state.get_data()
    ok = set_welcome(message.from_user.id, data["bot_id"], message.text)
    await state.clear()
    await message.answer("✅ پیام ذخیره شد." if ok else "❌ این ربات متعلق به تو نیست یا پیدا نشد.")

@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("عملیات لغو شد.")

async def main():
    init_db()
    await start_all_children()
    master = Bot(MASTER_TOKEN)
    try:
        logging.info("Parham Maker is running")
        await dp.start_polling(master)
    finally:
        await master.session.close()
        for task in child_tasks.values():
            task.cancel()

if __name__ == "__main__":
    asyncio.run(main())
