"""
Промокоды Moonlight VPN.

Добавляй новые коды в PROMOCODES и делай redeploy.
Использования хранятся в PostgreSQL, поэтому после перезапуска лимиты не сбрасываются.

Поля:
- amount: сколько рублей начислить на баланс;
- max_uses: сколько раз код можно активировать суммарно;
- active: включен ли код.

Каждый Telegram-пользователь может применить один и тот же код только один раз.
"""

PROMOCODES = {
    "FREE30": {
        "amount": 30,
        "max_uses": 5,
        "active": True,
    },
    "VIP100": {
        "amount": 100,
        "max_uses": 2,
        "active": True,
    },

    # Пример:
    # "MOON50": {
    #     "amount": 50,
    #     "max_uses": 100,
    #     "active": True,
    # },
}
