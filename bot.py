import asyncio
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

# حط التوكن متاع البوت متاعك من @BotFather
BOT_TOKEN = "YOUR_BOT_TOKEN_HERE"

# حط رابط الاستضافة متاع ملف index.html (لازم يكون HTTPS)
WEB_APP_URL = "https://your-domain.com/index.html"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

@dp.message(CommandStart())
async def start_handler(message: types.Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="🚀 Открыть Прибыль",
                web_app=WebAppInfo(url=WEB_APP_URL)
            )
        ]
    ])

    await message.answer(
        text=(
            "Добро пожаловать в <b>Прибыль</b>!\n\n"
            "Нажмите кнопку ниже, чтобы открыть приложение."
        ),
        reply_markup=keyboard,
        parse_mode="HTML"
    )

async def main():
    print("Бот Прибыль запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())