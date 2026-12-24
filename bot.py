import os
import json
import asyncio
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo,
    MenuButtonWebApp,
)


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


BOT_TOKEN = require_env("BOT_TOKEN")
WEB_APP_URL = require_env("WEB_APP_URL")
ADMIN_ID = os.environ.get("ADMIN_ID", "").strip()

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


@dp.message(CommandStart())
async def start_handler(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💎 Open", web_app=WebAppInfo(url=WEB_APP_URL))]
    ])
    text = (
        "💎 <b>Бриллиант</b> — платформа звёзд и инвестиций.\n\n"
        "• Пополнение звёзд от 100 ★ (ручная проверка)\n"
        "• Задания за подписку: +5 ★\n"
        "• Инвестиции: 300 ★ → 450 ★ (первые 100 пользователей)\n"
        "• Вывод от 500 ★ ($9.00) на Binance / USDT (BEP20)\n\n"
        "Нажмите <b>Open</b>, чтобы открыть приложение."
    )
    await message.answer(text=text, reply_markup=keyboard, parse_mode="HTML")


@dp.message(lambda m: m.web_app_data is not None)
async def webapp_data_handler(message: types.Message):
    raw = message.web_app_data.data
    try:
        data = json.loads(raw)
    except Exception:
        data = {"raw": raw}

    lang = data.get("lang", "ru")
    req_type = data.get("type", "request")

    if lang == "en":
        reply = "⏳ Your request has been submitted and is under manual review."
    else:
        reply = "⏳ Ваша заявка отправлена и находится на ручной проверке."

    await message.answer(reply)

    if ADMIN_ID.isdigit():
        user = message.from_user
        summary = (
            f"📩 Новая заявка ({req_type})\n"
            f"Пользователь: @{user.username or '-'} ({user.id})\n"
            f"Данные: <code>{json.dumps(data, ensure_ascii=False)}</code>"
        )
        await bot.send_message(int(ADMIN_ID), summary, parse_mode="HTML")


async def main():
    await bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(
            text="Open",
            web_app=WebAppInfo(url=WEB_APP_URL),
        )
    )
    print("Бот Бриллиант запущен...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())