import asyncio
import html
import logging
from collections import defaultdict
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, types
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils import executor

from config import (
    BASE_DEVICE_LIMIT,
    BOT_TOKEN,
    EXTRA_DEVICE_PRICE,
    MAX_EXTRA_DEVICES,
    NEWS_URL,
    PAYMENT_RETURN_URL,
    SUPPORT_URL,
)
from database import (
    add_balance,
    close_db,
    create_payment_intent,
    credit_payment_once,
    get_payment_intent,
    get_pending_payments,
    get_user,
    init_db,
    mark_payment_status,
    redeem_promo,
    register_user,
    save_device_settings,
    save_vpn,
    subtract_balance,
)
from payments import create_payment, enabled as payments_enabled, get_payment
from promocodes import PROMOCODES
from tariffs import TARIFFS, all_tariffs_text, tariff_button_text, tariff_card
from xui import (
    clear_client_ips,
    close_panel,
    create_client,
    extend_client,
    list_client_ips,
    subscription_url,
    update_device_limit,
)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

bot = Bot(token=BOT_TOKEN, parse_mode="HTML")
dp = Dispatcher(bot)

waiting_promo = set()
purchase_locks = defaultdict(asyncio.Lock)
runtime_return_url = PAYMENT_RETURN_URL

TOPUP_AMOUNTS = (50, 100, 200, 500, 1000)


# ------------------------------------------------------------------
# Helpers / UI
# ------------------------------------------------------------------
def _money(value) -> str:
    return f"{float(value or 0):.0f} ₽"


def _date(value) -> str:
    if not value:
        return "—"
    return value.astimezone().strftime("%d.%m.%Y %H:%M")


def _active(user) -> bool:
    return bool(user and user["vpn_expires"] and user["vpn_expires"] > datetime.now(timezone.utc))


def _extra_devices(user) -> int:
    if not user:
        return 0
    return max(0, min(MAX_EXTRA_DEVICES, int(user["vpn_extra_devices"] or 0)))


def _device_limit(user) -> int:
    return BASE_DEVICE_LIMIT + _extra_devices(user)


def _subscription(user) -> str:
    if not user:
        return ""
    sub_id = str(user["vpn_sub_id"] or "").strip()
    if sub_id:
        # Строим ссылку заново из актуального SUB_BASE_URL — это чинит старые
        # ссылки, которые могли вести на Railway-домен самого Telegram-бота.
        return subscription_url(sub_id)
    return str(user["vpn_key"] or "").strip()


def _traffic(user) -> str:
    if not user:
        return "—"
    value = user["vpn_traffic_gb"]
    if value is None and int(user["vpn_tariff_days"] or 0) in (180, 365):
        return "♾ Безлимит"
    if value is None:
        return "—"
    return f"📶 {int(value)} ГБ"


def main_menu():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton("🚀 Подключиться"))
    kb.row(KeyboardButton("💎 Тарифы"), KeyboardButton("👤 Мой VPN"))
    kb.row(KeyboardButton("📱 Устройства"), KeyboardButton("💰 Баланс"))
    kb.row(KeyboardButton("🎁 Промокод"), KeyboardButton("🆘 Помощь"))
    return kb


def tariffs_keyboard():
    kb = InlineKeyboardMarkup(row_width=2)
    buttons = [
        InlineKeyboardButton(tariff_button_text(code), callback_data=f"tariff:{code}")
        for code in TARIFFS
    ]
    kb.add(*buttons)
    kb.row(InlineKeyboardButton("💰 Пополнить баланс", callback_data="balance"))
    return kb


def tariff_confirm_keyboard(code: str, shortage: int = 0):
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("✅ Оплатить с баланса", callback_data=f"buy:{code}"))
    if shortage > 0:
        kb.add(
            InlineKeyboardButton(
                f"💳 Пополнить недостающие {shortage} ₽",
                callback_data=f"topup:{shortage}",
            )
        )
    kb.add(InlineKeyboardButton("← Все тарифы", callback_data="tariffs"))
    return kb


def balance_keyboard():
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(*[
        InlineKeyboardButton(f"+{amount} ₽", callback_data=f"topup:{amount}")
        for amount in TOPUP_AMOUNTS
    ])
    kb.row(InlineKeyboardButton("🔥 Выбрать тариф", callback_data="tariffs"))
    return kb


def payment_keyboard(payment_id: str, amount: int, url: str):
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(f"💳 Оплатить {amount} ₽", url=url))
    kb.add(InlineKeyboardButton("🔄 Проверить оплату", callback_data=f"paycheck:{payment_id}"))
    kb.add(InlineKeyboardButton("← Баланс", callback_data="balance"))
    return kb


def connect_keyboard(subscription: str):
    kb = InlineKeyboardMarkup(row_width=1)
    if subscription:
        kb.add(InlineKeyboardButton("⚡ Открыть подписку", url=subscription))
    kb.add(
        InlineKeyboardButton("📱 Инструкция", callback_data="howto"),
        InlineKeyboardButton("💎 Продлить", callback_data="tariffs"),
        InlineKeyboardButton("📱 Устройства", callback_data="devices"),
    )
    return kb


def help_keyboard():
    kb = InlineKeyboardMarkup(row_width=1)
    if SUPPORT_URL:
        kb.add(InlineKeyboardButton("💬 Техподдержка", url=SUPPORT_URL))
    if NEWS_URL:
        kb.add(InlineKeyboardButton("📣 Новости", url=NEWS_URL))
    kb.add(InlineKeyboardButton("📱 Инструкция", callback_data="howto"))
    return kb


def devices_keyboard(user):
    kb = InlineKeyboardMarkup(row_width=2)
    extra = _extra_devices(user)
    remaining = MAX_EXTRA_DEVICES - extra

    if _active(user) and remaining > 0:
        for amount in range(1, remaining + 1):
            kb.insert(
                InlineKeyboardButton(
                    f"➕ {amount} · {amount * EXTRA_DEVICE_PRICE} ₽",
                    callback_data=f"devbuy:{amount}",
                )
            )

    if extra > 0:
        kb.row(InlineKeyboardButton("➖ Убрать 1 доп. слот", callback_data="devremove:1"))
        kb.row(InlineKeyboardButton("🗑 Убрать все доп. слоты", callback_data="devremove:all"))

    if _active(user):
        kb.row(InlineKeyboardButton("♻️ Отвязать все устройства", callback_data="devclear"))
    kb.row(InlineKeyboardButton("💎 Продлить VPN", callback_data="tariffs"))
    return kb


def home_text(user) -> str:
    if _active(user):
        status = f"🟢 <b>Активен до {_date(user['vpn_expires'])}</b>"
    else:
        status = "⚪️ <b>VPN не активирован</b>"

    extra = _extra_devices(user)
    return (
        "🌙 <b>Moonlight VPN</b>\n\n"
        f"{status}\n"
        f"💳 Баланс: <b>{_money(user['balance'])}</b>\n"
        f"📱 Устройства: <b>{BASE_DEVICE_LIMIT + extra}</b>\n\n"
        "🌍 Одна подписка — все доступные страны\n"
        "👇 Выберите действие"
    )


def profile_text(user) -> str:
    if not user or not _subscription(user):
        return (
            "👤 <b>Мой VPN</b>\n\n"
            "⚪️ Подписки пока нет.\n"
            "Выберите тариф — после оплаты появится одна ссылка для Happ, v2rayTun и других клиентов."
        )

    status = "🟢 Активен" if _active(user) else "🔴 Истёк"
    extra = _extra_devices(user)
    recurring = extra * EXTRA_DEVICE_PRICE
    return (
        "👤 <b>Мой VPN</b>\n\n"
        f"Статус: <b>{status}</b>\n"
        f"⏳ До: <b>{_date(user['vpn_expires'])}</b>\n"
        f"{_traffic(user)}\n"
        f"📱 Устройств: <b>{BASE_DEVICE_LIMIT + extra}</b>\n"
        f"➕ Доп. устройств: <b>{extra}</b>\n"
        f"🔁 Доплата при продлении: <b>{recurring} ₽</b>\n\n"
        "🌍 Все страны находятся внутри одной подписки."
    )


def subscription_text(user) -> str:
    link = html.escape(_subscription(user))
    return (
        "🌙 <b>Moonlight VPN</b>\n\n"
        "🟢 <b>Подписка готова</b>\n"
        f"⏳ До: <b>{_date(user['vpn_expires'])}</b>\n"
        f"{_traffic(user)}\n"
        f"📱 До {_device_limit(user)} устройств\n\n"
        "🔗 <b>Ссылка подписки:</b>\n"
        f"<code>{link}</code>\n\n"
        "Добавьте её в Happ, v2rayTun или другой клиент как подписку по URL."
    )


def howto_text() -> str:
    return (
        "📱 <b>Подключение</b>\n\n"
        "1. Установите Happ, v2rayTun или совместимый VLESS-клиент.\n"
        "2. Нажмите «🚀 Подключиться» и скопируйте ссылку.\n"
        "3. В приложении выберите добавление подписки по URL.\n"
        "4. Вставьте ссылку и обновите подписку.\n"
        "5. Выберите страну и подключитесь.\n\n"
        "⚠️ Не передавайте ссылку другим людям."
    )


def tariff_total(user, code: str) -> tuple[int, int]:
    extra = _extra_devices(user)
    addon = extra * EXTRA_DEVICE_PRICE
    return int(TARIFFS[code]["price"]) + addon, addon


async def ensure_user(message: types.Message):
    return await register_user(message.from_user.id, message.from_user.username or "")


async def devices_text(user) -> str:
    extra = _extra_devices(user)
    total = BASE_DEVICE_LIMIT + extra
    recurring = extra * EXTRA_DEVICE_PRICE
    ips = []
    if user and user["vpn_client_id"]:
        try:
            ips = await list_client_ips(int(user["telegram_id"]))
        except Exception:
            logging.exception("Не удалось получить IP клиента %s", user["telegram_id"])

    lines = [
        "📱 <b>Устройства</b>",
        "",
        f"Включено в тариф: <b>{BASE_DEVICE_LIMIT}</b>",
        f"Дополнительно: <b>{extra}</b>",
        f"Всего доступно: <b>{total}</b>",
        f"Доплата при каждом продлении: <b>{recurring} ₽</b>",
        "",
    ]
    if ips:
        lines.append(f"🌐 Зафиксировано IP: <b>{len(ips)}</b>")
        for item in ips[:8]:
            lines.append(f"• <code>{html.escape(item)}</code>")
        if len(ips) > 8:
            lines.append(f"… ещё {len(ips) - 8}")
    else:
        lines.append("🌐 Сейчас сохранённых IP-привязок нет.")

    lines += [
        "",
        "<i>3X-UI считает подключения по IP, а не по названию телефона. «Отвязать» очищает сохранённый список IP.</i>",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------
# YooKassa payments
# ------------------------------------------------------------------
async def make_topup(call: types.CallbackQuery, amount: int):
    if amount < 1 or amount > 100000:
        await call.answer("Некорректная сумма", show_alert=True)
        return
    if not payments_enabled():
        await call.answer("Автооплата ещё не настроена администратором", show_alert=True)
        return

    user = await register_user(call.from_user.id, call.from_user.username or "")
    result = await create_payment(
        telegram_id=call.from_user.id,
        amount=amount,
        return_url=runtime_return_url,
        description=f"Moonlight VPN — пополнение {amount} RUB",
    )
    await create_payment_intent(
        payment_id=result["id"],
        uid=call.from_user.id,
        amount=amount,
        confirmation_url=result["confirmation_url"],
        status="pending",
    )

    await call.message.edit_text(
        "💳 <b>Оплата Moonlight</b>\n\n"
        f"Сумма: <b>{amount} ₽</b>\n"
        f"Текущий баланс: <b>{_money(user['balance'])}</b>\n\n"
        "Нажмите кнопку оплаты. Никаких кодов и комментариев вводить не нужно.\n"
        "После успешной оплаты баланс зачислится автоматически.",
        reply_markup=payment_keyboard(result["id"], amount, result["confirmation_url"]),
    )


async def process_payment_status(payment_id: str, *, notify: bool = True):
    intent = await get_payment_intent(payment_id)
    if not intent:
        return {"status": "missing"}
    if intent["status"] == "succeeded":
        return {"status": "succeeded", "already": True}

    data = await get_payment(payment_id)
    status = str(data.get("status") or "pending")

    if status == "succeeded":
        credited = await credit_payment_once(payment_id)
        if credited and notify:
            await bot.send_message(
                credited["telegram_id"],
                "✅ <b>Оплата получена</b>\n\n"
                f"💰 +{credited['amount']:.0f} ₽\n"
                f"💳 Баланс: <b>{credited['balance']:.0f} ₽</b>",
                reply_markup=main_menu(),
            )
        return {"status": "succeeded", "credited": credited}

    if status in {"canceled", "cancelled"}:
        await mark_payment_status(payment_id, "canceled")
        return {"status": "canceled"}

    return {"status": status}


async def payment_loop():
    await asyncio.sleep(5)
    while True:
        try:
            if payments_enabled():
                for row in await get_pending_payments():
                    try:
                        await process_payment_status(str(row["payment_id"]), notify=True)
                    except Exception:
                        logging.exception("Ошибка проверки платежа %s", row["payment_id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("Ошибка payment loop")
        await asyncio.sleep(12)


# ------------------------------------------------------------------
# Handlers
# ------------------------------------------------------------------
@dp.message_handler(commands=["start"])
async def start(message: types.Message):
    user = await ensure_user(message)
    await message.answer(home_text(user), reply_markup=main_menu())


@dp.message_handler(lambda m: m.text == "💎 Тарифы")
async def tariffs_handler(message: types.Message):
    await ensure_user(message)
    await message.answer(all_tariffs_text(), reply_markup=tariffs_keyboard())


@dp.callback_query_handler(lambda c: c.data == "tariffs")
async def cb_tariffs(call: types.CallbackQuery):
    await call.answer()
    await call.message.edit_text(all_tariffs_text(), reply_markup=tariffs_keyboard())


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("tariff:"))
async def cb_tariff(call: types.CallbackQuery):
    await call.answer()
    code = call.data.split(":", 1)[1]
    if code not in TARIFFS:
        return

    user = await register_user(call.from_user.id, call.from_user.username or "")
    total, addon = tariff_total(user, code)
    balance = int(float(user["balance"] or 0))
    shortage = max(0, total - balance)
    mode = "продлена" if user["vpn_client_id"] or user["vpn_key"] else "создана"
    extra = _extra_devices(user)

    text = (
        "🌙 <b>Moonlight VPN</b>\n\n"
        f"{tariff_card(code)}\n\n"
        f"➕ Доп. устройства: <b>{extra}</b>"
        + (f" (+{addon} ₽)" if addon else "")
        + "\n"
        f"💳 Итого: <b>{total} ₽</b>\n"
        f"💰 Баланс: <b>{_money(user['balance'])}</b>\n\n"
        f"После оплаты подписка будет <b>{mode}</b>.\n"
        "Если VPN уже активен, новые дни <b>добавятся к текущему сроку</b>."
    )
    await call.message.edit_text(text, reply_markup=tariff_confirm_keyboard(code, shortage))


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("buy:"))
async def cb_buy(call: types.CallbackQuery):
    code = call.data.split(":", 1)[1]
    if code not in TARIFFS:
        await call.answer("Тариф не найден", show_alert=True)
        return

    uid = call.from_user.id
    async with purchase_locks[uid]:
        await call.answer("Проверяю…")
        user = await register_user(uid, call.from_user.username or "")
        tariff = TARIFFS[code]
        total_price, addon_price = tariff_total(user, code)
        extra = _extra_devices(user)
        device_limit = BASE_DEVICE_LIMIT + extra

        new_balance = await subtract_balance(uid, total_price)
        if new_balance is None:
            user = await get_user(uid)
            shortage = max(1, total_price - int(float(user["balance"] or 0)))
            await call.message.edit_text(
                "❌ <b>Недостаточно средств</b>\n\n"
                f"К оплате: <b>{total_price} ₽</b>\n"
                f"Баланс: <b>{_money(user['balance'])}</b>\n"
                f"Не хватает: <b>{shortage} ₽</b>\n\n"
                "Можно пополнить ровно недостающую сумму — бот создаст персональную ссылку оплаты.",
                reply_markup=tariff_confirm_keyboard(code, shortage),
            )
            return

        try:
            if user["vpn_client_id"] or user["vpn_key"]:
                vpn = await extend_client(
                    uid,
                    days=tariff["days"],
                    traffic_gb=tariff["traffic_gb"],
                    devices=device_limit,
                    fallback_expiry=user["vpn_expires"],
                )
            else:
                vpn = await create_client(
                    uid,
                    days=tariff["days"],
                    traffic_gb=tariff["traffic_gb"],
                    devices=device_limit,
                )

            await save_vpn(
                uid,
                subscription=vpn["subscription"],
                client_id=vpn["client_id"],
                sub_id=vpn["sub_id"],
                expires=vpn["expire"],
                traffic_gb=tariff["traffic_gb"],
                device_limit=device_limit,
                tariff_days=tariff["days"],
            )

            traffic = "♾ Безлимит" if tariff["traffic_gb"] is None else f"📶 {tariff['traffic_gb']} ГБ"
            addon_line = f"\n➕ Доп. устройства: {extra} (+{addon_price} ₽)" if extra else ""
            await call.message.edit_text(
                "✅ <b>Подписка обновлена</b>\n\n"
                f"📅 +{tariff['days']} дней\n"
                f"{traffic}\n"
                f"📱 {device_limit} устройств"
                f"{addon_line}\n"
                f"⏳ Теперь до: <b>{_date(vpn['expire'])}</b>\n"
                f"💳 Остаток: <b>{_money(new_balance)}</b>\n\n"
                "Если подписка уже была активна, дни добавлены к прежней дате окончания.",
                reply_markup=connect_keyboard(vpn["subscription"]),
            )
        except Exception:
            await add_balance(uid, total_price)
            logging.exception("Не удалось выдать/продлить VPN пользователю %s", uid)
            await call.message.edit_text(
                "⚠️ <b>Не удалось обновить VPN</b>\n\n"
                "Сумма возвращена на баланс. Попробуйте ещё раз или напишите в поддержку.",
                reply_markup=help_keyboard(),
            )


@dp.message_handler(lambda m: m.text == "🚀 Подключиться")
async def connect_handler(message: types.Message):
    user = await ensure_user(message)
    if not _subscription(user) or not _active(user):
        await message.answer(
            "⚪️ <b>Активного VPN сейчас нет</b>\n\nВыберите тариф.",
            reply_markup=tariffs_keyboard(),
        )
        return
    await message.answer(subscription_text(user), reply_markup=connect_keyboard(_subscription(user)))


@dp.message_handler(lambda m: m.text == "👤 Мой VPN")
async def profile_handler(message: types.Message):
    user = await ensure_user(message)
    kb = connect_keyboard(_subscription(user)) if _subscription(user) else tariffs_keyboard()
    await message.answer(profile_text(user), reply_markup=kb)


@dp.message_handler(lambda m: m.text == "💰 Баланс")
async def balance_handler(message: types.Message):
    user = await ensure_user(message)
    text = (
        "💰 <b>Баланс Moonlight</b>\n\n"
        f"Доступно: <b>{_money(user['balance'])}</b>\n\n"
        "Выберите сумму. Бот создаст персональную ссылку — ничего вводить в платеже не нужно."
    )
    if not payments_enabled():
        text += "\n\n⚠️ Автооплата пока не настроена администратором."
    await message.answer(text, reply_markup=balance_keyboard())


@dp.callback_query_handler(lambda c: c.data == "balance")
async def cb_balance(call: types.CallbackQuery):
    await call.answer()
    user = await register_user(call.from_user.id, call.from_user.username or "")
    text = (
        "💰 <b>Баланс Moonlight</b>\n\n"
        f"Доступно: <b>{_money(user['balance'])}</b>\n\n"
        "Выберите сумму пополнения."
    )
    if not payments_enabled():
        text += "\n\n⚠️ Автооплата пока не настроена."
    await call.message.edit_text(text, reply_markup=balance_keyboard())


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("topup:"))
async def cb_topup(call: types.CallbackQuery):
    await call.answer("Создаю оплату…")
    try:
        amount = int(call.data.split(":", 1)[1])
        await make_topup(call, amount)
    except Exception:
        logging.exception("Не удалось создать платеж")
        await call.message.edit_text(
            "⚠️ Не удалось создать ссылку оплаты. Попробуйте ещё раз или напишите в поддержку.",
            reply_markup=help_keyboard(),
        )


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("paycheck:"))
async def cb_paycheck(call: types.CallbackQuery):
    payment_id = call.data.split(":", 1)[1]
    await call.answer("Проверяю оплату…")
    try:
        result = await process_payment_status(payment_id, notify=False)
        if result["status"] == "succeeded":
            user = await get_user(call.from_user.id)
            await call.message.edit_text(
                "✅ <b>Оплата получена</b>\n\n"
                f"💳 Баланс: <b>{_money(user['balance'])}</b>",
                reply_markup=balance_keyboard(),
            )
        elif result["status"] == "canceled":
            await call.message.edit_text("❌ Платёж отменён.", reply_markup=balance_keyboard())
        else:
            await call.answer("Платёж пока не завершён", show_alert=True)
    except Exception:
        logging.exception("Ошибка ручной проверки платежа")
        await call.answer("Не удалось проверить платёж", show_alert=True)


@dp.message_handler(lambda m: m.text == "📱 Устройства")
async def devices_handler(message: types.Message):
    user = await ensure_user(message)
    await message.answer(await devices_text(user), reply_markup=devices_keyboard(user))


@dp.callback_query_handler(lambda c: c.data == "devices")
async def cb_devices(call: types.CallbackQuery):
    await call.answer()
    user = await register_user(call.from_user.id, call.from_user.username or "")
    await call.message.edit_text(await devices_text(user), reply_markup=devices_keyboard(user))


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("devbuy:"))
async def cb_devbuy(call: types.CallbackQuery):
    uid = call.from_user.id
    count = int(call.data.split(":", 1)[1])
    async with purchase_locks[uid]:
        user = await register_user(uid, call.from_user.username or "")
        if not _active(user):
            await call.answer("Сначала активируйте VPN", show_alert=True)
            return

        current = _extra_devices(user)
        if count < 1 or current + count > MAX_EXTRA_DEVICES:
            await call.answer("Лимит дополнительных устройств — 5", show_alert=True)
            return

        price = count * EXTRA_DEVICE_PRICE
        new_balance = await subtract_balance(uid, price)
        if new_balance is None:
            shortage = max(1, price - int(float(user["balance"] or 0)))
            await call.answer("Недостаточно средств", show_alert=True)
            await call.message.edit_text(
                f"❌ Для покупки {count} доп. устройств нужно <b>{price} ₽</b>.\n"
                f"Не хватает <b>{shortage} ₽</b>.",
                reply_markup=InlineKeyboardMarkup().add(
                    InlineKeyboardButton(
                        f"💳 Пополнить {shortage} ₽", callback_data=f"topup:{shortage}"
                    ),
                    InlineKeyboardButton("← Устройства", callback_data="devices"),
                ),
            )
            return

        new_extra = current + count
        new_limit = BASE_DEVICE_LIMIT + new_extra
        try:
            await update_device_limit(uid, new_limit)
            await save_device_settings(uid, extra_devices=new_extra, device_limit=new_limit)
            user = await get_user(uid)
            await call.answer("Доп. устройства добавлены")
            await call.message.edit_text(await devices_text(user), reply_markup=devices_keyboard(user))
        except Exception:
            await add_balance(uid, price)
            logging.exception("Не удалось увеличить device limit")
            await call.answer("Ошибка. Деньги возвращены", show_alert=True)


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("devremove:"))
async def cb_devremove(call: types.CallbackQuery):
    uid = call.from_user.id
    user = await register_user(uid, call.from_user.username or "")
    current = _extra_devices(user)
    if current <= 0:
        await call.answer("Дополнительных слотов нет", show_alert=True)
        return

    action = call.data.split(":", 1)[1]
    new_extra = 0 if action == "all" else max(0, current - 1)
    new_limit = BASE_DEVICE_LIMIT + new_extra
    try:
        if user["vpn_client_id"]:
            await update_device_limit(uid, new_limit)
        await save_device_settings(uid, extra_devices=new_extra, device_limit=new_limit)
        user = await get_user(uid)
        await call.answer("Изменено. Возврат за уже купленный период не делается.")
        await call.message.edit_text(await devices_text(user), reply_markup=devices_keyboard(user))
    except Exception:
        logging.exception("Не удалось уменьшить device limit")
        await call.answer("Не удалось изменить лимит", show_alert=True)


@dp.callback_query_handler(lambda c: c.data == "devclear")
async def cb_devclear(call: types.CallbackQuery):
    user = await register_user(call.from_user.id, call.from_user.username or "")
    if not user["vpn_client_id"]:
        await call.answer("VPN ещё не создан", show_alert=True)
        return
    try:
        await clear_client_ips(call.from_user.id)
        await call.answer("Все IP-привязки очищены", show_alert=True)
        user = await get_user(call.from_user.id)
        await call.message.edit_text(await devices_text(user), reply_markup=devices_keyboard(user))
    except Exception:
        logging.exception("Не удалось clear client ips")
        await call.answer("Не удалось отвязать устройства", show_alert=True)


@dp.message_handler(lambda m: m.text == "🎁 Промокод")
async def promo_handler(message: types.Message):
    await ensure_user(message)
    waiting_promo.add(message.from_user.id)
    await message.answer("🎁 <b>Промокод</b>\n\nОтправьте код одним сообщением.")


@dp.message_handler(lambda m: m.text == "🆘 Помощь")
async def help_handler(message: types.Message):
    await ensure_user(message)
    await message.answer(
        "🆘 <b>Помощь Moonlight</b>\n\n"
        "Если VPN не подключается, обновите подписку и попробуйте другую страну.\n"
        "Для смены устройств откройте раздел «📱 Устройства» и сбросьте IP-привязки.",
        reply_markup=help_keyboard(),
    )


@dp.callback_query_handler(lambda c: c.data == "howto")
async def cb_howto(call: types.CallbackQuery):
    await call.answer()
    await call.message.edit_text(howto_text(), reply_markup=help_keyboard())


@dp.message_handler()
async def text_router(message: types.Message):
    uid = message.from_user.id
    if uid in waiting_promo:
        waiting_promo.remove(uid)
        await register_user(uid, message.from_user.username or "")
        code = (message.text or "").strip().upper()
        item = PROMOCODES.get(code)
        if not item or not item.get("active", True):
            await message.answer("❌ Промокод не найден или отключён.", reply_markup=main_menu())
            return

        result = await redeem_promo(
            uid,
            code=code,
            amount=int(item["amount"]),
            max_uses=int(item["max_uses"]),
        )
        if not result["ok"]:
            reason = result.get("reason")
            text = "❌ Вы уже использовали этот промокод." if reason == "already_used" else "❌ Лимит активаций промокода закончился."
            await message.answer(text, reply_markup=main_menu())
            return

        await message.answer(
            "✅ <b>Промокод активирован</b>\n\n"
            f"💰 +{int(item['amount'])} ₽\n"
            f"💳 Баланс: <b>{result['balance']:.0f} ₽</b>",
            reply_markup=main_menu(),
        )
        return

    await message.answer("Выберите действие в меню 👇", reply_markup=main_menu())


# ------------------------------------------------------------------
# Startup / shutdown
# ------------------------------------------------------------------
async def on_startup(_):
    global runtime_return_url
    await init_db()

    if not runtime_return_url:
        me = await bot.get_me()
        runtime_return_url = f"https://t.me/{me.username}" if me.username else "https://t.me"

    asyncio.create_task(payment_loop())
    logging.info("Moonlight bot started")


async def on_shutdown(_):
    await close_panel()
    await close_db()
    await bot.session.close()


if __name__ == "__main__":
    executor.start_polling(
        dp,
        skip_updates=True,
        on_startup=on_startup,
        on_shutdown=on_shutdown,
    )
