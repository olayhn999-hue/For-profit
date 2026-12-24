import os
import asyncio
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


BOT_TOKEN = require_env("BOT_TOKEN")
WEB_APP_URL = require_env("WEB_APP_URL")
BOT_NAME = require_env("BOT_NAME")
START_BUTTON_TEXT = require_env("START_BUTTON_TEXT")
WELCOME_TEXT = require_env("WELCOME_TEXT")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


@dp.message(CommandStart())
async def start_handler(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=START_BUTTON_TEXT,
                web_app=WebAppInfo(url=WEB_APP_URL)
            )
        ]
    ])

    await message.answer(
        text=WELCOME_TEXT,
        reply_markup=keyboard,
        parse_mode="HTML"
    )


async def main():
    print(f"Бот {BOT_NAME} запущен...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())