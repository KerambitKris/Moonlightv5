import os


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Не задан {name}")
    return value


def _parse_inbound_ids() -> list[int]:
    raw = os.getenv("INBOUND_IDS", "").strip()
    if raw:
        result = [int(item.strip()) for item in raw.split(",") if item.strip()]
        if not result:
            raise RuntimeError("INBOUND_IDS пуст")
        return result
    return [int(os.getenv("INBOUND_ID", "1"))]


BOT_TOKEN = _required("BOT_TOKEN")
DATABASE_URL = _required("DATABASE_URL")

# 3X-UI
PANEL_URL = _required("PANEL_URL").rstrip("/")
PANEL_LOGIN = os.getenv("PANEL_LOGIN", "").strip()
PANEL_PASSWORD = os.getenv("PANEL_PASSWORD", "").strip()
PANEL_API_TOKEN = os.getenv("PANEL_API_TOKEN", "").strip()
INBOUND_IDS = _parse_inbound_ids()

if not PANEL_API_TOKEN and (not PANEL_LOGIN or not PANEL_PASSWORD):
    raise RuntimeError("Задай PANEL_API_TOKEN либо PANEL_LOGIN + PANEL_PASSWORD")

# ВАЖНО: это адрес именно subscription-сервера 3X-UI, а не адрес Telegram-бота.
# Пример: https://vpn.example.com:2096/sub
SUB_BASE_URL = _required("SUB_BASE_URL").rstrip("/")

# Платежи YooKassa. Если не заданы, бот запустится, но автооплата будет отключена.
YOOKASSA_SHOP_ID = os.getenv("YOOKASSA_SHOP_ID", "").strip()
YOOKASSA_SECRET_KEY = os.getenv("YOOKASSA_SECRET_KEY", "").strip()
PAYMENT_RETURN_URL = os.getenv("PAYMENT_RETURN_URL", "").strip()

NEWS_URL = os.getenv("NEWS_URL", "https://t.me/moonlight_vpn_news").strip()
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/mtfunit").strip()

BASE_DEVICE_LIMIT = int(os.getenv("BASE_DEVICE_LIMIT", "5"))
MAX_EXTRA_DEVICES = int(os.getenv("MAX_EXTRA_DEVICES", "5"))
EXTRA_DEVICE_PRICE = int(os.getenv("EXTRA_DEVICE_PRICE", "19"))
