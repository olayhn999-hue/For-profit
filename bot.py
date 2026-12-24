import os
import json
import asyncio
from pathlib import Path
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo,
    MenuButtonWebApp,
    LabeledPrice,
    PreCheckoutQuery,
)


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


BOT_TOKEN = require_env("BOT_TOKEN")
WEB_APP_URL = require_env("WEB_APP_URL")
ADMIN_ID_RAW = os.environ.get("ADMIN_ID", "").strip()
ADMIN_ID = int(ADMIN_ID_RAW) if ADMIN_ID_RAW.isdigit() else 0

DATA_FILE = Path("data.json")
STAR_PRICE_USD = 9 / 500
MIN_DEPOSIT = 100
MIN_WITHDRAW = 500

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def load_db() -> dict:
    if DATA_FILE.exists():
        try:
            return json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"users": {}, "withdrawals": {}, "promo_left": 100}


def save_db(db: dict) -> None:
    DATA_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")


def get_user(db: dict, user_id: int) -> dict:
    key = str(user_id)
    if key not in db["users"]:
        db["users"][key] = {"stars": 0, "tasks": {}, "lang": "ru"}
    return db["users"][key]


@dp.message(CommandStart())
async def start_handler(message: types.Message):
    db = load_db()
    user = get_user(db, message.from_user.id)
    save_db(db)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💎 Open", web_app=WebAppInfo(url=WEB_APP_URL))],
        [
            InlineKeyboardButton(text="⭐ 100", callback_data="buy_stars:100"),
            InlineKeyboardButton(text="⭐ 300", callback_data="buy_stars:300"),
            InlineKeyboardButton(text="⭐ 500", callback_data="buy_stars:500"),
        ],
        [InlineKeyboardButton(text="💰 Баланс / Balance", callback_data="my_balance")],
    ])
    text = (
        "💎 <b>Бриллиант</b> — платформа звёзд и инвестиций.\n\n"
        "• Пополнение звёзд от 100 ★ (Telegram Stars)\n"
        "• Задания за подписку: +5 ★\n"
        "• Инвестиции: 300 ★ → 450 ★ (первые 100 пользователей)\n"
        "• Вывод от 500 ★ ($9.00) — ручная проверка (Binance / BEP20)\n\n"
        f"Ваш баланс: <b>{user['stars']} ★</b>"
    )
    await message.answer(text=text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data == "my_balance")
async def cb_balance(callback: types.CallbackQuery):
    db = load_db()
    user = get_user(db, callback.from_user.id)
    usd = user["stars"] * STAR_PRICE_USD
    txt = (
        f"💎 Баланс: <b>{user['stars']} ★</b> (≈ ${usd:.2f})\n"
        f"Осталось мест в акции: <b>{db['promo_left']} / 100</b>"
    )
    await callback.message.answer(txt, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data.startswith("buy_stars:"))
async def cb_buy_stars(callback: types.CallbackQuery):
    amount = int(callback.data.split(":")[1])
    if amount < MIN_DEPOSIT:
        await callback.answer("Минимум 100 ★", show_alert=True)
        return

    await callback.bot.send_invoice(
        chat_id=callback.from_user.id,
        title=f"Бриллиант — {amount} ★",
        description=f"Пополнение баланса на {amount} звёзд",
        payload=f"deposit:{amount}",
        currency="XTR",
        prices=[LabeledPrice(label=f"{amount} ★", amount=amount)],
    )
    await callback.answer()


@dp.pre_checkout_query()
async def pre_checkout_handler(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def successful_payment_handler(message: types.Message):
    payload = message.successful_payment.invoice_payload
    if payload.startswith("deposit:"):
        amount = int(payload.split(":")[1])
        db = load_db()
        user = get_user(db, message.from_user.id)
        user["stars"] += amount
        save_db(db)

        msg = (
            "✅ Пополнение подтверждено! Начислено "
            f"<b>{amount} ★</b>. Баланс: <b>{user['stars']} ★</b>."
        )
        await message.answer(msg, parse_mode="HTML")


@dp.message(lambda m: m.web_app_data is not None)
async def webapp_data_handler(message: types.Message):
    raw = message.web_app_data.data
    try:
        data = json.loads(raw)
    except Exception:
        data = {}

    lang = "en" if data.get("lang") == "en" else "ru"
    req_type = data.get("type", "")
    db = load_db()
    user = get_user(db, message.from_user.id)
    user["lang"] = lang

    if req_type == "deposit_invoice":
        amount = max(MIN_DEPOSIT, int(data.get("stars", MIN_DEPOSIT)))
        save_db(db)
        await message.bot.send_invoice(
            chat_id=message.from_user.id,
            title=f"Бриллиант — {amount} ★",
            description=f"Deposit {amount} stars",
            payload=f"deposit:{amount}",
            currency="XTR",
            prices=[LabeledPrice(label=f"{amount} ★", amount=amount)],
        )
        return

    if req_type == "task":
        task_id = str(data.get("task", ""))
        if task_id and not user["tasks"].get(task_id):
            user["tasks"][task_id] = True
            user["stars"] += 5
            save_db(db)
        await message.answer(
            "Task reward recorded: +5 ★." if lang == "en" else "Награда за задание учтена: +5 ★."
        )
        return

    if req_type == "invest":
        if user["stars"] < 300:
            await message.answer(
                "Not enough stars to invest (300 ★ required)."
                if lang == "en"
                else "Недостаточно звёзд для инвестиций (нужно 300 ★)."
            )
            return
        promo = db["promo_left"] > 0
        ret = 450 if promo else 350
        user["stars"] = user["stars"] - 300 + ret
        if promo:
            db["promo_left"] -= 1
        save_db(db)
        await message.answer(
            f"Investment completed! Credited {ret} ★. Balance: {user['stars']} ★."
            if lang == "en"
            else f"Инвестиция выполнена! Начислено {ret} ★. Баланс: {user['stars']} ★."
        )
        return

    if req_type == "withdraw":
        stars = int(data.get("stars", 0))
        method = str(data.get("method", "")).strip()
        wallet = str(data.get("wallet", "")).strip()

        if stars < MIN_WITHDRAW or not wallet:
            await message.answer(
                "Minimum withdrawal is 500 ★ and wallet is required."
                if lang == "en"
                else "Минимум для вывода 500 ★, укажите кошелёк."
            )
            return

        if user["stars"] < stars:
            await message.answer(
                "Not enough stars on your balance."
                if lang == "en"
                else "Недостаточно звёзд на балансе."
            )
            return

        user["stars"] -= stars
        req_id = str(len(db["withdrawals"]) + 1)
        usd = stars * STAR_PRICE_USD
        db["withdrawals"][req_id] = {
            "user_id": message.from_user.id,
            "username": message.from_user.username or "-",
            "stars": stars,
            "usd": round(usd, 2),
            "method": method,
            "wallet": wallet,
            "lang": lang,
            "status": "pending",
        }
        save_db(db)

        await message.answer(
            f"⏳ Withdrawal #{req_id} for {stars} ★ (${usd:.2f}) is under manual review."
            if lang == "en"
            else f"⏳ Заявка на вывод #{req_id} на {stars} ★ (${usd:.2f}) отправлена на ручную проверку."
        )

        if ADMIN_ID:
            admin_kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Одобрить", callback_data=f"wd_ok:{req_id}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"wd_no:{req_id}"),
            ]])
            admin_text = (
                f"💸 <b>Заявка на вывод #{req_id}</b>\n"
                f"Пользователь: @{message.from_user.username or '-'} (<code>{message.from_user.id}</code>)\n"
                f"Сумма: <b>{stars} ★</b> (≈ ${usd:.2f})\n"
                f"Способ: <b>{method}</b>\n"
                f"Кошелёк: <code>{wallet}</code>"
            )
            await bot.send_message(ADMIN_ID, admin_text, reply_markup=admin_kb, parse_mode="HTML")
        return

    save_db(db)


@dp.callback_query(F.data.startswith(("wd_ok:", "wd_no:")))
async def admin_withdraw_decision(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    action, req_id = callback.data.split(":", 1)
    db = load_db()
    req = db["withdrawals"].get(req_id)
    if not req or req["status"] != "pending":
        await callback.answer("Заявка уже обработана", show_alert=True)
        return

    uid = req["user_id"]
    u_lang = req.get("lang", "ru")

    if action == "wd_ok":
        req["status"] = "approved"
        save_db(db)
        user_msg = (
            f"✅ Withdrawal #{req_id} ({req['stars']} ★ / ${req['usd']:.2f}) approved and sent."
            if u_lang == "en"
            else f"✅ Заявка #{req_id} ({req['stars']} ★ / ${req['usd']:.2f}) одобрена и отправлена."
        )
        await callback.message.edit_text(callback.message.text + "\n\n✅ <b>ОДОБРЕНО</b>", parse_mode="HTML")
    else:
        req["status"] = "rejected"
        user = get_user(db, uid)
        user["stars"] += req["stars"]
        save_db(db)
        user_msg = (
            f"❌ Withdrawal #{req_id} rejected. {req['stars']} ★ returned to your balance."
            if u_lang == "en"
            else f"❌ Заявка #{req_id} отклонена. {req['stars']} ★ возвращены на баланс."
        )
        await callback.message.edit_text(callback.message.text + "\n\n❌ <b>ОТКЛОНЕНО (возврат)</b>", parse_mode="HTML")

    try:
        await bot.send_message(uid, user_msg)
    except Exception:
        pass
    await callback.answer("Готово")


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