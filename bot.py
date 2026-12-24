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
    "https://olayhn999-hue.github.io/For-profit/?v=8",
).strip()
START_IMAGE_URL = os.getenv("START_IMAGE_URL", "").strip()
CRYPTO_BEP20_ADDRESS = os.getenv(
    "CRYPTO_BEP20_ADDRESS",
    "0x000000000000000000000000000000000000dEaD",
).strip()
BINANCE_PAY_ID = os.getenv("BINANCE_PAY_ID", "123456789").strip()

DATA_FILE = Path(os.getenv("DATA_FILE", "data.json"))
PORT = int(os.getenv("PORT", "8080"))
ALLOW_DEV_NO_INITDATA = os.getenv("ALLOW_DEV_NO_INITDATA", "0").strip() == "1"
INITDATA_MAX_AGE_SECONDS = 24 * 3600

ADMIN_IDS: List[int] = [
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()
]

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
    "tg_sponsor_1": {"id": "tg_sponsor_1", "platform": "TG", "chat_id": os.getenv("SPONSOR_TG_CHAT_ID", ""), "reward": 5, "min_seconds": 10, "max_claims": 5000},
    "yt_partner_1": {"id": "yt_partner_1", "platform": "YT", "chat_id": "", "reward": 3, "min_seconds": 20, "max_claims": 5000},
    "x_partner_1": {"id": "x_partner_1", "platform": "X", "chat_id": "", "reward": 3, "min_seconds": 15, "max_claims": 5000},
    "fb_partner_1": {"id": "fb_partner_1", "platform": "FB", "chat_id": "", "reward": 3, "min_seconds": 15, "max_claims": 5000},
    "ig_partner_1": {"id": "ig_partner_1", "platform": "IG", "chat_id": "", "reward": 3, "min_seconds": 15, "max_claims": 5000},
}

STATE_LOCK = asyncio.Lock()


def now_ts() -> int:
    return int(time.time())


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def normalize_wallet(wallet: str) -> str:
    return " ".join(wallet.strip().lower().split())


def calc_withdraw_usd(stars: int, is_vip: bool) -> float:
    return round((stars / 500.0) * (RATE_VIP_PER_500 if is_vip else RATE_REGULAR_PER_500), 2)


def is_admin(user_id: int) -> bool:
    return int(user_id) in ADMIN_IDS


def verify_telegram_init_data(init_data: str) -> Optional[Dict[str, Any]]:
    if not init_data:
        return None
    params = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = params.pop("hash", "")
    if not received_hash:
        return None
    check_str = "\n".join(f"{k}={params[k]}" for k in sorted(params.keys()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    computed = hmac.new(secret, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, received_hash):
        return None
    try:
        auth_date = int(params.get("auth_date", "0"))
    except ValueError:
        return None
    if auth_date <= 0 or (now_ts() - auth_date) > INITDATA_MAX_AGE_SECONDS:
        return None
    try:
        user_obj = json.loads(params.get("user", ""))
        return user_obj if isinstance(user_obj, dict) and "id" in user_obj else None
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
        "pools": {"promo_left": 100, "invest_500_left": 50, "invest_700_left": 20},
        "task_claims": {k: 0 for k in TASKS_CATALOG},
        "charges": {},
        "banned_wallets": {},
        "withdrawals": [],
        "vip_submissions": [],
    }


def load_data() -> Dict[str, Any]:
    base = default_data()
    if not DATA_FILE.exists():
        return base
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k, v in base.items():
                if k not in raw or not isinstance(raw[k], type(v)):
                    raw[k] = v
            for pk, pv in base["pools"].items():
                raw["pools"].setdefault(pk, pv)
            return raw
    except Exception as exc:
        logger.error("Failed to load %s: %s", DATA_FILE, exc)
    return base


def save_data(data: Dict[str, Any]) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, DATA_FILE)


def get_user(data: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    key = str(user_id)
    users = data["users"]
    if key not in users:
        users[key] = {
            "stars": 0, "xp": 0, "vip_until": 0, "flagged": False, "flag_reason": "",
            "last_deposit_ts": 0, "last_daily_drop_ts": 0, "streak_count": 0, "last_streak_day": "",
            "completed_tasks": [], "task_starts": {}, "transactions": [], "lang": "ru",
        }
    return users[key]


def is_user_vip(user: Dict[str, Any], ts: Optional[int] = None) -> bool:
    return int(user.get("vip_until", 0)) > (now_ts() if ts is None else ts)


def append_user_tx(user: Dict[str, Any], tx_id: str, tx_type: str, amount_str: str, detail: str, status: str) -> None:
    txs = user["transactions"]
    for item in txs:
        if item.get("id") == tx_id:
            item["status"] = status
            item["detail"] = detail
            return
    txs.insert(0, {"id": tx_id, "type": tx_type, "amount": amount_str, "detail": detail, "status": status, "time": now_iso()})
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
        "crypto_bep20": CRYPTO_BEP20_ADDRESS,
        "binance_id": BINANCE_PAY_ID,
    }


bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)


async def notify_admins(text: str, reply_markup: Optional[InlineKeyboardMarkup] = None) -> None:
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text, reply_markup=reply_markup, parse_mode="HTML")
        except Exception:
            pass


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    user_id = message.from_user.id if message.from_user else 0
    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        save_data(data)

    vip_active = is_user_vip(u)
    rate_txt = "$6.40" if vip_active else "$6.00"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💎 Open", web_app=WebAppInfo(url=WEB_APP_URL))]])
    text = (
        "💎 <b>Добро пожаловать в Бриллиант (Brilliant)</b>\n"
        "Мини-приложение внутри Telegram с поддержкой 6 языков (RU, EN, AR, FR, ES, ZH).\n\n"
        "• <b>Пополнение:</b> от 100 ★\n"
        f"• <b>Инвестиции:</b> 300→320 ({data['pools']['promo_left']}/100) • 500→540 ({data['pools']['invest_500_left']}/50) • 700→760 ({data['pools']['invest_700_left']}/20)\n"
        f"• <b>Вывод:</b> от 500 ★ ({rate_txt}) через Binance или USDT (BEP20)\n\n"
        f"Ваш баланс: <b>{int(u['stars'])} ★</b>"
    )
    if START_IMAGE_URL:
        await message.answer_photo(photo=START_IMAGE_URL, caption=text, reply_markup=kb, parse_mode="HTML")
    else:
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
        data["charges"][charge_id] = {"user_id": user_id, "stars": stars, "refunded": False, "ts": now_ts()}
        append_user_tx(u, f"dep_{charge_id[:12]}", "deposit", f"+{stars} ★", "Telegram Stars", "done")
        save_data(data)
    await message.answer(f"✅ Зачислено +{stars} ★ на баланс.")


@router.message(F.refunded_payment)
async def on_refunded_payment(message: Message) -> None:
    rp = message.refunded_payment
    if not rp:
        return
    charge_id = rp.telegram_payment_charge_id
    uid = None
    ded = 0
    async with STATE_LOCK:
        data = load_data()
        rec = data["charges"].get(charge_id)
        if rec and not rec.get("refunded"):
            rec["refunded"] = True
            uid = int(rec["user_id"])
            ded = int(rec["stars"])
            u = get_user(data, uid)
            u["stars"] = int(u["stars"]) - ded
            u["flagged"] = True
            u["flag_reason"] = f"refund:{charge_id}"
            for wd in data["withdrawals"]:
                if int(wd["user_id"]) == uid and wd["status"] == "pending":
                    wd["status"] = "rejected"
                    append_user_tx(u, wd["id"], "withdraw", f"-{wd['stars']} ★", wd["wallet"], "rejected")
            save_data(data)
    await notify_admins(f"🚨 <b>Refund</b> u:<code>{uid}</code> -{ded} ★")


async def apply_withdraw_action(wd_id: str, action: str) -> Optional[Dict[str, Any]]:
    notify_uid = None
    notify_txt = ""
    async with STATE_LOCK:
        data = load_data()
        target = next((w for w in data["withdrawals"] if w["id"] == wd_id), None)
        if not target:
            return None
        uid = int(target["user_id"])
        u = get_user(data, uid)
        wkey = normalize_wallet(target["wallet"])
        if action == "pay":
            target["status"] = "paid"
            target["paid_at"] = now_iso()
            append_user_tx(u, wd_id, "withdraw", f"-{target['stars']} ★ (${target['usd']:.2f})", target["wallet"], "paid")
            notify_uid, notify_txt = uid, f"✅ Вывод <code>{wd_id}</code> (${target['usd']:.2f}) оплачен."
        elif action == "reject":
            if target["status"] == "pending":
                u["stars"] = int(u["stars"]) + int(target["stars"])
            target["status"] = "rejected"
            append_user_tx(u, wd_id, "withdraw", f"-{target['stars']} ★", target["wallet"], "rejected")
            notify_uid, notify_txt = uid, f"❌ Вывод <code>{wd_id}</code> отклонён, звёзды возвращены."
        elif action == "ban":
            if target["status"] == "pending":
                u["stars"] = int(u["stars"]) + int(target["stars"])
            target["status"] = "rejected"
            u["flagged"] = True
            u["flag_reason"] = "banned_wallet"
            data["banned_wallets"][wkey] = {
                "wallet": target["wallet"], "banned_at": now_iso(), "last_user_id": uid,
                "last_attempt_ts": now_ts(),
                "attempts": int(data["banned_wallets"].get(wkey, {}).get("attempts", 0)) + 1,
            }
            append_user_tx(u, wd_id, "withdraw", f"-{target['stars']} ★", target["wallet"], "rejected")
        save_data(data)
    if notify_uid and notify_txt:
        try:
            await bot.send_message(notify_uid, notify_txt, parse_mode="HTML")
        except Exception:
            pass
    return target


async def apply_vip_crypto_action(sub_id: str, action: str) -> Optional[Dict[str, Any]]:
    notify_uid = None
    notify_txt = ""
    async with STATE_LOCK:
        data = load_data()
        sub = next((s for s in data.get("vip_submissions", []) if s.get("id") == sub_id), None)
        if not sub or sub.get("status") != "pending":
            return None
        uid = int(sub["user_id"])
        u = get_user(data, uid)
        if action == "approve":
            sub["status"] = "approved"
            sub["reviewed_at"] = now_iso()
            u["vip_until"] = max(int(u.get("vip_until", 0)), now_ts()) + VIP_DURATION_SECONDS
            append_user_tx(u, sub_id, "vip", "VIP 7d", f"Crypto {sub.get('ref', '')}", "done")
            notify_uid, notify_txt = uid, "✅ تم تأكيد اشتراك VIP (7 أيام) بنجاح."
        elif action == "reject":
            sub["status"] = "rejected"
            sub["reviewed_at"] = now_iso()
            append_user_tx(u, sub_id, "vip", "VIP Crypto", f"Crypto {sub.get('ref', '')}", "rejected")
            notify_uid, notify_txt = uid, "❌ تم رفض طلب VIP Crypto. تحقق من Transaction ID / Order ID."
        save_data(data)
    if notify_uid and notify_txt:
        try:
            await bot.send_message(notify_uid, notify_txt)
        except Exception:
            pass
    return sub


async def create_withdraw_record(user_id: int, stars: int, method: str, wallet: str, lang: str = "ru") -> Dict[str, Any]:
    stars = int(stars)
    wallet = wallet.strip()
    wkey = normalize_wallet(wallet)
    if stars < MIN_WITHDRAW_STARS or not wkey:
        return {"ok": False, "error": "invalid_input"}
    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, user_id)
        ts = now_ts()
        vip_active = is_user_vip(u, ts)
        if wkey in data["banned_wallets"]:
            data["banned_wallets"][wkey]["attempts"] = int(data["banned_wallets"][wkey].get("attempts", 0)) + 1
            u["flagged"] = True
            save_data(data)
            await notify_admins(f"🚫 <b>Banned wallet repeat</b> u:<code>{user_id}</code> <code>{wallet}</code>")
            return {"ok": False, "error": "wallet_banned"}
        if u["flagged"]:
            return {"ok": False, "error": "account_flagged"}
        if int(u["stars"]) < stars:
            return {"ok": False, "error": "insufficient_balance"}
        usd = calc_withdraw_usd(stars, vip_active)
        wd_id = f"wd_{uuid.uuid4().hex[:10]}"
        u["stars"] = int(u["stars"]) - stars
        wd = {
            "id": wd_id, "user_id": user_id, "stars": stars, "usd": usd,
            "method": method, "wallet": wallet, "is_vip": vip_active,
            "status": "pending", "created_ts": ts, "created_at": now_iso(), "paid_at": "",
        }
        data["withdrawals"].append(wd)
        append_user_tx(u, wd_id, "withdraw", f"-{stars} ★ (${usd:.2f})", f"{method} • {wallet}", "pending")
        save_data(data)

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Pay", callback_data=f"wd_pay:{wd_id}"),
        InlineKeyboardButton(text="❌ Reject", callback_data=f"wd_rej:{wd_id}"),
        InlineKeyboardButton(text="🚫 Ban", callback_data=f"wd_ban:{wd_id}"),
    ]])
    q_lbl = "👑 VIP" if vip_active else "👤 Normal"
    await notify_admins(
        f"💳 <b>{q_lbl}</b> <code>{wd_id}</code> | u:<code>{user_id}</code>\n<b>{stars} ★</b> (${usd:.2f}) • <code>{wallet}</code>",
        reply_markup=kb,
    )
    return {"ok": True, "withdrawal": wd}


@router.message(F.text == "/admin")
async def cmd_admin(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    async with STATE_LOCK:
        data = load_data()
    vip_p = sum(1 for w in data["withdrawals"] if w["status"] == "pending" and w.get("is_vip"))
    reg_p = sum(1 for w in data["withdrawals"] if w["status"] == "pending" and not w.get("is_vip"))
    vip_crypto_p = sum(1 for s in data.get("vip_submissions", []) if s.get("status") == "pending")
    paid = [w for w in data["withdrawals"] if w["status"] == "paid"]
    total_usd = sum(float(w.get("usd", 0.0)) for w in paid)
    await message.answer(
        f"🛡️ <b>Admin Panel</b>\n"
        f"👑 VIP Withdraw Pending: <b>{vip_p}</b>\n"
        f"👤 Normal Withdraw Pending: <b>{reg_p}</b>\n"
        f"💎 VIP Crypto Pending: <b>{vip_crypto_p}</b>\n"
        f"✅ Paid: <b>{len(paid)}</b> (${total_usd:.2f}) | 🚫 Banned: <b>{len(data['banned_wallets'])}</b>",
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("wd_"))
async def on_wd_callback(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Forbidden", show_alert=True)
        return
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        return
    act_map = {"wd_pay": "pay", "wd_rej": "reject", "wd_ban": "ban"}
    action = act_map.get(parts[0])
    if not action:
        return
    target = await apply_withdraw_action(parts[1], action)
    if not target:
        await callback.answer("Not found", show_alert=True)
        return
    await callback.answer(action.upper())


@router.callback_query(F.data.startswith("vipc_"))
async def on_vipc_callback(callback: CallbackQuery) -> None:
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Forbidden", show_alert=True)
        return
    parts = (callback.data or "").split(":", 1)
    if len(parts) != 2:
        return
    action = "approve" if parts[0] == "vipc_ok" else "reject"
    res = await apply_vip_crypto_action(parts[1], action)
    if not res:
        await callback.answer("Already handled", show_alert=True)
        return
    await callback.answer(action.upper())


async def api_balance(request: web.Request) -> web.Response:
    uid = resolve_verified_user_id(request, allow_public_read=True)
    if uid is None:
        return web.json_response({"error": "unauthorized"}, status=401)
    async with STATE_LOCK:
        data = load_data()
        return web.json_response(user_payload(data, uid))


async def api_admin_queues(request: web.Request) -> web.Response:
    uid = resolve_verified_user_id(request)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    if not is_admin(uid):
        return web.json_response({"error": "forbidden"}, status=403)
    async with STATE_LOCK:
        data = load_data()
        wds = data["withdrawals"]
        return web.json_response({
            "vip_pending": [w for w in wds if w["status"] == "pending" and w.get("is_vip")],
            "regular_pending": [w for w in wds if w["status"] == "pending" and not w.get("is_vip")],
            "vip_paid": [w for w in wds if w["status"] == "paid" and w.get("is_vip")],
            "regular_paid": [w for w in wds if w["status"] == "paid" and not w.get("is_vip")],
            "vip_crypto_pending": [s for s in data.get("vip_submissions", []) if s.get("status") == "pending"],
            "banned_count": len(data["banned_wallets"]),
        })


async def api_admin_action(request: web.Request) -> web.Response:
    uid = resolve_verified_user_id(request)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    if not is_admin(uid):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    wd_id = str(body.get("wd_id", ""))
    action = str(body.get("action", ""))
    if action in ("vip_approve", "vip_reject"):
        res = await apply_vip_crypto_action(wd_id, "approve" if action == "vip_approve" else "reject")
        return web.json_response({"ok": bool(res)}, status=200 if res else 404)
    if action not in ("pay", "reject", "ban"):
        return web.json_response({"error": "invalid_action"}, status=400)
    res = await apply_withdraw_action(wd_id, action)
    return web.json_response({"ok": bool(res)}, status=200 if res else 404)


async def api_invoice(request: web.Request) -> web.Response:
    body = await request.json()
    uid = resolve_verified_user_id(request, body=body)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    stars = int(body.get("stars", 0))
    if stars < MIN_DEPOSIT_STARS:
        return web.json_response({"error": "invalid_amount"}, status=400)
    link = await bot.create_invoice_link(
        title="Бриллиант — Stars", description=f"Deposit {stars} Stars",
        payload=f"dep:{uid}:{stars}", provider_token="", currency="XTR",
        prices=[LabeledPrice(label=f"{stars} Stars", amount=stars)],
    )
    return web.json_response({"invoice_link": link})


async def api_invest(request: web.Request) -> web.Response:
    body = await request.json()
    uid = resolve_verified_user_id(request, body=body)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    plan = INVEST_PLANS.get(str(body.get("plan", "")))
    if not plan:
        return web.json_response({"error": "invalid_plan"}, status=400)
    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, uid)
        pk = plan["pool_key"]
        left = int(data["pools"].get(pk, 0))
        if left <= 0:
            return web.json_response({"error": "sold_out"}, status=409)
        if int(u["stars"]) < int(plan["cost"]):
            return web.json_response({"error": "insufficient_balance"}, status=400)
        reward = int(plan["promo_reward"])
        xp_gain = int(plan["vip_bonus_xp"]) * (2 if is_user_vip(u) else 1)
        u["stars"] = int(u["stars"]) - int(plan["cost"]) + reward
        u["xp"] = int(u["xp"]) + xp_gain
        data["pools"][pk] = left - 1
        append_user_tx(u, f"inv_{uuid.uuid4().hex[:8]}", "invest", f"+{reward} ★", f"+{xp_gain} XP", "done")
        save_data(data)
        payload = user_payload(data, uid)
        payload["reward"] = reward
        return web.json_response(payload)


async def api_task_start(request: web.Request) -> web.Response:
    body = await request.json()
    uid = resolve_verified_user_id(request, body=body)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    tid = str(body.get("task_id", ""))
    if tid not in TASKS_CATALOG:
        return web.json_response({"error": "invalid_task"}, status=400)
    async with STATE_LOCK:
        data = load_data()
        get_user(data, uid)["task_starts"][tid] = now_ts()
        save_data(data)
    return web.json_response({"ok": True})


async def api_task_verify(request: web.Request) -> web.Response:
    body = await request.json()
    uid = resolve_verified_user_id(request, body=body)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    tid = str(body.get("task_id", ""))
    task = TASKS_CATALOG.get(tid)
    if not task:
        return web.json_response({"error": "invalid_task"}, status=400)
    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, uid)
        if tid in u["completed_tasks"]:
            return web.json_response({"error": "already_claimed"}, status=409)
        started = int(u["task_starts"].get(tid, 0))
        if task["platform"] != "TG" and (started <= 0 or (now_ts() - started) < int(task["min_seconds"])):
            return web.json_response({"error": "too_fast"}, status=429)
        reward = int(task["reward"]) + (1 if is_user_vip(u) else 0)
        u["stars"] = int(u["stars"]) + reward
        u["xp"] = int(u["xp"]) + 10
        u["completed_tasks"].append(tid)
        append_user_tx(u, f"tsk_{uuid.uuid4().hex[:6]}", "task", f"+{reward} ★", task["platform"], "done")
        save_data(data)
        payload = user_payload(data, uid)
        payload["reward"] = reward
        return web.json_response(payload)


async def api_daily_drop(request: web.Request) -> web.Response:
    body = await request.json()
    uid = resolve_verified_user_id(request, body=body)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, uid)
        ts = now_ts()
        if (ts - int(u["last_daily_drop_ts"])) < DAILY_DROP_COOLDOWN_SECONDS:
            return web.json_response({"error": "cooldown"}, status=429)
        u["last_daily_drop_ts"] = ts
        u["streak_count"] = int(u["streak_count"]) + 1
        xp_reward = 25 + min(int(u["streak_count"]) * 5, 50)
        u["xp"] = int(u["xp"]) + xp_reward
        append_user_tx(u, f"drp_{uuid.uuid4().hex[:6]}", "drop", f"+{xp_reward} XP", "Daily", "done")
        save_data(data)
        payload = user_payload(data, uid)
        payload["xp_reward"] = xp_reward
        return web.json_response(payload)


async def api_vip_activate(request: web.Request) -> web.Response:
    body = await request.json()
    uid = resolve_verified_user_id(request, body=body)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    ref = str(body.get("purchase_token", "") or body.get("tx_id", "") or body.get("order_id", "")).strip()
    channel = str(body.get("channel", "google_play")).strip()
    if not ref or len(ref) < 5:
        return web.json_response({"error": "ref_required"}, status=400)
    async with STATE_LOCK:
        data = load_data()
        u = get_user(data, uid)
        ts = now_ts()
        if channel == "crypto":
            norm_ref = ref.lower()
            used = any(
                str(s.get("ref", "")).lower() == norm_ref and s.get("status") in ("pending", "approved")
                for s in data.get("vip_submissions", [])
            )
            if used:
                return web.json_response({"error": "duplicate_ref"}, status=409)
            sub_id = f"vipc_{uuid.uuid4().hex[:8]}"
            data.setdefault("vip_submissions", []).append({
                "id": sub_id, "user_id": uid, "ref": ref, "ts": ts, "created_at": now_iso(), "status": "pending"
            })
            append_user_tx(u, sub_id, "vip", "VIP Crypto", f"ID: {ref}", "pending")
            save_data(data)
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Approve VIP", callback_data=f"vipc_ok:{sub_id}"),
                InlineKeyboardButton(text="❌ Reject VIP", callback_data=f"vipc_no:{sub_id}"),
            ]])
            await notify_admins(
                f"💎 <b>VIP Crypto Pending</b>\nID: <code>{sub_id}</code> | u:<code>{uid}</code>\nTx / Order ID: <code>{ref}</code>",
                reply_markup=kb,
            )
            return web.json_response(user_payload(data, uid))

        u["vip_until"] = max(int(u["vip_until"]), ts) + VIP_DURATION_SECONDS
        append_user_tx(u, f"vip_{uuid.uuid4().hex[:6]}", "vip", "VIP 7d", "Google Play $1.99", "done")
        save_data(data)
        return web.json_response(user_payload(data, uid))


async def api_withdraw_create(request: web.Request) -> web.Response:
    body = await request.json()
    uid = resolve_verified_user_id(request, body=body)
    if not uid:
        return web.json_response({"error": "unauthorized"}, status=401)
    res = await create_withdraw_record(uid, int(body.get("stars", 0)), str(body.get("method", "Binance")), str(body.get("wallet", "")), str(body.get("lang", "ru")))
    return web.json_response(res, status=200 if res.get("ok") else 400)


@web.middleware
async def cors_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    resp = web.Response(status=204) if request.method == "OPTIONS" else await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data"
    return resp


async def main() -> None:
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Open", web_app=WebAppInfo(url=WEB_APP_URL)))
    except Exception as exc:
        logger.warning("Menu button setup skipped: %s", exc)
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/api/balance", api_balance)
    app.router.add_get("/api/admin/queues", api_admin_queues)
    app.router.add_post("/api/admin/action", api_admin_action)
    app.router.add_post("/api/invoice", api_invoice)
    app.router.add_post("/api/invest", api_invest)
    app.router.add_post("/api/task/start", api_task_start)
    app.router.add_post("/api/tasks/verify", api_task_verify)
    app.router.add_post("/api/daily-drop", api_daily_drop)
    app.router.add_post("/api/vip/activate", api_vip_activate)
    app.router.add_post("/api/withdraw", api_withdraw_create)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())