import os
import json
import asyncio
from pathlib import Path
from aiohttp import web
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
PORT = int(os.environ.get("PORT", "8080"))

DATA_FILE = Path("data.json")
STAR_PRICE_USD = 9 / 500
MIN_DEPOSIT = 100
MIN_WITHDRAW = 500

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
DB_LOCK = asyncio.Lock()


def load_db() -> dict:
    default_db = {
        "users": {},
        "withdrawals": {},
        "promo_left": 100,
        "invest_500_left": 50,
        "invest_700_left": 20,
    }
    if DATA_FILE.exists():
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                default_db.update({k: v for k, v in data.items() if k in default_db})
                default_db["users"] = data.get("users", {}) if isinstance(data.get("users"), dict) else {}
                default_db["withdrawals"] = data.get("withdrawals", {}) if isinstance(data.get("withdrawals"), dict) else {}
                return default_db
        except Exception:
            pass
    return default_db


def save_db(db: dict) -> None:
    DATA_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")


def get_user(db: dict, user_id: int) -> dict:
    key = str(user_id)
    if key not in db["users"]:
        db["users"][key] = {"stars": 0, "tasks": {}, "investments": [], "lang": "ru"}
    user = db["users"][key]
    user.setdefault("stars", 0)
    user.setdefault("tasks", {})
    user.setdefault("investments", [])
    user.setdefault("lang", "ru")
    return user


def build_stats_payload(db: dict, stars: int) -> dict:
    return {
        "stars": stars,
        "promo_left": int(db.get("promo_left", 100)),
        "invest_500_left": int(db.get("invest_500_left", 50)),
        "invest_700_left": int(db.get("invest_700_left", 20)),
    }


@dp.message(CommandStart())
async def start_handler(message: types.Message):
    async with DB_LOCK:
        db = load_db()
        user = get_user(db, message.from_user.id)
        save_db(db)

        promo_left = int(db.get("promo_left", 100))
        invest_500_left = int(db.get("invest_500_left", 50))
        invest_700_left = int(db.get("invest_700_left", 20))
        stars = int(user["stars"])

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💎 Open", web_app=WebAppInfo(url=WEB_APP_URL))],
    ])
    text = (
        "💎 <b>Добро пожаловать в Бриллиант (Brilliant)</b>\n"
        "Современное мини-приложение внутри Telegram, где вы можете накапливать звёзды, "
        "выполнять простые активности, участвовать в ограниченных инвестиционных пулах и "
        "управлять своим балансом в одном окне.\n\n"
        "<b>Как устроена платформа:</b>\n"
        "• <b>Пополнение (Telegram Stars):</b> мгновенное зачисление от <b>100 ★</b> "
        "прямо внутри приложения без лишних переходов.\n"
        "• <b>Задания:</b> подписки на каналы и страницы с наградой <b>+5 ★</b> за каждое "
        "выполненное задание.\n"
        "• <b>Инвестиции (по порядку):</b>\n"
        f"  – <b>300 ★ → 450 ★</b> (осталось мест: <b>{promo_left}</b>/100, далее 350 ★)\n"
        f"  – <b>500 ★ → 800 ★</b> (осталось мест: <b>{invest_500_left}</b>/50)\n"
        f"  – <b>700 ★ → 1000 ★</b> (осталось мест: <b>{invest_700_left}</b>/20)\n"
        "• <b>Вывод средств:</b> от <b>500 ★ ($9.00)</b> через <b>Binance</b> или "
        "<b>USDT (BEP20)</b> с ручной проверкой администратором и возвратом баланса "
        "при отклонении заявки.\n\n"
        f"Ваш текущий баланс: <b>{stars} ★</b>\n"
        "Нажмите <b>💎 Open</b> ниже, чтобы открыть интерфейс и переключить язык (RU / EN)."
    )
    await message.answer(text=text, reply_markup=keyboard, parse_mode="HTML")


@dp.pre_checkout_query()
async def pre_checkout_handler(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def successful_payment_handler(message: types.Message):
    payment = message.successful_payment
    if payment.currency != "XTR":
        return

    payload = payment.invoice_payload
    parts = payload.split(":")
    if len(parts) >= 2 and parts[0] == "deposit":
        amount = int(parts[1])
        if payment.total_amount != amount:
            return
        uid = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else message.from_user.id

        async with DB_LOCK:
            db = load_db()
            user = get_user(db, uid)
            user["stars"] = int(user["stars"]) + amount
            save_db(db)
            new_balance = int(user["stars"])

        await message.answer(
            f"✅ Пополнение подтверждено! Начислено <b>{amount} ★</b>. Баланс: <b>{new_balance} ★</b>.",
            parse_mode="HTML",
        )


@dp.message(lambda m: m.web_app_data is not None)
async def webapp_data_handler(message: types.Message):
    raw = message.web_app_data.data
    try:
        data = json.loads(raw)
    except Exception:
        data = {}

    lang = "en" if data.get("lang") == "en" else "ru"
    req_type = data.get("type", "")

    async with DB_LOCK:
        db = load_db()
        user = get_user(db, message.from_user.id)
        user["lang"] = lang

        if req_type == "withdraw":
            stars = int(data.get("stars", 0))
            method = str(data.get("method", "")).strip()
            wallet = str(data.get("wallet", "")).strip()

            if stars < MIN_WITHDRAW or not wallet:
                await message.answer(
                    "Minimum withdrawal is 500 ★ and wallet is required."
                    if lang == "en" else "Минимум для вывода 500 ★, укажите кошелёк."
                )
                return

            if int(user["stars"]) < stars:
                await message.answer(
                    "Not enough stars on your balance."
                    if lang == "en" else "Недостаточно звёзд на балансе."
                )
                return

            user["stars"] = int(user["stars"]) - stars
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


@dp.callback_query(F.data.startswith(("wd_ok:", "wd_no:")))
async def admin_withdraw_decision(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Доступ запрещён", show_alert=True)
        return

    action, req_id = callback.data.split(":", 1)
    async with DB_LOCK:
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
            status_suffix = "\n\n✅ <b>ОДОБРЕНО</b>"
        else:
            req["status"] = "rejected"
            user = get_user(db, uid)
            user["stars"] = int(user["stars"]) + int(req["stars"])
            save_db(db)
            user_msg = (
                f"❌ Withdrawal #{req_id} rejected. {req['stars']} ★ returned to your balance."
                if u_lang == "en"
                else f"❌ Заявка #{req_id} отклонена. {req['stars']} ★ возвращены на баланс."
            )
            status_suffix = "\n\n❌ <b>ОТКЛОНЕНО (возврат)</b>"

    await callback.message.edit_text((callback.message.text or "") + status_suffix, parse_mode="HTML")
    try:
        await bot.send_message(uid, user_msg)
    except Exception:
        pass
    await callback.answer("Готово")


@web.middleware
async def cors_middleware(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "POST, GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


async def create_invoice_api(request: web.Request):
    body = await request.json()
    stars = int(body.get("stars", MIN_DEPOSIT))
    user_id = int(body.get("user_id", 0))
    if stars < MIN_DEPOSIT:
        return web.json_response({"error": "min_100"}, status=400)

    link = await bot.create_invoice_link(
        title=f"Бриллиант — {stars} ★",
        description=f"Пополнение баланса на {stars} звёзд",
        payload=f"deposit:{stars}:{user_id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=f"{stars} ★", amount=stars)],
    )
    return web.json_response({"invoice_link": link})


async def user_balance_api(request: web.Request):
    uid = request.query.get("user_id", "0")
    async with DB_LOCK:
        db = load_db()
        user = get_user(db, int(uid)) if uid.isdigit() else {"stars": 0}
        payload = build_stats_payload(db, int(user["stars"]))
    return web.json_response(payload)


async def invest_api(request: web.Request):
    body = await request.json()
    plan = str(body.get("plan", "")).strip()
    user_id = int(body.get("user_id", 0))
    if user_id <= 0 or plan not in {"300", "500", "700"}:
        return web.json_response({"error": "invalid_request"}, status=400)

    async with DB_LOCK:
        db = load_db()
        user = get_user(db, user_id)
        balance = int(user["stars"])

        if plan == "300":
            cost = 300
            if balance < cost:
                return web.json_response({"error": "insufficient_stars"}, status=400)
            promo_left = int(db.get("promo_left", 100))
            if promo_left > 0:
                reward = 450
                db["promo_left"] = promo_left - 1
                tier = "promo_450"
            else:
                reward = 350
                tier = "standard_350"
        elif plan == "500":
            cost = 500
            left = int(db.get("invest_500_left", 50))
            if left <= 0:
                return web.json_response({"error": "sold_out"}, status=400)
            if balance < cost:
                return web.json_response({"error": "insufficient_stars"}, status=400)
            reward = 800
            db["invest_500_left"] = left - 1
            tier = "pool_800"
        else:
            cost = 700
            left = int(db.get("invest_700_left", 20))
            if left <= 0:
                return web.json_response({"error": "sold_out"}, status=400)
            if balance < cost:
                return web.json_response({"error": "insufficient_stars"}, status=400)
            reward = 1000
            db["invest_700_left"] = left - 1
            tier = "pool_1000"

        user["stars"] = balance - cost + reward
        user["investments"].append({
            "plan": cost,
            "reward": reward,
            "tier": tier,
        })
        save_db(db)
        payload = build_stats_payload(db, int(user["stars"]))
        payload["reward"] = reward
        payload["tier"] = tier

    return web.json_response(payload)


async def main():
    await bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(
            text="Open",
            web_app=WebAppInfo(url=WEB_APP_URL),
        )
    )

    app = web.Application(middlewares=[cors_middleware])
    app.router.add_post("/api/invoice", create_invoice_api)
    app.router.add_get("/api/balance", user_balance_api)
    app.router.add_post("/api/invest", invest_api)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    print(f"Бот Бриллиант запущен (API on :{PORT})...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())