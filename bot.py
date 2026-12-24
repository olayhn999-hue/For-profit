import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    MenuButtonWebApp,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("brilliant_bot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is required.")

WEB_APP_URL = os.getenv(
    "WEB_APP_URL",
    "https://olayhn999-hue.github.io/For-profit/?v=6",
).strip()

DATA_FILE = Path(os.getenv("DATA_FILE", "data.json"))
PORT = int(os.getenv("PORT", "8080"))
ALLOW_DEV_NO_INITDATA = os.getenv("ALLOW_DEV_NO_INITDATA", "0").strip() == "1"
INITDATA_MAX_AGE_SECONDS = 24 * 3600

ADMIN_IDS: List[int] = []
for raw_id in os.getenv("ADMIN_IDS", "").split(","):
    raw_id = raw_id.strip()
    if raw_id.isdigit():
        ADMIN_IDS.append(int(raw_id))

VIP_DURATION_SECONDS = 7 * 24 * 3600
VIP_PRICE_USD = 1.99
MIN_DEPOSIT_STARS = 100
MIN_WITHDRAW_STARS = 500
RATE_REGULAR_PER_500 = 6.00
RATE_VIP_PER_500 = 6.40
DAILY_DROP_COOLDOWN_SECONDS = 24 * 3600

INVEST_PLANS = {
    "300": {"cost": 300, "pool_key": "promo_left", "default_reward": 320, "promo_reward": 320, "vip_bonus_xp": 150},
    "500": {"cost": 500, "pool_key": "invest_500_left", "default_reward": 500, "promo_reward": 540, "vip_bonus_xp": 350},
    "700": {"cost": 700, "pool_key": "invest_700_left", "default_reward": 700, "promo_reward": 760, "vip_bonus_xp": 600},
}

TASKS_CATALOG: Dict[str, Dict[str, Any]] = {
    "tg_sponsor_1": {
        "id": "tg_sponsor_1",
        "platform": "TG",
        "chat_id": os.getenv("SPONSOR_TG_CHAT_ID", ""),
        "reward": 5,
        "min_seconds": 10,
        "max_claims": 5000,
    },
    "yt_partner_1": {
        "id": "yt_partner_1",
        "platform": "YT",
        "chat_id": "",
        "reward": 3,
        "min_seconds": 20,
        "max_claims": 5000,
    },
    "x_partner_1": {
        "id": "x_partner_1",
        "platform": "X",
        "chat_id": "",
        "reward": 3,
        "min_seconds": 15,
        "max_claims": 5000,
    },
    "fb_partner_1": {
        "id": "fb_partner_1",
        "platform": "FB",
        "chat_id": "",
        "reward": 3,
        "min_seconds": 15,
        "max_claims": 5000,
    },
    "ig_partner_1": {
        "id": "ig_partner_1",
        "platform": "IG",
        "chat_id": "",
        "reward": 3,
        "min_seconds": 15,
        "max_claims": 5000,
    },
}

STATE_LOCK = asyncio.Lock()


def now_ts() -> int:
    return int(time.time())


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def normalize_wallet(wallet: str) -> str:
    return " ".join(wallet.strip().lower().split())


def calc_withdraw_usd(stars: int, is_vip: bool) -> float:
    rate = RATE_VIP_PER_500 if is_vip else RATE_REGULAR_PER_500
    return round((stars / 500.0) * rate, 2)


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def verify_telegram_init_data(init_data: str) -> Optional[Dict[str, Any]]:
    if not init_data:
        return None
    params = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = params.pop("hash", "")
    if not received_hash:
        return None

    data_check_string = "\n".join(f"{k}={params[k]}" for k in sorted(params.keys()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    try:
        auth_date = int(params.get("auth_date", "0"))
    except ValueError:
        return None
    if auth_date <= 0 or (now_ts() - auth_date) > INITDATA_MAX_AGE_SECONDS:
        return None

    user_raw = params.get("user", "")
    if not user_raw:
        return None
    try:
        user_obj = json.loads(user_raw)
        if not isinstance(user_obj, dict) or "id" not in user_obj:
            return None
        return user_obj
    except Exception:
        return None


def resolve_verified_user_id(
    request: web.Request,
    body: Optional[Dict[str, Any]] = None,
    allow_public_read: bool = False,
) -> Optional[int]:
    init_data = (
        request.headers.get("X-Telegram-Init-Data")
        or (body.get("init_data") if isinstance(body, dict) else "")
        or ""
    ).strip()

    user_obj = verify_telegram_init_data(init_data)
    if user_obj is not None:
        return int(user_obj["id"])

    if ALLOW_DEV_NO_INITDATA:
        if body and body.get("user_id"):
            return int(body["user_id"])
        q_uid = request.query.get("user_id")
        if q_uid and q_uid.isdigit():
            return int(q_uid)

    if allow_public_read:
        q_uid = request.query.get("user_id", "0")
        if q_uid.isdigit() and int(q_uid) == 0:
            return 0
    return None


def default_data() -> Dict[str, Any]:
    return {
        "users": {},
        "pools": {
            "promo_left": 100,
            "invest_500_left": 50,
            "invest_700_left": 20,
        },
        "task_claims": {k: 0 for k in TASKS_CATALOG},
        "charges": {},
        "banned_wallets": {},
        "withdrawals": [],
    }


def load_data() -> Dict[str, Any]:
    base = default_data()
    if not DATA_FILE.exists():
        return base
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, val in base.items():
                if key not in raw or not isinstance(raw[key], type(val)):
                    raw[key] = val
            for p_key, p_val in base["pools"].items():
                raw["pools"].setdefault(p_key, p_val)
            return raw
    except Exception as exc:
        logger.error("Failed to load %s: %s", DATA_FILE, exc)
    return base


def save_data(data: Dict[str, Any]) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = DATA_FILE.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, DATA_FILE)


def get_user(data: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    key = str(user_id)
    users = data["users"]
    if key not in users:
        users[key] = {
            "stars": 0,
            "xp": 0,
            "vip_until": 0,
            "flagged": False,
            "flag_reason": "",
            "last_deposit_ts": 0,
            "last_daily_drop_ts": 0,
            "streak_count": 0,
            "last_streak_day": "",
            "completed_tasks": [],
            "task_starts": {},
            "transactions": [],
            "lang": "ru",
        }
    u = users[key]
    u.setdefault("stars", 0)
    u.setdefault("xp", 0)
    u.setdefault("vip_until", 0)
    u.setdefault("flagged", False)
    u.setdefault("flag_reason", "")
    u.setdefault("last_deposit_ts", 0)
    u.setdefault("last_daily_drop_ts", 0)
    u.setdefault("streak_count", 0)
    u.setdefault("last_streak_day", "")
    u.setdefault("completed_tasks", [])
    u.setdefault("task_starts", {})
    u.setdefault("transactions", [])
    u.setdefault("lang", "ru")
    return u


def is_user_vip(user: Dict[str, Any], ts: Optional[int] = None) -> bool:
    t = now_ts() if ts is None else ts
    return int(user.get("vip_until", 0)) > t


def append_user_tx(
    user: Dict[str, Any],
    tx_id: str,
    tx_type: str,
    amount_str: str,
    detail: str,
    status: str,
) -> None:
    txs: List[Dict[str, Any]] = user["transactions"]
    for item in txs:
        if item.get("id") == tx_id:
            item["status"] = status
            item["detail"] = detail
            item["updated_at"] = now_iso()
            return
    txs.insert(
        0,
        {
            "id": tx_id,
            "type": tx_type,
            "amount": amount_str,
            "detail": detail,
            "status": status,
            "time": now_iso(),
        },
    )
    user["transactions"] = txs[:40]


def user_payload(data: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    u = get_user(data, user_id)
    ts = now_ts()
    vip_active = is_user_vip(u, ts)
    return {
        "user_id": user_id,
        "is_admin": is_admin(user_id),
        "stars": int(u["stars"]),
        "xp": int(u["xp"]),
        "is_vip": vip_active,
        "vip_until": int(u["vip_until"]),
        "vip_price_usd": VIP_PRICE_USD,
        "vip_days": 7,
        "flagged": bool(u["flagged"]),
        "streak_count": int(u["streak_count"]),
        "daily_drop_ready": (ts - int(u["last_daily_drop_ts"])) >= DAILY_DROP_COOLDOWN_SECONDS,
        "withdraw_rate_per_500": RATE_VIP_PER_500 if vip_active else RATE_REGULAR_PER_500,
        "promo_left": int(data["pools"]["promo_left"]),
        "invest_500_left": int(data["pools"]["invest_500_left"]),
        "invest_700_left": int(data["pools"]["invest_700_left"]),
        "completed_tasks": list(u["completed_tasks"]),
        "transactions": list(u["transactions"][:25]),
    }


async def notify_admins(text: str, reply_markup: Optional[InlineKeyboardMarkup] = None) -> None:
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text, reply_markup=reply_markup, parse_mode="HTML")
        except Exception:
            pass


bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    user_id = message.from_user.id if message.from_user else 0
    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        save_data(data)

    vip_active = is_user_vip(u)
    rate_txt = "$6.40" if vip_active else "$6.00"
    vip_line = "\n👑 <b>VIP активен (7 дней)</b>" if vip_active else ""

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💎 Open", web_app=WebAppInfo(url=WEB_APP_URL))]
        ]
    )
    text = (
        "💎 <b>Добро пожаловать в Бриллиант (Brilliant)</b>\n"
        "Мини-приложение внутри Telegram с поддержкой 6 языков (RU, EN, AR, FR, ES, ZH).\n\n"
        "<b>Как устроена платформа:</b>\n"
        "• <b>Пополнение:</b> от 100 ★ в Telegram Stars.\n"
        "• <b>Задания:</b> активности и подписки с наградами.\n"
        "• <b>Инвестиции:</b>\n"
        f"  – 300 ★ → 320 ★ (осталось: {data['pools']['promo_left']}/100)\n"
        f"  – 500 ★ → 540 ★ (осталось: {data['pools']['invest_500_left']}/50)\n"
        f"  – 700 ★ → 760 ★ (осталось: {data['pools']['invest_700_left']}/20)\n"
        f"• <b>Вывод:</b> от 500 ★ ({rate_txt}) через Binance или USDT (BEP20) с ручной проверкой.\n\n"
        f"Ваш баланс: <b>{int(u['stars'])} ★</b>{vip_line}\n"
        "Нажмите <b>💎 Open</b>, чтобы открыть интерфейс."
    )
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def on_successful_payment(message: Message) -> None:
    sp = message.successful_payment
    if not sp or not message.from_user:
        return
    user_id = message.from_user.id
    stars = int(sp.total_amount)
    charge_id = sp.telegram_payment_charge_id

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        if charge_id in data["charges"]:
            return
        u["stars"] = int(u["stars"]) + stars
        u["last_deposit_ts"] = now_ts()
        data["charges"][charge_id] = {
            "user_id": user_id,
            "stars": stars,
            "refunded": False,
            "ts": now_ts(),
        }
        append_user_tx(u, f"dep_{charge_id[:12]}", "deposit", f"+{stars} ★", "Telegram Stars", "done")
        save_data(data)

    await message.answer(f"✅ Зачислено +{stars} ★ на баланс.")


@router.message(F.refunded_payment)
async def on_refunded_payment(message: Message) -> None:
    rp = message.refunded_payment
    if not rp:
        return
    charge_id = rp.telegram_payment_charge_id
    refunded_user_id: Optional[int] = None
    deducted_stars = 0

    async with STATE_LOCK:
        data = load_data()
        rec = data["charges"].get(charge_id)
        if rec and not rec.get("refunded"):
            rec["refunded"] = True
            refunded_user_id = int(rec["user_id"])
            deducted_stars = int(rec["stars"])
            u = get_user(data, refunded_user_id)
            u["stars"] = int(u["stars"]) - deducted_stars
            u["flagged"] = True
            u["flag_reason"] = f"refund:{charge_id}"
            for wd in data["withdrawals"]:
                if int(wd["user_id"]) == refunded_user_id and wd["status"] == "pending":
                    wd["status"] = "rejected"
                    wd["admin_note"] = "refund_detected"
                    append_user_tx(u, wd["id"], "withdraw", f"-{wd['stars']} ★", wd["wallet"], "rejected")
            save_data(data)

    await notify_admins(
        f"🚨 <b>Refund обнаружен</b>\nUser: <code>{refunded_user_id}</code>\n"
        f"Stars: -{deducted_stars} ★\nАккаунт заморожен, заявки отменены."
    )


async def create_withdraw_record(
    user_id: int,
    stars: int,
    method: str,
    wallet: str,
    lang: str = "ru",
) -> Dict[str, Any]:
    stars = int(stars)
    wallet = wallet.strip()
    wallet_key = normalize_wallet(wallet)

    if stars < MIN_WITHDRAW_STARS or not wallet_key:
        return {"ok": False, "error": "invalid_input"}

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        ts = now_ts()
        vip_active = is_user_vip(u, ts)

        banned_entry = data["banned_wallets"].get(wallet_key)
        if banned_entry:
            banned_entry["attempts"] = int(banned_entry.get("attempts", 0)) + 1
            banned_entry["last_user_id"] = user_id
            banned_entry["last_attempt_ts"] = ts
            u["flagged"] = True
            u["flag_reason"] = "banned_wallet_repeat"
            save_data(data)
            await notify_admins(
                f"🚫 <b>Повтор заблокированного кошелька</b>\nUser: <code>{user_id}</code>\n"
                f"Wallet: <code>{wallet}</code>\nПопыток: {banned_entry['attempts']}"
            )
            return {"ok": False, "error": "wallet_banned"}

        if u["flagged"]:
            return {"ok": False, "error": "account_flagged"}

        if int(u["stars"]) < stars:
            return {"ok": False, "error": "insufficient_balance"}

        usd_amount = calc_withdraw_usd(stars, vip_active)
        wd_id = f"wd_{uuid.uuid4().hex[:10]}"
        u["stars"] = int(u["stars"]) - stars
        u["lang"] = lang

        wd_record = {
            "id": wd_id,
            "user_id": user_id,
            "stars": stars,
            "usd": usd_amount,
            "method": method,
            "wallet": wallet,
            "wallet_key": wallet_key,
            "is_vip": vip_active,
            "status": "pending",
            "created_ts": ts,
            "created_at": now_iso(),
            "paid_at": "",
            "admin_note": "",
        }
        data["withdrawals"].append(wd_record)
        append_user_tx(u, wd_id, "withdraw", f"-{stars} ★ (${usd_amount:.2f})", f"{method} • {wallet}", "pending")
        save_data(data)

    queue_label = "👑 VIP" if vip_active else "👤 Regular"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Pay", callback_data=f"wd_pay:{wd_id}"),
                InlineKeyboardButton(text="❌ Reject", callback_data=f"wd_rej:{wd_id}"),
                InlineKeyboardButton(text="🚫 Ban", callback_data=f"wd_ban:{wd_id}"),
            ]
        ]
    )
    await notify_admins(
        f"💳 <b>Новая заявка ({queue_label})</b>\n"
        f"ID: <code>{wd_id}</code>\n"
        f"User: <code>{user_id}</code>\n"
        f"Сумма: <b>{stars} ★</b> = <b>${usd_amount:.2f}</b>\n"
        f"Метод: {method}\n"
        f"Кошелёк: <code>{wallet}</code>\n"
        f"Дата: {wd_record['created_at']}",
        reply_markup=kb,
    )
    return {"ok": True, "withdrawal": wd_record}


@router.message(F.web_app_data)
async def on_web_app_data(message: Message) -> None:
    if not message.from_user or not message.web_app_data:
        return
    user_id = message.from_user.id
    try:
        payload = json.loads(message.web_app_data.data)
    except Exception:
        return

    if payload.get("type") == "withdraw":
        res = await create_withdraw_record(
            user_id=user_id,
            stars=int(payload.get("stars", 0)),
            method=str(payload.get("method", "Binance")),
            wallet=str(payload.get("wallet", "")),
            lang=str(payload.get("lang", "ru")),
        )
        if not res.get("ok"):
            err = res.get("error")
            if err == "insufficient_balance":
                msg = "❌ Недостаточно звёзд на балансе."
            elif err in ("wallet_banned", "account_flagged"):
                msg = "❌ Заявка отклонена. Обратитесь в поддержку."
            else:
                msg = "❌ Проверьте сумму (от 500 ★) и кошелёк."
            await message.answer(msg)
            return

        wd = res["withdrawal"]
        await message.answer(
            f"⏳ Заявка <code>{wd['id']}</code> отправлена на проверку.\n"
            f"Сумма: <b>{wd['stars']} ★</b> (${wd['usd']:.2f})",
            parse_mode="HTML",
        )


def format_queue_message(data: Dict[str, Any], vip_only: bool) -> str:
    pending = [
        w for w in data["withdrawals"]
        if w["status"] == "pending" and bool(w.get("is_vip")) is vip_only
    ]
    pending.sort(key=lambda x: int(x.get("created_ts", 0)))
    title = "👑 <b>Очередь VIP (по дате)</b>" if vip_only else "👤 <b>Обычная очередь (по дате)</b>"
    if not pending:
        return f"{title}\nЗаявок нет."
    lines = [title]
    for w in pending[:15]:
        warn = " ⚠️" if normalize_wallet(w["wallet"]) in data["banned_wallets"] else ""
        lines.append(
            f"• <code>{w['id']}</code> | u:<code>{w['user_id']}</code> | "
            f"<b>{w['stars']} ★</b> (${w['usd']:.2f}) | <code>{w['wallet']}</code>{warn} | {w['created_at']}"
        )
    return "\n".join(lines)


@router.message(F.text == "/admin")
async def cmd_admin(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    async with STATE_LOCK:
        data = load_data()
    vip_pending = sum(1 for w in data["withdrawals"] if w["status"] == "pending" and w.get("is_vip"))
    reg_pending = sum(1 for w in data["withdrawals"] if w["status"] == "pending" and not w.get("is_vip"))
    paid_list = [w for w in data["withdrawals"] if w["status"] == "paid"]
    paid_usd = sum(float(w.get("usd", 0.0)) for w in paid_list)
    banned_cnt = len(data["banned_wallets"])
    await message.answer(
        "🛡️ <b>Панель администратора</b>\n"
        f"👑 VIP в очереди: <b>{vip_pending}</b>\n"
        f"👤 Обычных в очереди: <b>{reg_pending}</b>\n"
        f"✅ Выплачено: <b>{len(paid_list)}</b> (${paid_usd:.2f})\n"
        f"🚫 Кошельков в бане: <b>{banned_cnt}</b>\n\n"
        "Команды: /queues • /paid • /banned",
        parse_mode="HTML",
    )


@router.message(F.text == "/queues")
async def cmd_queues(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    async with STATE_LOCK:
        data = load_data()
    await message.answer(format_queue_message(data, True), parse_mode="HTML")
    await message.answer(format_queue_message(data, False), parse_mode="HTML")


@router.message(F.text == "/paid")
async def cmd_paid(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    async with STATE_LOCK:
        data = load_data()
    paid = [w for w in data["withdrawals"] if w["status"] == "paid"]
    paid.sort(key=lambda x: int(x.get("created_ts", 0)), reverse=True)
    if not paid:
        await message.answer("✅ Выплаченных заявок пока нет.")
        return
    total_usd = sum(float(w.get("usd", 0.0)) for w in paid)
    lines = [f"✅ <b>Выплачено (всего ${total_usd:.2f})</b>"]
    for w in paid[:20]:
        tag = "👑" if w.get("is_vip") else "👤"
        lines.append(
            f"{tag} <code>{w['id']}</code> | u:<code>{w['user_id']}</code> | "
            f"${w['usd']:.2f} | <code>{w['wallet']}</code> | {w.get('paid_at') or w['created_at']}"
        )
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(F.text == "/banned")
async def cmd_banned(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    async with STATE_LOCK:
        data = load_data()
    bw = data["banned_wallets"]
    if not bw:
        await message.answer("🚫 Заблокированных кошельков нет.")
        return
    lines = ["🚫 <b>Заблокированные кошельки</b>"]
    for k, info in list(bw.items())[:30]:
        lines.append(
            f"• <code>{info.get('wallet', k)}</code> | попыток: {info.get('attempts', 1)} | "
            f"last user: <code>{info.get('last_user_id', 0)}</code>"
        )
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.callback_query(F.data.startswith("wd_"))
async def on_wd_callback(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Forbidden", show_alert=True)
        return
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        return
    action, wd_id = parts

    notify_user_id: Optional[int] = None
    notify_text = ""

    async with STATE_LOCK:
        data = load_data()
        target = next((w for w in data["withdrawals"] if w["id"] == wd_id), None)
        if not target:
            await callback.answer("Not found", show_alert=True)
            return

        uid = int(target["user_id"])
        u = get_user(data, uid)
        wallet_key = normalize_wallet(target["wallet"])

        if action == "wd_pay":
            target["status"] = "paid"
            target["paid_at"] = now_iso()
            append_user_tx(u, wd_id, "withdraw", f"-{target['stars']} ★ (${target['usd']:.2f})", target["wallet"], "paid")
            notify_user_id = uid
            notify_text = f"✅ Вывод <code>{wd_id}</code> (${target['usd']:.2f}) оплачен."
            status_msg = "Paid"
        elif action == "wd_rej":
            if target["status"] == "pending":
                u["stars"] = int(u["stars"]) + int(target["stars"])
            target["status"] = "rejected"
            append_user_tx(u, wd_id, "withdraw", f"-{target['stars']} ★", target["wallet"], "rejected")
            notify_user_id = uid
            notify_text = f"❌ Вывод <code>{wd_id}</code> отклонён, звёзды возвращены."
            status_msg = "Rejected"
        elif action == "wd_ban":
            if target["status"] == "pending":
                u["stars"] = int(u["stars"]) + int(target["stars"])
            target["status"] = "rejected"
            u["flagged"] = True
            u["flag_reason"] = "banned_wallet"
            data["banned_wallets"][wallet_key] = {
                "wallet": target["wallet"],
                "banned_at": now_iso(),
                "last_user_id": uid,
                "last_attempt_ts": now_ts(),
                "attempts": int(data["banned_wallets"].get(wallet_key, {}).get("attempts", 0)) + 1,
            }
            append_user_tx(u, wd_id, "withdraw", f"-{target['stars']} ★", target["wallet"], "rejected")
            status_msg = "Banned"
        else:
            return

        save_data(data)

    if notify_user_id and notify_text:
        try:
            await bot.send_message(notify_user_id, notify_text, parse_mode="HTML")
        except Exception:
            pass

    if callback.message:
        try:
            await callback.message.edit_text(
                (callback.message.text or "") + f"\n\n<b>Статус: {status_msg}</b>",
                parse_mode="HTML",
            )
        except Exception:
            pass
    await callback.answer(status_msg)


async def api_balance(request: web.Request) -> web.Response:
    user_id = resolve_verified_user_id(request, allow_public_read=True)
    if user_id is None:
        return web.json_response({"error": "unauthorized"}, status=401)
    async with STATE_LOCK:
        data = load_data()
        payload = user_payload(data, user_id)
    return web.json_response(payload)


async def api_admin_queues(request: web.Request) -> web.Response:
    user_id = resolve_verified_user_id(request)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)
    if not is_admin(user_id):
        return web.json_response({"error": "forbidden"}, status=403)
    async with STATE_LOCK:
        data = load_data()
        vip_pending = [w for w in data["withdrawals"] if w["status"] == "pending" and w.get("is_vip")]
        reg_pending = [w for w in data["withdrawals"] if w["status"] == "pending" and not w.get("is_vip")]
        vip_pending.sort(key=lambda x: int(x.get("created_ts", 0)))
        reg_pending.sort(key=lambda x: int(x.get("created_ts", 0)))
        return web.json_response({
            "vip_pending": vip_pending[:30],
            "regular_pending": reg_pending[:30],
            "banned_count": len(data["banned_wallets"]),
        })


async def api_invoice(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    user_id = resolve_verified_user_id(request, body=body)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    stars = int(body.get("stars", 0))
    if stars < MIN_DEPOSIT_STARS:
        return web.json_response({"error": "invalid_amount"}, status=400)

    link = await bot.create_invoice_link(
        title="Бриллиант — Stars",
        description=f"Deposit {stars} Telegram Stars",
        payload=f"dep:{user_id}:{stars}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=f"{stars} Stars", amount=stars)],
    )
    return web.json_response({"invoice_link": link})


async def api_invest(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    user_id = resolve_verified_user_id(request, body=body)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    plan_key = str(body.get("plan", ""))
    plan = INVEST_PLANS.get(plan_key)
    if not plan:
        return web.json_response({"error": "invalid_plan"}, status=400)

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        pool_key = plan["pool_key"]
        pool_left = int(data["pools"].get(pool_key, 0))
        if pool_left <= 0:
            return web.json_response({"error": "sold_out"}, status=409)

        cost = int(plan["cost"])
        if int(u["stars"]) < cost:
            return web.json_response({"error": "insufficient_balance"}, status=400)

        reward = int(plan["promo_reward"] if pool_left > 0 else plan["default_reward"])
        xp_gain = int(plan["vip_bonus_xp"]) * (2 if is_user_vip(u) else 1)

        u["stars"] = int(u["stars"]) - cost + reward
        u["xp"] = int(u["xp"]) + xp_gain
        data["pools"][pool_key] = pool_left - 1

        append_user_tx(u, f"inv_{uuid.uuid4().hex[:8]}", "invest", f"+{reward} ★", f"Plan {cost} ★ (+{xp_gain} XP)", "done")
        save_data(data)
        payload = user_payload(data, user_id)
        payload["reward"] = reward
        payload["xp_gain"] = xp_gain

    return web.json_response(payload)


async def api_task_start(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    user_id = resolve_verified_user_id(request, body=body)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    task_id = str(body.get("task_id", ""))
    if task_id not in TASKS_CATALOG:
        return web.json_response({"error": "invalid_task"}, status=400)

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        u["task_starts"][task_id] = now_ts()
        save_data(data)

    return web.json_response({"ok": True, "started_at": now_ts()})


async def api_task_verify(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    user_id = resolve_verified_user_id(request, body=body)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    task_id = str(body.get("task_id", ""))
    task = TASKS_CATALOG.get(task_id)
    if not task:
        return web.json_response({"error": "invalid_task"}, status=400)

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        if task_id in u["completed_tasks"]:
            return web.json_response({"error": "already_claimed"}, status=409)

        claims = int(data["task_claims"].get(task_id, 0))
        if claims >= int(task["max_claims"]):
            return web.json_response({"error": "task_full"}, status=409)

        started_at = int(u["task_starts"].get(task_id, 0))
        elapsed = now_ts() - started_at
        if task["platform"] != "TG" and (started_at <= 0 or elapsed < int(task["min_seconds"])):
            return web.json_response(
                {"error": "too_fast", "wait_seconds": max(1, int(task["min_seconds"]) - elapsed)},
                status=429,
            )

    if task["platform"] == "TG" and task.get("chat_id"):
        try:
            member = await bot.get_chat_member(chat_id=task["chat_id"], user_id=user_id)
            if member.status not in ("member", "administrator", "creator"):
                return web.json_response({"error": "not_subscribed"}, status=403)
        except Exception:
            return web.json_response({"error": "check_failed"}, status=400)

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        if task_id in u["completed_tasks"]:
            return web.json_response({"error": "already_claimed"}, status=409)

        base_reward = int(task["reward"])
        boosted_reward = base_reward + (1 if is_user_vip(u) else 0)
        u["stars"] = int(u["stars"]) + boosted_reward
        u["xp"] = int(u["xp"]) + 10
        u["completed_tasks"].append(task_id)
        data["task_claims"][task_id] = int(data["task_claims"].get(task_id, 0)) + 1

        append_user_tx(u, f"tsk_{task_id}_{uuid.uuid4().hex[:6]}", "task", f"+{boosted_reward} ★", task["platform"], "done")
        save_data(data)
        payload = user_payload(data, user_id)
        payload["reward"] = boosted_reward

    return web.json_response(payload)


async def api_daily_drop(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    user_id = resolve_verified_user_id(request, body=body)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        ts = now_ts()
        if (ts - int(u["last_daily_drop_ts"])) < DAILY_DROP_COOLDOWN_SECONDS:
            return web.json_response({"error": "cooldown"}, status=429)

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        yesterday = datetime.fromtimestamp(ts - 86400, tz=timezone.utc).strftime("%Y-%m-%d")
        if u["last_streak_day"] == yesterday:
            u["streak_count"] = int(u["streak_count"]) + 1
        elif u["last_streak_day"] != today:
            u["streak_count"] = 1
        u["last_streak_day"] = today
        u["last_daily_drop_ts"] = ts

        xp_reward = 25 + min(int(u["streak_count"]) * 5, 50)
        u["xp"] = int(u["xp"]) + xp_reward

        append_user_tx(u, f"drp_{uuid.uuid4().hex[:8]}", "drop", f"+{xp_reward} XP", f"Streak {u['streak_count']}d", "done")
        save_data(data)
        payload = user_payload(data, user_id)
        payload["xp_reward"] = xp_reward

    return web.json_response(payload)


async def api_vip_activate(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    user_id = resolve_verified_user_id(request, body=body)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    purchase_token = str(body.get("purchase_token", "")).strip()
    if not purchase_token:
        return web.json_response({"error": "verification_required"}, status=400)

    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        ts = now_ts()
        current_until = max(int(u["vip_until"]), ts)
        u["vip_until"] = current_until + VIP_DURATION_SECONDS
        append_user_tx(u, f"vip_{uuid.uuid4().hex[:8]}", "vip", "VIP 7d", "Google Play $1.99", "done")
        save_data(data)
        payload = user_payload(data, user_id)

    return web.json_response(payload)


async def api_withdraw_create(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    user_id = resolve_verified_user_id(request, body=body)
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    res = await create_withdraw_record(
        user_id=user_id,
        stars=int(body.get("stars", 0)),
        method=str(body.get("method", "Binance")),
        wallet=str(body.get("wallet", "")),
        lang=str(body.get("lang", "ru")),
    )
    if not res.get("ok"):
        return web.json_response(res, status=400)
    return web.json_response(res)


@web.middleware
async def cors_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data"
    return resp


async def main() -> None:
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Open", web_app=WebAppInfo(url=WEB_APP_URL))
        )
    except Exception as exc:
        logger.warning("Menu button setup skipped: %s", exc)

    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/api/balance", api_balance)
    app.router.add_get("/api/admin/queues", api_admin_queues)
    app.router.add_post("/api/invoice", api_invoice)
    app.router.add_post("/api/invest", api_invest)
    app.router.add_post("/api/task/start", api_task_start)
    app.router.add_post("/api/tasks/verify", api_task_verify)
    app.router.add_post("/api/daily-drop", api_daily_drop)
    app.router.add_post("/api/vip/activate", api_vip_activate)
    app.router.add_post("/api/withdraw", api_withdraw_create)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info("HTTP API listening on 0.0.0.0:%s", PORT)

    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())