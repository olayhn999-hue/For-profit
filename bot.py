import asyncio
import os
from typing import Any

import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
API_BASE = os.getenv("API_BASE", "https://for-profit-production.up.railway.app").rstrip("/")
BASE_WEBAPP_URL = os.getenv(
    "WEBAPP_URL",
    "https://olayhn999-hue.github.io/For-profit/?v=29",
).strip()
BANNER_URL = os.getenv(
    "DIAMOND_BANNER_URL",
    "https://images.unsplash.com/photo-1639762681485-074b7f938ba0?auto=format&fit=crop&w=1200&q=80",
).strip()

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is required.")

router = Router()

LANG_LABELS: dict[str, str] = {
    "ru": "🇷🇺 RU",
    "en": "🇺🇸 EN",
    "ar": "🇹🇳 AR",
    "fr": "🇫🇷 FR",
    "es": "🇪🇸 ES",
    "zh": "🇨🇳 ZH",
}

CAPTIONS: dict[str, str] = {
    "ru": (
        "💎 <b>Бриллиант (Brilliant)</b> ✨\n"
        "<blockquote>Мини-приложение внутри Telegram с поддержкой 6 языков (RU, EN, AR, FR, ES, ZH).</blockquote>\n\n"
        "• 💎 <b>Пополнение:</b> от <code>100 ★</code>\n"
        "• 📈 <b>Инвестиции:</b> <code>300 → 320</code> • <code>500 → 540</code> • <code>700 → 760</code>\n"
        "• 💳 <b>Вывод:</b> от <code>500 ★</code> (<code>$6.00</code>) — Binance / USDT (BEP20)\n\n"
        "💰 <b>Ваш баланс:</b> <code>{stars} ★</code>\n"
        "👇 Нажмите <b>💎 Open</b> или выберите язык в <b>🌐 Language</b>."
    ),
    "en": (
        "💎 <b>Бриллиант (Brilliant)</b> ✨\n"
        "<blockquote>Telegram Mini App with 6 languages (RU, EN, AR, FR, ES, ZH).</blockquote>\n\n"
        "• 💎 <b>Deposit:</b> from <code>100 ★</code>\n"
        "• 📈 <b>Invest:</b> <code>300 → 320</code> • <code>500 → 540</code> • <code>700 → 760</code>\n"
        "• 💳 <b>Withdraw:</b> from <code>500 ★</code> (<code>$6.00</code>) — Binance / USDT (BEP20)\n\n"
        "💰 <b>Your balance:</b> <code>{stars} ★</code>\n"
        "👇 Tap <b>💎 Open</b> or switch language via <b>🌐 Language</b>."
    ),
    "ar": (
        "💎 <b>Бриллиант (Brilliant)</b> ✨\n"
        "<blockquote>ميني آب داخل تيليغرام بدعم 6 لغات (RU, EN, AR, FR, ES, ZH).</blockquote>\n\n"
        "• 💎 <b>الإيداع:</b> من <code>100 ★</code>\n"
        "• 📈 <b>الاستثمار:</b> <code>300 → 320</code> • <code>500 → 540</code> • <code>700 → 760</code>\n"
        "• 💳 <b>السحب:</b> من <code>500 ★</code> (<code>$6.00</code>) — Binance / USDT (BEP20)\n\n"
        "💰 <b>رصيدك:</b> <code>{stars} ★</code>\n"
        "👇 اضغط <b>💎 Open</b> أو اختر اللغة من <b>🌐 Language</b>."
    ),
    "fr": (
        "💎 <b>Бриллиант (Brilliant)</b> ✨\n"
        "<blockquote>Mini-app Telegram avec 6 langues (RU, EN, AR, FR, ES, ZH).</blockquote>\n\n"
        "• 💎 <b>Dépôt :</b> dès <code>100 ★</code>\n"
        "• 📈 <b>Invest :</b> <code>300 → 320</code> • <code>500 → 540</code> • <code>700 → 760</code>\n"
        "• 💳 <b>Retrait :</b> dès <code>500 ★</code> (<code>$6.00</code>) — Binance / USDT (BEP20)\n\n"
        "💰 <b>Votre solde :</b> <code>{stars} ★</code>\n"
        "👇 Touchez <b>💎 Open</b> ou choisissez la langue via <b>🌐 Language</b>."
    ),
    "es": (
        "💎 <b>Бриллиант (Brilliant)</b> ✨\n"
        "<blockquote>Mini App de Telegram con 6 idiomas (RU, EN, AR, FR, ES, ZH).</blockquote>\n\n"
        "• 💎 <b>Depósito:</b> desde <code>100 ★</code>\n"
        "• 📈 <b>Invertir:</b> <code>300 → 320</code> • <code>500 → 540</code> • <code>700 → 760</code>\n"
        "• 💳 <b>Retiro:</b> desde <code>500 ★</code> (<code>$6.00</code>) — Binance / USDT (BEP20)\n\n"
        "💰 <b>Tu saldo:</b> <code>{stars} ★</code>\n"
        "👇 Pulsa <b>💎 Open</b> o cambia el idioma en <b>🌐 Language</b>."
    ),
    "zh": (
        "💎 <b>Бриллиант (Brilliant)</b> ✨\n"
        "<blockquote>支持 6 种语言的 Telegram 小程序 (RU, EN, AR, FR, ES, ZH)。</blockquote>\n\n"
        "• 💎 <b>充值：</b><code>100 ★</code> 起\n"
        "• 📈 <b>投资：</b><code>300 → 320</code> • <code>500 → 540</code> • <code>700 → 760</code>\n"
        "• 💳 <b>提现：</b><code>500 ★</code> (<code>$6.00</code>) 起 — Binance / USDT (BEP20)\n\n"
        "💰 <b>您的余额：</b><code>{stars} ★</code>\n"
        "👇 点击 <b>💎 Open</b> 或通过 <b>🌐 Language</b> 切换语言。"
    ),
}


def build_webapp_url(lang: str) -> str:
    sep = "&" if "?" in BASE_WEBAPP_URL else "?"
    return f"{BASE_WEBAPP_URL}{sep}lang={lang}"


def main_kb(lang: str = "ru", show_picker: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="💎 Open", web_app=WebAppInfo(url=build_webapp_url(lang))),
            InlineKeyboardButton(text="🌐 Language", callback_data=f"lang_menu:{lang}"),
        ]
    ]
    if show_picker:
        codes = list(LANG_LABELS.keys())
        rows.append([
            InlineKeyboardButton(text=LANG_LABELS[c], callback_data=f"set_lang:{c}")
            for c in codes[:3]
        ])
        rows.append([
            InlineKeyboardButton(text=LANG_LABELS[c], callback_data=f"set_lang:{c}")
            for c in codes[3:]
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def fetch_user_stars(user_id: int) -> int:
    url = f"{API_BASE}/api/balance?user_id={user_id}"
    timeout = aiohttp.ClientTimeout(total=5)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return 0
                data: dict[str, Any] = await resp.json()
                return int(data.get("stars", 0) or 0)
    except Exception:
        return 0


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    user_id = message.from_user.id if message.from_user else 0
    stars = await fetch_user_stars(user_id) if user_id else 0
    await message.answer_photo(
        photo=BANNER_URL,
        caption=CAPTIONS["ru"].format(stars=stars),
        reply_markup=main_kb(lang="ru", show_picker=False),
    )


@router.callback_query(F.data.startswith("lang_menu:"))
async def open_lang_menu(callback: CallbackQuery) -> None:
    current_lang = (callback.data or "lang_menu:ru").split(":", 1)[1]
    if current_lang not in CAPTIONS:
        current_lang = "ru"
    if callback.message:
        await callback.message.edit_reply_markup(
            reply_markup=main_kb(lang=current_lang, show_picker=True)
        )
    await callback.answer()


@router.callback_query(F.data.startswith("set_lang:"))
async def apply_lang(callback: CallbackQuery) -> None:
    chosen = (callback.data or "set_lang:ru").split(":", 1)[1]
    if chosen not in CAPTIONS:
        chosen = "ru"
    user_id = callback.from_user.id if callback.from_user else 0
    stars = await fetch_user_stars(user_id) if user_id else 0
    if callback.message:
        await callback.message.edit_caption(
            caption=CAPTIONS[chosen].format(stars=stars),
            reply_markup=main_kb(lang=chosen, show_picker=False),
        )
    await callback.answer(LANG_LABELS[chosen])


async def main() -> None:
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.include_router(router)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())