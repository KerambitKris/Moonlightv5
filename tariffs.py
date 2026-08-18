from collections import OrderedDict


# traffic_gb=None = безлимит
TARIFFS = OrderedDict({
    "5": {"days": 5, "price": 19, "traffic_gb": 500},
    "14": {"days": 14, "price": 49, "traffic_gb": 500},
    "30": {"days": 30, "price": 99, "traffic_gb": 500},
    "60": {"days": 60, "price": 189, "traffic_gb": 500},
    "90": {"days": 90, "price": 249, "traffic_gb": 500},
    "180": {"days": 180, "price": 439, "traffic_gb": None},
    "365": {"days": 365, "price": 799, "traffic_gb": None},
})


def traffic_label(tariff: dict) -> str:
    value = tariff.get("traffic_gb")
    return "♾ Безлимит" if value is None else f"{value} ГБ"


def tariff_button_text(code: str) -> str:
    tariff = TARIFFS[code]
    return f"{tariff['days']} д · {tariff['price']} ₽"


def tariff_card(code: str) -> str:
    tariff = TARIFFS[code]
    return (
        f"🔥 <b>{tariff['days']} дней</b>\n"
        f"💰 {tariff['price']} ₽\n"
        f"📶 {traffic_label(tariff)}\n"
        f"📱 5 устройств включено"
    )


def all_tariffs_text() -> str:
    lines = [
        "🌙 <b>Moonlight VPN</b>",
        "",
        "🔥 <b>Тарифы</b>",
        "",
    ]
    for tariff in TARIFFS.values():
        traffic = "∞" if tariff["traffic_gb"] is None else f"{tariff['traffic_gb']} ГБ"
        lines.append(f"<b>{tariff['days']} д</b> — {tariff['price']} ₽ · {traffic}")
    lines += [
        "",
        "📱 5 устройств включено в любой тариф",
        "➕ До 5 дополнительных устройств — 19 ₽/шт.",
        "<i>Доп. устройства оплачиваются при каждом следующем продлении.</i>",
    ]
    return "\n".join(lines)
