import uuid

import aiohttp

from config import YOOKASSA_SECRET_KEY, YOOKASSA_SHOP_ID


API_BASE = "https://api.yookassa.ru/v3"


def enabled() -> bool:
    return bool(YOOKASSA_SHOP_ID and YOOKASSA_SECRET_KEY)


def _auth() -> aiohttp.BasicAuth:
    return aiohttp.BasicAuth(YOOKASSA_SHOP_ID, YOOKASSA_SECRET_KEY)


async def create_payment(
    *,
    telegram_id: int,
    amount: int,
    return_url: str,
    description: str,
):
    if not enabled():
        raise RuntimeError("YooKassa не настроена")

    payload = {
        "amount": {
            "value": f"{int(amount)}.00",
            "currency": "RUB",
        },
        "capture": True,
        "confirmation": {
            "type": "redirect",
            "return_url": return_url,
        },
        "description": description[:128],
        "metadata": {
            "telegram_id": str(telegram_id),
            "purpose": "balance_topup",
        },
    }

    headers = {
        "Idempotence-Key": str(uuid.uuid4()),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    timeout = aiohttp.ClientTimeout(total=25)
    async with aiohttp.ClientSession(timeout=timeout, auth=_auth()) as session:
        async with session.post(
            f"{API_BASE}/payments",
            json=payload,
            headers=headers,
        ) as response:
            text = await response.text()
            try:
                data = await response.json(content_type=None)
            except Exception:
                data = {}

            if response.status not in (200, 201):
                raise RuntimeError(
                    f"YooKassa create payment HTTP {response.status}: {text[:500]}"
                )

    confirmation_url = str((data.get("confirmation") or {}).get("confirmation_url") or "")
    payment_id = str(data.get("id") or "")
    if not payment_id or not confirmation_url:
        raise RuntimeError("YooKassa не вернула payment_id/confirmation_url")

    return {
        "id": payment_id,
        "status": str(data.get("status") or "pending"),
        "confirmation_url": confirmation_url,
    }


async def get_payment(payment_id: str):
    if not enabled():
        raise RuntimeError("YooKassa не настроена")

    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout, auth=_auth()) as session:
        async with session.get(
            f"{API_BASE}/payments/{payment_id}",
            headers={"Accept": "application/json"},
        ) as response:
            text = await response.text()
            try:
                data = await response.json(content_type=None)
            except Exception:
                data = {}

            if response.status != 200:
                raise RuntimeError(
                    f"YooKassa get payment HTTP {response.status}: {text[:500]}"
                )
            return data
