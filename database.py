import uuid
from typing import Optional

import asyncpg

from config import DATABASE_URL


_pool: Optional[asyncpg.Pool] = None


def _db_url() -> str:
    if DATABASE_URL.startswith("postgres://"):
        return "postgresql://" + DATABASE_URL[len("postgres://"):]
    return DATABASE_URL


async def init_db() -> None:
    global _pool
    _pool = await asyncpg.create_pool(_db_url(), min_size=1, max_size=5)

    async with _pool.acquire() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                telegram_id BIGINT PRIMARY KEY,
                username TEXT,
                balance NUMERIC(12,2) NOT NULL DEFAULT 0,
                payment_code TEXT UNIQUE NOT NULL,
                vpn_key TEXT,
                vpn_client_id TEXT,
                vpn_expires TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS vpn_sub_id TEXT")
        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS vpn_traffic_gb INTEGER")
        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS vpn_device_limit INTEGER DEFAULT 5")
        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS vpn_tariff_days INTEGER")
        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS vpn_extra_devices INTEGER NOT NULL DEFAULT 0")

        # Сохраняем старую таблицу донатов, чтобы миграция была безболезненной.
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS donations (
                donation_id BIGINT PRIMARY KEY,
                telegram_id BIGINT NOT NULL,
                amount NUMERIC(12,2) NOT NULL,
                currency TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )

        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                payment_id TEXT PRIMARY KEY,
                telegram_id BIGINT NOT NULL,
                amount NUMERIC(12,2) NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                confirmation_url TEXT,
                provider TEXT NOT NULL DEFAULT 'yookassa',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                credited_at TIMESTAMPTZ
            )
            """
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS payments_status_idx ON payments(status, created_at)"
        )

        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_redemptions (
                code TEXT NOT NULL,
                telegram_id BIGINT NOT NULL,
                amount NUMERIC(12,2) NOT NULL,
                redeemed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (code, telegram_id)
            )
            """
        )


async def close_db() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


def _required_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database is not initialized")
    return _pool


async def get_user(uid: int):
    pool = _required_pool()
    async with pool.acquire() as conn:
        return await conn.fetchrow("SELECT * FROM users WHERE telegram_id=$1", uid)


async def register_user(uid: int, username: str = ""):
    pool = _required_pool()
    existing = await get_user(uid)
    if existing:
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE users SET username=$1 WHERE telegram_id=$2",
                username or "",
                uid,
            )
        return await get_user(uid)

    while True:
        payment_code = uuid.uuid4().hex[:8].upper()
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO users (telegram_id, username, balance, payment_code)
                    VALUES ($1, $2, 0, $3)
                    """,
                    uid,
                    username or "",
                    payment_code,
                )
            break
        except asyncpg.UniqueViolationError:
            continue
    return await get_user(uid)


async def add_balance(uid: int, amount: float):
    pool = _required_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            """
            UPDATE users SET balance=balance+$1
            WHERE telegram_id=$2
            RETURNING balance
            """,
            amount,
            uid,
        )


async def subtract_balance(uid: int, amount: float):
    pool = _required_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            """
            UPDATE users SET balance=balance-$1
            WHERE telegram_id=$2 AND balance >= $1
            RETURNING balance
            """,
            amount,
            uid,
        )


async def save_vpn(
    uid: int,
    *,
    subscription: str,
    client_id: str,
    sub_id: str,
    expires,
    traffic_gb,
    device_limit: int,
    tariff_days: int,
) -> None:
    pool = _required_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE users
            SET vpn_key=$1,
                vpn_client_id=$2,
                vpn_sub_id=$3,
                vpn_expires=$4,
                vpn_traffic_gb=$5,
                vpn_device_limit=$6,
                vpn_tariff_days=$7
            WHERE telegram_id=$8
            """,
            subscription,
            client_id,
            sub_id,
            expires,
            traffic_gb,
            device_limit,
            tariff_days,
            uid,
        )


async def save_device_settings(uid: int, *, extra_devices: int, device_limit: int) -> None:
    pool = _required_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE users
            SET vpn_extra_devices=$1, vpn_device_limit=$2
            WHERE telegram_id=$3
            """,
            extra_devices,
            device_limit,
            uid,
        )


async def create_payment_intent(
    *,
    payment_id: str,
    uid: int,
    amount: int,
    confirmation_url: str,
    status: str = "pending",
):
    pool = _required_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO payments
                (payment_id, telegram_id, amount, status, confirmation_url)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (payment_id) DO NOTHING
            """,
            payment_id,
            uid,
            amount,
            status,
            confirmation_url,
        )


async def get_payment_intent(payment_id: str):
    pool = _required_pool()
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT * FROM payments WHERE payment_id=$1",
            payment_id,
        )


async def get_pending_payments(limit: int = 100):
    pool = _required_pool()
    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            SELECT * FROM payments
            WHERE status='pending'
              AND created_at > NOW() - INTERVAL '2 days'
            ORDER BY created_at ASC
            LIMIT $1
            """,
            limit,
        )


async def mark_payment_status(payment_id: str, status: str) -> None:
    pool = _required_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE payments SET status=$1 WHERE payment_id=$2 AND status<>'succeeded'",
            status,
            payment_id,
        )


async def credit_payment_once(payment_id: str):
    pool = _required_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                SELECT payment_id, telegram_id, amount, status
                FROM payments
                WHERE payment_id=$1
                FOR UPDATE
                """,
                payment_id,
            )
            if not row or row["status"] == "succeeded":
                return None

            await conn.execute(
                """
                UPDATE payments
                SET status='succeeded', credited_at=NOW()
                WHERE payment_id=$1
                """,
                payment_id,
            )
            new_balance = await conn.fetchval(
                """
                UPDATE users SET balance=balance+$1
                WHERE telegram_id=$2
                RETURNING balance
                """,
                row["amount"],
                row["telegram_id"],
            )
            return {
                "telegram_id": int(row["telegram_id"]),
                "amount": float(row["amount"]),
                "balance": float(new_balance),
            }


async def redeem_promo(uid: int, *, code: str, amount: int, max_uses: int):
    pool = _required_pool()
    normalized = code.strip().upper()

    async with pool.acquire() as conn:
        async with conn.transaction():
            # Не даём двум параллельным активациям превысить max_uses.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", normalized)

            exists = await conn.fetchval(
                "SELECT 1 FROM promo_redemptions WHERE code=$1 AND telegram_id=$2",
                normalized,
                uid,
            )
            if exists:
                return {"ok": False, "reason": "already_used"}

            used = await conn.fetchval(
                "SELECT COUNT(*) FROM promo_redemptions WHERE code=$1",
                normalized,
            )
            if int(used or 0) >= int(max_uses):
                return {"ok": False, "reason": "limit"}

            await conn.execute(
                """
                INSERT INTO promo_redemptions (code, telegram_id, amount)
                VALUES ($1, $2, $3)
                """,
                normalized,
                uid,
                amount,
            )
            balance = await conn.fetchval(
                """
                UPDATE users SET balance=balance+$1
                WHERE telegram_id=$2
                RETURNING balance
                """,
                amount,
                uid,
            )
            return {"ok": True, "balance": float(balance)}
