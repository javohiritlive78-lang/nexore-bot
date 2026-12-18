
import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import sqlite3
import time

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
import uvicorn

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo
)


# =====================================================
# CONFIG
# =====================================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://nexore-bot.onrender.com").rstrip("/")
PORT = int(os.getenv("PORT", "10000"))

ADMIN_ID = 7676544759
DB_PATH = BASE_DIR / "nexora.db"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("NEXORA")


# =====================================================
# DATABASE
# =====================================================

@contextmanager
def database():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")

    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def now():
    return datetime.now(timezone.utc)


def stamp():
    return now().isoformat(timespec="seconds")


def log_event(user_id, action, details=""):
    with database() as db:
        db.execute("""
            INSERT INTO activity(user_id,action,details,created_at)
            VALUES(?,?,?,?)
        """, (user_id, action, details[:500], stamp()))


def init_database():
    with database() as db:

        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            nex INTEGER DEFAULT 100,
            metal INTEGER DEFAULT 100,
            crystal INTEGER DEFAULT 20,
            energy INTEGER DEFAULT 100,
            xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,
            profession TEXT DEFAULT 'Explorer',
            created_at TEXT,
            last_seen TEXT,
            last_daily TEXT,
            last_production TEXT
        );

        CREATE TABLE IF NOT EXISTS cities(
            user_id INTEGER PRIMARY KEY,
            city_name TEXT DEFAULT 'New Horizon',
            population INTEGER DEFAULT 10,
            happiness INTEGER DEFAULT 70,
            region TEXT DEFAULT 'VERDANT',
            created_at TEXT,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS buildings(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            building_type TEXT,
            level INTEGER DEFAULT 1,
            created_at TEXT,
            UNIQUE(user_id,building_type),
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS clans(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE,
            leader_id INTEGER,
            description TEXT DEFAULT '',
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS clan_members(
            user_id INTEGER PRIMARY KEY,
            clan_id INTEGER,
            role TEXT DEFAULT 'member',
            joined_at TEXT,
            FOREIGN KEY(clan_id) REFERENCES clans(id)
        );

        CREATE TABLE IF NOT EXISTS clan_alliances(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proposer_clan_id INTEGER NOT NULL,
            target_clan_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            UNIQUE(proposer_clan_id,target_clan_id),
            CHECK(proposer_clan_id <> target_clan_id),
            FOREIGN KEY(proposer_clan_id) REFERENCES clans(id),
            FOREIGN KEY(target_clan_id) REFERENCES clans(id)
        );

        CREATE TABLE IF NOT EXISTS world_participants(
            user_id INTEGER NOT NULL,
            event_key TEXT NOT NULL,
            participated_at TEXT NOT NULL,
            PRIMARY KEY(user_id,event_key),
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS market(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            seller_id INTEGER,
            resource TEXT,
            quantity INTEGER,
            price INTEGER,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS technologies(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            tech_key TEXT,
            created_at TEXT,
            UNIQUE(user_id,tech_key)
        );

        CREATE TABLE IF NOT EXISTS journeys(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            destination TEXT,
            status TEXT DEFAULT 'completed',
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS discoveries(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            zone TEXT,
            created_at TEXT,
            UNIQUE(user_id,zone)
        );

        CREATE TABLE IF NOT EXISTS activity(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            action TEXT,
            details TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS world(
            key TEXT PRIMARY KEY,
            value TEXT
        );

        CREATE TABLE IF NOT EXISTS world_history(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            event TEXT,
            details TEXT,
            created_at TEXT
        );
        """)

        # Old database compatibility
        columns = {
            r["name"]
            for r in db.execute("PRAGMA table_info(users)").fetchall()
        }

        migrations = {
            "last_daily": "TEXT",
            "last_production": "TEXT",
            "profession": "TEXT DEFAULT 'Explorer'",
            "metal": "INTEGER DEFAULT 100",
            "crystal": "INTEGER DEFAULT 20",
            "energy": "INTEGER DEFAULT 100",
            "xp": "INTEGER DEFAULT 0",
            "level": "INTEGER DEFAULT 1"
        }

        for name, definition in migrations.items():
            if name not in columns:
                db.execute(
                    f"ALTER TABLE users ADD COLUMN {name} {definition}"
                )

        defaults = {
            "world_event": "ECHO SIGNAL",
            "world_event_description": "NEXORA dunyosida yangi signal paydo bo'ldi.",
            "world_event_reward": "25",
            "echo_progress": "0"
        }

        for key, value in defaults.items():
            db.execute(
                "INSERT OR IGNORE INTO world(key,value) VALUES(?,?)",
                (key, value)
            )


# =====================================================
# GAME DATA
# =====================================================

BUILDINGS = {
    "house": {
        "name": "Uy-joy",
        "icon": "🏠",
        "nex": 30,
        "metal": 10,
        "crystal": 0,
        "population": 20,
        "metal_rate": 0,
        "energy_rate": 0
    },
    "mine": {
        "name": "Kon",
        "icon": "⛏",
        "nex": 50,
        "metal": 20,
        "crystal": 0,
        "population": 0,
        "metal_rate": 5,
        "energy_rate": -1
    },
    "power": {
        "name": "Energiya markazi",
        "icon": "⚡",
        "nex": 80,
        "metal": 30,
        "crystal": 5,
        "population": 0,
        "metal_rate": 0,
        "energy_rate": 8
    },
    "lab": {
        "name": "Laboratoriya",
        "icon": "🔬",
        "nex": 100,
        "metal": 40,
        "crystal": 15,
        "population": 0,
        "metal_rate": 0,
        "energy_rate": -2
    },
    "bank": {
        "name": "Bank",
        "icon": "🏦",
        "nex": 120,
        "metal": 50,
        "crystal": 10,
        "population": 0,
        "metal_rate": 0,
        "energy_rate": 0
    },
    "port": {
        "name": "Kosmodrom",
        "icon": "🚀",
        "nex": 250,
        "metal": 100,
        "crystal": 50,
        "population": 0,
        "metal_rate": 0,
        "energy_rate": -5
    }
}

TECHNOLOGIES = {
    "agriculture": {
        "name": "🌱 Aqlli qishloq xo'jaligi",
        "nex": 50,
        "metal": 10,
        "crystal": 0,
        "description": "Shahar aholisining o'sishini yaxshilaydi."
    },
    "mining": {
        "name": "⛏ Nano-kon texnologiyasi",
        "nex": 100,
        "metal": 30,
        "crystal": 5,
        "description": "Konlar ishlab chiqarishini kuchaytiradi."
    },
    "energy": {
        "name": "⚡ Fusion energiyasi",
        "nex": 150,
        "metal": 40,
        "crystal": 20,
        "description": "Energiya markazi samaradorligini oshiradi."
    },
    "space": {
        "name": "🚀 Kosmik navigatsiya",
        "nex": 250,
        "metal": 60,
        "crystal": 50,
        "description": "Kosmik sayohatlarni ochadi."
    },
    "echo": {
        "name": "🌌 ECHO tahlili",
        "nex": 300,
        "metal": 50,
        "crystal": 100,
        "description": "Maxfiy hududlar haqida ma'lumot beradi."
    }
}

RESOURCES = {"nex", "metal", "crystal", "energy"}

REGIONS = [
    "VERDANT",
    "SOLARIS",
    "FROST",
    "VOID",
    "AETHER"
]

SECRET_ZONES = {
    "ancient_core": {
        "name": "🏛 Ancient Core",
        "tech": "echo",
        "description": "Qadimiy sivilizatsiya izlari."
    },
    "crystal_cavern": {
        "name": "💎 Crystal Cavern",
        "tech": "mining",
        "description": "Noyob kristallar joylashgan hudud."
    },
    "outer_frontier": {
        "name": "🪐 Outer Frontier",
        "tech": "space",
        "description": "Yangi kosmik hudud."
    }
}


# =====================================================
# PLAYER REGISTRATION
# =====================================================

def register_user(user):

    full_name = " ".join(
        filter(None, [user.first_name, user.last_name])
    )

    with database() as db:

        db.execute("""
            INSERT INTO users(
                user_id,username,full_name,created_at,
                last_seen,last_production
            )
            VALUES(?,?,?,?,?,?)

            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                full_name=excluded.full_name,
                last_seen=excluded.last_seen
        """, (
            user.id,
            user.username,
            full_name,
            stamp(),
            stamp(),
            stamp()
        ))

        db.execute("""
            INSERT OR IGNORE INTO cities(user_id,created_at)
            VALUES(?,?)
        """, (user.id, stamp()))

    log_event(user.id, "Login", "O'yinga kirdi")


# =====================================================
# PRODUCTION SYSTEM
# =====================================================

def collect_production(user_id):

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if not user:
            return

        last = user["last_production"]

        if not last:
            db.execute(
                "UPDATE users SET last_production=? WHERE user_id=?",
                (stamp(), user_id)
            )
            return

        try:
            last_time = datetime.fromisoformat(last)
            elapsed = max(
                0,
                min(24 * 60, int((now() - last_time).total_seconds() // 60))
            )
        except Exception:
            elapsed = 0

        if elapsed <= 0:
            return

        buildings = db.execute("""
            SELECT building_type,level
            FROM buildings
            WHERE user_id=?
        """, (user_id,)).fetchall()

        metal_rate = 0
        energy_rate = 0

        for building in buildings:

            info = BUILDINGS.get(building["building_type"])

            if not info:
                continue

            level = building["level"]

            metal_rate += info["metal_rate"] * level
            energy_rate += info["energy_rate"] * level

        techs = {
            r["tech_key"]
            for r in db.execute(
                "SELECT tech_key FROM technologies WHERE user_id=?",
                (user_id,)
            ).fetchall()
        }

        if "mining" in techs:
            metal_rate = int(metal_rate * 1.5)

        if "energy" in techs:
            energy_rate = int(energy_rate * 1.5)

        metal_gain = metal_rate * elapsed
        energy_gain = energy_rate * elapsed

        # Production is capped to avoid excessive offline accumulation.
        db.execute("""
            UPDATE users
            SET metal=MAX(0,MIN(100000,metal+?)),
                energy=MAX(0,MIN(100000,energy+?)),
                last_production=?
            WHERE user_id=?
        """, (
            metal_gain,
            energy_gain,
            stamp(),
            user_id
        ))


# =====================================================
# TELEGRAM BOT
# =====================================================

bot = Bot(
    BOT_TOKEN or "000000:PLACEHOLDER",
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher()


def main_keyboard(user_id):

    buttons = []

    if WEBAPP_URL.startswith("https://"):

        buttons.append([
            InlineKeyboardButton(
                text="🌌 NEXORA O'YINIGA KIRISH",
                web_app=WebAppInfo(url=WEBAPP_URL)
            )
        ])

    if user_id == ADMIN_ID:

        buttons.append([
            InlineKeyboardButton(
                text="🛡 ADMIN PANEL",
                callback_data="admin"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


@dp.message(CommandStart())
async def start(message: Message):

    register_user(message.from_user)

    await message.answer(
        """
🌌 <b>NEXORA</b>

<i>YOUR WORLD. YOUR LEGACY.</i>

O'z sivilizatsiyangni yarat!

🏙 Shahar qur.
⛏ Resurs ishlab chiqar.
🔬 Texnologiyalarni o'rgan.
🗺 Yangi hududlarni och.
👥 Klanlarga qo'shil.
🚀 Kosmosni kashf et.

💎 Boshlang'ich balans: 100 NEX
""",
        reply_markup=main_keyboard(message.from_user.id)
    )


@dp.message(Command("admin"))
async def admin_command(message: Message):

    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ Ruxsat yo'q.")
        return

    await show_admin(message)


# =====================================================
# ADMIN MONITORING
# =====================================================

def get_statistics():

    cutoff = (
        now() - timedelta(hours=24)
    ).isoformat()

    today = now().date().isoformat()

    with database() as db:

        total = db.execute(
            "SELECT COUNT(*) n FROM users"
        ).fetchone()["n"]

        active = db.execute(
            "SELECT COUNT(*) n FROM users WHERE last_seen>=?",
            (cutoff,)
        ).fetchone()["n"]

        new_users = db.execute("""
            SELECT COUNT(*) n FROM users
            WHERE substr(created_at,1,10)=?
        """, (today,)).fetchone()["n"]

        total_nex = db.execute(
            "SELECT COALESCE(SUM(nex),0) n FROM users"
        ).fetchone()["n"]

        total_buildings = db.execute(
            "SELECT COUNT(*) n FROM buildings"
        ).fetchone()["n"]

        total_clans = db.execute(
            "SELECT COUNT(*) n FROM clans"
        ).fetchone()["n"]

        market_items = db.execute(
            "SELECT COUNT(*) n FROM market"
        ).fetchone()["n"]

        activity_count = db.execute(
            "SELECT COUNT(*) n FROM activity"
        ).fetchone()["n"]

    return {
        "users": total,
        "active": active,
        "new": new_users,
        "nex": total_nex,
        "buildings": total_buildings,
        "clans": total_clans,
        "market": market_items,
        "activity": activity_count
    }


async def show_admin(target):

    s = get_statistics()

    text = f"""
🛡 <b>NEXORA ADMIN MONITORING</b>

👥 O'yinchilar: <b>{s['users']}</b>
🟢 Faol (24 soat): <b>{s['active']}</b>
🆕 Bugun: <b>{s['new']}</b>

💎 Jami NEX: <b>{s['nex']}</b>
🏙 Binolar: <b>{s['buildings']}</b>
👥 Klanlar: <b>{s['clans']}</b>
🛒 Bozor e'lonlari: <b>{s['market']}</b>
📜 Hodisalar: <b>{s['activity']}</b>
"""

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📊 Statistika",
                    callback_data="admin_stats"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📜 Hodisalar",
                    callback_data="admin_events"
                )
            ],
            [
                InlineKeyboardButton(
                    text="👥 O'yinchilar",
                    callback_data="admin_users"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Yangilash",
                    callback_data="admin"
                )
            ]
        ]
    )

    if isinstance(target, Message):
        await target.answer(text, reply_markup=keyboard)
    else:
        await target.message.edit_text(text, reply_markup=keyboard)


@dp.callback_query(F.data.startswith("admin"))
async def admin_callbacks(call: CallbackQuery):

    if call.from_user.id != ADMIN_ID:
        await call.answer("Ruxsat yo'q!", show_alert=True)
        return

    if call.data == "admin":
        await show_admin(call)

    elif call.data == "admin_stats":
        await show_admin(call)

    elif call.data == "admin_events":

        with database() as db:
            rows = db.execute("""
                SELECT * FROM activity
                ORDER BY id DESC LIMIT 15
            """).fetchall()

        lines = ["📜 <b>OXIRGI HODISALAR</b>\n"]

        for row in rows:
            lines.append(
                f"• <code>{row['user_id']}</code> "
                f"{html.escape(row['action'])}\n"
                f"{html.escape(row['details'] or '')}\n"
                f"<i>{row['created_at']}</i>"
            )

        if not rows:
            lines.append("Hodisalar mavjud emas.")

        await call.message.edit_text(
            "\n\n".join(lines),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(
                        text="⬅️ Orqaga",
                        callback_data="admin"
                    )
                ]]
            )
        )

    elif call.data == "admin_users":

        with database() as db:
            rows = db.execute("""
                SELECT * FROM users
                ORDER BY last_seen DESC LIMIT 20
            """).fetchall()

        lines = ["👥 <b>O'YINCHILAR</b>\n"]

        for row in rows:
            lines.append(
                f"• {html.escape(row['full_name'] or 'Noma’lum')}\n"
                f"ID: <code>{row['user_id']}</code>\n"
                f"Level: {row['level']} | NEX: {row['nex']}"
            )

        if not rows:
            lines.append("O'yinchilar yo'q.")

        await call.message.edit_text(
            "\n\n".join(lines),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(
                        text="⬅️ Orqaga",
                        callback_data="admin"
                    )
                ]]
            )
        )

    await call.answer()


# =====================================================
# MINI APP AUTHENTICATION
# =====================================================

def verify_telegram(init_data):
    """Validate Telegram Mini App initData using the bot-token HMAC.

    For bot-token validation Telegram's data-check-string excludes only
    the `hash` field. If Telegram includes `signature`, it remains in the
    HMAC data-check-string.
    """
    if not BOT_TOKEN:
        log.error("BOT_TOKEN Render Environment'da sozlanmagan")
        raise HTTPException(503, "Server BOT_TOKEN sozlamasi topilmadi")

    if not init_data:
        raise HTTPException(
            401,
            "Telegram initData kelmadi. Mini App'ni bot ichidan oching."
        )

    try:
        pairs = parse_qsl(init_data, keep_blank_values=True)
        data = dict(pairs)

        received_hash = data.pop("hash", None)
        if not received_hash:
            raise ValueError("initData ichida hash mavjud emas")

        # Telegram bot-token validation: exclude hash only.
        check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            key=b"WebAppData",
            msg=BOT_TOKEN.encode("utf-8"),
            digestmod=hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            key=secret_key,
            msg=check_string.encode("utf-8"),
            digestmod=hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            raise ValueError(
                "HMAC mos kelmadi: Render BOT_TOKEN aynan shu botnikiligini tekshiring"
            )

        auth_date = int(data["auth_date"])
        age = time.time() - auth_date
        if age < -60:
            raise ValueError("auth_date kelajak vaqtini ko'rsatmoqda")
        if age > 86400:
            raise ValueError("Telegram sessiyasi eskirgan; Mini App'ni qayta oching")

        user_raw = data.get("user")
        if not user_raw:
            raise ValueError("initData ichida user maydoni yo'q")

        user = json.loads(user_raw)
        if not isinstance(user, dict) or not user.get("id"):
            raise ValueError("Telegram user ma'lumoti noto'g'ri")

        return user

    except HTTPException:
        raise
    except Exception as error:
        log.warning("Mini App authentication failed: %s", error)
        raise HTTPException(
            401,
            "Telegram autentifikatsiyasi muvaffaqiyatsiz. "
            "Bot tokeni va Mini App sessiyasini tekshiring."
        )


def authorized_user(init_data):

    user = verify_telegram(init_data)
    user_id = int(user["id"])

    with database() as db:

        row = db.execute(
            "SELECT user_id FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if not row:
            raise HTTPException(
                404,
                "Avval botga /start yuboring"
            )

        db.execute(
            "UPDATE users SET last_seen=? WHERE user_id=?",
            (stamp(), user_id)
        )

    collect_production(user_id)

    return user_id


# =====================================================
# API MODELS
# =====================================================

class BuildRequest(BaseModel):
    building: str


class ClanRequest(BaseModel):
    name: str = Field(min_length=3, max_length=24)


class AllianceRequest(BaseModel):
    target_clan_id: int = Field(gt=0)


class MarketRequest(BaseModel):
    resource: str
    quantity: int = Field(gt=0, le=100000)
    price: int = Field(gt=0, le=1000000)


class BuyRequest(BaseModel):
    listing_id: int


class TechnologyRequest(BaseModel):
    technology: str


class JourneyRequest(BaseModel):
    destination: str


class DiscoveryRequest(BaseModel):
    zone: str


# =====================================================
# FASTAPI
# =====================================================

app = FastAPI(title="NEXORA GAME")


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML


@app.get("/health")
async def health():
    return {"status": "ok", "project": "NEXORA"}


# =====================================================
# PLAYER STATE AND CITY STATISTICS
# =====================================================

@app.get("/api/state")
async def player_state(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        city = db.execute(
            "SELECT * FROM cities WHERE user_id=?",
            (user_id,)
        ).fetchone()

        buildings = db.execute("""
            SELECT building_type,level
            FROM buildings
            WHERE user_id=?
        """, (user_id,)).fetchall()

        techs = db.execute("""
            SELECT tech_key FROM technologies
            WHERE user_id=?
        """, (user_id,)).fetchall()

        clan = db.execute("""
            SELECT c.id,c.name,cm.role
            FROM clan_members cm
            JOIN clans c ON c.id=cm.clan_id
            WHERE cm.user_id=?
        """, (user_id,)).fetchone()

        discoveries = db.execute("""
            SELECT zone FROM discoveries WHERE user_id=?
        """, (user_id,)).fetchall()

    population = city["population"]

    for building in buildings:
        info = BUILDINGS.get(building["building_type"])
        if info:
            population += info["population"] * building["level"]

    return {
        "id": user_id,
        "name": user["full_name"],
        "nex": user["nex"],
        "metal": user["metal"],
        "crystal": user["crystal"],
        "energy": user["energy"],
        "xp": user["xp"],
        "level": user["level"],
        "profession": user["profession"],
        "city": city["city_name"],
        "population": population,
        "happiness": city["happiness"],
        "region": city["region"],
        "buildings": [
            {
                "type": b["building_type"],
                "name": BUILDINGS[b["building_type"]]["name"],
                "level": b["level"]
            }
            for b in buildings
            if b["building_type"] in BUILDINGS
        ],
        "technologies": [t["tech_key"] for t in techs],
        "clan": clan["name"] if clan else None,
        "discoveries": [d["zone"] for d in discoveries]
    }


# =====================================================
# BUILDING: CONSTRUCT AND UPGRADE
# =====================================================

@app.post("/api/build")
async def build(
    data: BuildRequest,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    if data.building not in BUILDINGS:
        raise HTTPException(400, "Bunday bino mavjud emas")

    info = BUILDINGS[data.building]

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        existing = db.execute("""
            SELECT * FROM buildings
            WHERE user_id=? AND building_type=?
        """, (user_id, data.building)).fetchone()

        if existing:
            level = existing["level"]
            cost_nex = info["nex"] * level
            cost_metal = info["metal"] * level
            cost_crystal = info["crystal"] * level
        else:
            level = 0
            cost_nex = info["nex"]
            cost_metal = info["metal"]
            cost_crystal = info["crystal"]

        if user["nex"] < cost_nex:
            raise HTTPException(400, "NEX yetarli emas")

        if user["metal"] < cost_metal:
            raise HTTPException(400, "Metall yetarli emas")

        if user["crystal"] < cost_crystal:
            raise HTTPException(400, "Kristall yetarli emas")

        db.execute("""
            UPDATE users
            SET nex=nex-?,
                metal=metal-?,
                crystal=crystal-?,
                xp=xp+10,
                level=1+CAST((xp+10)/100 AS INTEGER)
            WHERE user_id=?
        """, (
            cost_nex,
            cost_metal,
            cost_crystal,
            user_id
        ))

        if existing:

            db.execute("""
                UPDATE buildings
                SET level=level+1
                WHERE user_id=? AND building_type=?
            """, (user_id, data.building))

            action = "Bino yangilandi"

        else:

            db.execute("""
                INSERT INTO buildings(
                    user_id,building_type,created_at
                )
                VALUES(?,?,?)
            """, (
                user_id,
                data.building,
                stamp()
            ))

            action = "Bino qurildi"

    log_event(user_id, action, info["name"])

    return {
        "ok": True,
        "message": info["name"] + " muvaffaqiyatli bajarildi."
    }


# =====================================================
# DAILY TASK
# =====================================================

@app.post("/api/daily")
async def daily(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if user["last_daily"]:

            last = datetime.fromisoformat(user["last_daily"])

            if now() - last < timedelta(hours=24):
                raise HTTPException(
                    429,
                    "Kunlik topshiriqni keyinroq bajaring."
                )

        db.execute("""
            UPDATE users
            SET nex=nex+10,
                xp=xp+5,
                level=1+CAST((xp+5)/100 AS INTEGER),
                last_daily=?
            WHERE user_id=?
        """, (stamp(), user_id))

    log_event(user_id, "Kunlik topshiriq", "+10 NEX, +5 XP")

    return {
        "ok": True,
        "message": "+10 NEX va +5 XP olindi!"
    }


# =====================================================
# CLANS AND ALLIANCES
# =====================================================

@app.get("/api/clans")
async def list_clans(
    x_telegram_init_data: str = Header(default="")
):

    authorized_user(x_telegram_init_data)

    with database() as db:

        rows = db.execute("""
            SELECT
                c.id,c.name,c.description,
                COUNT(cm.user_id) AS members
            FROM clans c
            LEFT JOIN clan_members cm ON cm.clan_id=c.id
            GROUP BY c.id
            ORDER BY members DESC
            LIMIT 30
        """).fetchall()

    return {
        "clans": [dict(r) for r in rows]
    }


@app.post("/api/clans/create")
async def create_clan(
    data: ClanRequest,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    name = data.name.strip()

    with database() as db:

        existing = db.execute(
            "SELECT user_id FROM clan_members WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if existing:
            raise HTTPException(400, "Siz allaqachon klan a'zosisiz")

        try:

            cursor = db.execute("""
                INSERT INTO clans(name,leader_id,created_at)
                VALUES(?,?,?)
            """, (name, user_id, stamp()))

            clan_id = cursor.lastrowid

            db.execute("""
                INSERT INTO clan_members(
                    user_id,clan_id,role,joined_at
                )
                VALUES(?,?,?,?)
            """, (user_id, clan_id, "leader", stamp()))

        except sqlite3.IntegrityError:
            raise HTTPException(400, "Bu klan nomi band")

    log_event(user_id, "Klan yaratildi", name)

    return {"ok": True, "message": name + " klani yaratildi"}


@app.post("/api/clans/join")
async def join_clan(
    data: dict,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    try:
        clan_id = int(data.get("clan_id"))
    except Exception:
        raise HTTPException(400, "Klan ID noto'g'ri")

    with database() as db:

        membership = db.execute(
            "SELECT user_id FROM clan_members WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if membership:
            raise HTTPException(400, "Siz allaqachon klan a'zosisiz")

        clan = db.execute(
            "SELECT * FROM clans WHERE id=?",
            (clan_id,)
        ).fetchone()

        if not clan:
            raise HTTPException(404, "Klan topilmadi")

        db.execute("""
            INSERT INTO clan_members(
                user_id,clan_id,role,joined_at
            )
            VALUES(?,?,?,?)
        """, (user_id, clan_id, "member", stamp()))

    log_event(user_id, "Klanga qo'shildi", clan["name"])

    return {"ok": True, "message": "Klanga qo'shildingiz"}


# =====================================================
# CLAN ALLIANCES
# =====================================================

@app.get("/api/alliances")
async def list_alliances(
    x_telegram_init_data: str = Header(default="")
):
    user_id = authorized_user(x_telegram_init_data)
    with database() as db:
        membership = db.execute(
            "SELECT clan_id,role FROM clan_members WHERE user_id=?",
            (user_id,)
        ).fetchone()
        if not membership:
            return {"alliances": [], "my_clan_id": None, "is_leader": False}
        rows = db.execute("""
            SELECT a.id,a.proposer_clan_id,a.target_clan_id,a.status,a.created_at,
                   p.name AS proposer_name,t.name AS target_name
            FROM clan_alliances a
            JOIN clans p ON p.id=a.proposer_clan_id
            JOIN clans t ON t.id=a.target_clan_id
            WHERE a.proposer_clan_id=? OR a.target_clan_id=?
            ORDER BY a.id DESC
        """, (membership["clan_id"], membership["clan_id"])).fetchall()
    return {
        "alliances": [dict(r) for r in rows],
        "my_clan_id": membership["clan_id"],
        "is_leader": membership["role"] == "leader"
    }


@app.post("/api/alliances")
async def propose_alliance(
    data: AllianceRequest,
    x_telegram_init_data: str = Header(default="")
):
    user_id = authorized_user(x_telegram_init_data)
    with database() as db:
        membership = db.execute(
            "SELECT clan_id,role FROM clan_members WHERE user_id=?",
            (user_id,)
        ).fetchone()
        if not membership or membership["role"] != "leader":
            raise HTTPException(403, "Ittifoq taklifini faqat klan rahbari yuboradi")
        target = db.execute(
            "SELECT id FROM clans WHERE id=?", (data.target_clan_id,)
        ).fetchone()
        if not target:
            raise HTTPException(404, "Klan topilmadi")
        if data.target_clan_id == membership["clan_id"]:
            raise HTTPException(400, "O'z klaningizga taklif yubora olmaysiz")
        existing = db.execute("""
            SELECT id,status FROM clan_alliances
            WHERE (proposer_clan_id=? AND target_clan_id=?)
               OR (proposer_clan_id=? AND target_clan_id=?)
        """, (membership["clan_id"], data.target_clan_id,
              data.target_clan_id, membership["clan_id"])).fetchone()
        if existing:
            raise HTTPException(400, "Bu klan bilan taklif yoki ittifoq allaqachon mavjud")
        db.execute("""
            INSERT INTO clan_alliances(proposer_clan_id,target_clan_id,status,created_at)
            VALUES(?,?, 'pending', ?)
        """, (membership["clan_id"], data.target_clan_id, stamp()))
    log_event(user_id, "Ittifoq taklifi", f"Klan ID: {data.target_clan_id}")
    return {"ok": True, "message": "Ittifoq taklifi yuborildi"}


@app.post("/api/alliances/{alliance_id}/accept")
async def accept_alliance(
    alliance_id: int,
    x_telegram_init_data: str = Header(default="")
):
    user_id = authorized_user(x_telegram_init_data)
    with database() as db:
        membership = db.execute(
            "SELECT clan_id,role FROM clan_members WHERE user_id=?",
            (user_id,)
        ).fetchone()
        if not membership or membership["role"] != "leader":
            raise HTTPException(403, "Ittifoqni faqat klan rahbari tasdiqlaydi")
        proposal = db.execute(
            "SELECT * FROM clan_alliances WHERE id=? AND target_clan_id=? AND status='pending'",
            (alliance_id, membership["clan_id"])
        ).fetchone()
        if not proposal:
            raise HTTPException(404, "Kutilayotgan taklif topilmadi")
        db.execute(
            "UPDATE clan_alliances SET status='accepted' WHERE id=?",
            (alliance_id,)
        )
    log_event(user_id, "Ittifoq qabul qilindi", f"Taklif ID: {alliance_id}")
    return {"ok": True, "message": "Ittifoq muvaffaqiyatli tuzildi"}


# =====================================================
# MARKETPLACE
# =====================================================

@app.get("/api/market")
async def market(
    x_telegram_init_data: str = Header(default="")
):

    authorized_user(x_telegram_init_data)

    with database() as db:

        rows = db.execute("""
            SELECT
                m.id,m.seller_id,m.resource,
                m.quantity,m.price,m.created_at,
                u.username,u.full_name
            FROM market m
            LEFT JOIN users u ON u.user_id=m.seller_id
            ORDER BY m.id DESC
            LIMIT 50
        """).fetchall()

    return {"items": [dict(r) for r in rows]}


@app.post("/api/market/sell")
async def market_sell(
    data: MarketRequest,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    resource = data.resource.lower()

    if resource not in RESOURCES:
        raise HTTPException(400, "Noto'g'ri resurs")

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if user[resource] < data.quantity:
            raise HTTPException(400, "Resurs yetarli emas")

        db.execute(
            f"UPDATE users SET {resource}={resource}-? WHERE user_id=?",
            (data.quantity, user_id)
        )

        db.execute("""
            INSERT INTO market(
                seller_id,resource,quantity,price,created_at
            )
            VALUES(?,?,?,?,?)
        """, (
            user_id,
            resource,
            data.quantity,
            data.price,
            stamp()
        ))

    log_event(
        user_id,
        "Bozorga joylandi",
        f"{data.quantity} {resource}, {data.price} NEX"
    )

    return {"ok": True, "message": "E'lon bozorga joylandi"}


@app.post("/api/market/buy")
async def market_buy(
    data: BuyRequest,
    x_telegram_init_data: str = Header(default="")
):

    buyer_id = authorized_user(x_telegram_init_data)

    with database() as db:

        item = db.execute(
            "SELECT * FROM market WHERE id=?",
            (data.listing_id,)
        ).fetchone()

        if not item:
            raise HTTPException(404, "E'lon topilmadi")

        if item["seller_id"] == buyer_id:
            raise HTTPException(400, "O'z e'loningizni sotib olmaysiz")

        buyer = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (buyer_id,)
        ).fetchone()

        if buyer["nex"] < item["price"]:
            raise HTTPException(400, "NEX yetarli emas")

        seller = db.execute(
            "SELECT user_id FROM users WHERE user_id=?",
            (item["seller_id"],)
        ).fetchone()

        if not seller:
            raise HTTPException(404, "Sotuvchi topilmadi")

        db.execute(
            "UPDATE users SET nex=nex-? WHERE user_id=?",
            (item["price"], buyer_id)
        )

        db.execute(
            "UPDATE users SET nex=nex+? WHERE user_id=?",
            (item["price"], item["seller_id"])
        )

        db.execute(
            f"UPDATE users SET {item['resource']}={item['resource']}+? WHERE user_id=?",
            (item["quantity"], buyer_id)
        )

        db.execute(
            "DELETE FROM market WHERE id=?",
            (data.listing_id,)
        )

    log_event(buyer_id, "Bozordan xarid", item["resource"])

    log_event(
        item["seller_id"],
        "Bozorda sotildi",
        item["resource"]
    )

    return {"ok": True, "message": "Xarid muvaffaqiyatli!"}


# =====================================================
# TECHNOLOGY TREE
# =====================================================

@app.get("/api/technologies")
async def technology_list(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    with database() as db:

        researched = {
            r["tech_key"]
            for r in db.execute(
                "SELECT tech_key FROM technologies WHERE user_id=?",
                (user_id,)
            ).fetchall()
        }

    result = []

    for key, info in TECHNOLOGIES.items():

        result.append({
            "key": key,
            "name": info["name"],
            "description": info["description"],
            "nex": info["nex"],
            "metal": info["metal"],
            "crystal": info["crystal"],
            "researched": key in researched
        })

    return {"technologies": result}


@app.post("/api/technologies/research")
async def research(
    data: TechnologyRequest,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    key = data.technology

    if key not in TECHNOLOGIES:
        raise HTTPException(400, "Texnologiya topilmadi")

    tech = TECHNOLOGIES[key]

    with database() as db:

        existing = db.execute("""
            SELECT id FROM technologies
            WHERE user_id=? AND tech_key=?
        """, (user_id, key)).fetchone()

        if existing:
            raise HTTPException(400, "Bu texnologiya o'rganilgan")

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if user["nex"] < tech["nex"]:
            raise HTTPException(400, "NEX yetarli emas")

        if user["metal"] < tech["metal"]:
            raise HTTPException(400, "Metall yetarli emas")

        if user["crystal"] < tech["crystal"]:
            raise HTTPException(400, "Kristall yetarli emas")

        db.execute("""
            UPDATE users
            SET nex=nex-?,
                metal=metal-?,
                crystal=crystal-?,
                xp=xp+20,
                level=1+CAST((xp+20)/100 AS INTEGER)
            WHERE user_id=?
        """, (
            tech["nex"],
            tech["metal"],
            tech["crystal"],
            user_id
        ))

        db.execute("""
            INSERT INTO technologies(user_id,tech_key,created_at)
            VALUES(?,?,?)
        """, (user_id, key, stamp()))

    log_event(user_id, "Texnologiya o'rganildi", tech["name"])

    return {"ok": True, "message": tech["name"] + " ochildi"}


# =====================================================
# TRANSPORT AND SPACEPORT
# =====================================================

@app.get("/api/journeys")
async def journeys(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    with database() as db:

        port = db.execute("""
            SELECT level FROM buildings
            WHERE user_id=? AND building_type='port'
        """, (user_id,)).fetchone()

        rows = db.execute("""
            SELECT destination,status,created_at
            FROM journeys
            WHERE user_id=?
            ORDER BY id DESC LIMIT 20
        """, (user_id,)).fetchall()

    return {
        "port_level": port["level"] if port else 0,
        "journeys": [dict(r) for r in rows]
    }


@app.post("/api/journeys")
async def travel(
    data: JourneyRequest,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    destination = data.destination.upper()

    if destination not in REGIONS:
        raise HTTPException(400, "Hudud topilmadi")

    with database() as db:

        port = db.execute("""
            SELECT level FROM buildings
            WHERE user_id=? AND building_type='port'
        """, (user_id,)).fetchone()

        if not port:
            raise HTTPException(400, "Avval kosmodrom quring")

        tech = db.execute("""
            SELECT id FROM technologies
            WHERE user_id=? AND tech_key='space'
        """, (user_id,)).fetchone()

        if not tech:
            raise HTTPException(
                400,
                "Avval Kosmik navigatsiya texnologiyasini o'rganing"
            )

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        cost = 20

        if user["energy"] < cost:
            raise HTTPException(400, "Energiya yetarli emas")

        db.execute(
            "UPDATE users SET energy=energy-? WHERE user_id=?",
            (cost, user_id)
        )

        db.execute("""
            INSERT INTO journeys(
                user_id,destination,status,created_at
            )
            VALUES(?,?,?,?)
        """, (user_id, destination, "completed", stamp()))

        db.execute("""
            UPDATE cities SET region=? WHERE user_id=?
        """, (destination, user_id))

    log_event(user_id, "Sayohat", destination)

    return {
        "ok": True,
        "message": destination + " hududiga sayohat qilindi!"
    }


# =====================================================
# GLOBAL EVENTS AND ECHO HISTORY
# =====================================================

@app.get("/api/world")
async def world(
    x_telegram_init_data: str = Header(default="")
):

    authorized_user(x_telegram_init_data)

    with database() as db:

        settings = {
            r["key"]: r["value"]
            for r in db.execute(
                "SELECT * FROM world"
            ).fetchall()
        }

        history = db.execute("""
            SELECT event,details,created_at
            FROM world_history
            ORDER BY id DESC LIMIT 20
        """).fetchall()

    return {
        "event": settings.get("world_event", "ECHO SIGNAL"),
        "description": settings.get(
            "world_event_description",
            "Yangi signal"
        ),
        "reward": int(settings.get("world_event_reward", "25")),
        "echo_progress": int(settings.get("echo_progress", "0")),
        "history": [dict(r) for r in history]
    }


@app.post("/api/world/participate")
async def participate(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    with database() as db:

        event_row = db.execute(
            "SELECT value FROM world WHERE key='world_event'"
        ).fetchone()
        event_key = (event_row["value"] if event_row else "ECHO SIGNAL")[:100]
        already = db.execute(
            "SELECT 1 FROM world_participants WHERE user_id=? AND event_key=?",
            (user_id, event_key)
        ).fetchone()
        if already:
            raise HTTPException(400, "Siz bu global hodisada allaqachon qatnashgansiz")

        db.execute("""
            INSERT INTO world_participants(user_id,event_key,participated_at)
            VALUES(?,?,?)
        """, (user_id, event_key, stamp()))

        db.execute("""
            UPDATE users
            SET nex=nex+25,xp=xp+10,
                level=1+CAST((xp+10)/100 AS INTEGER)
            WHERE user_id=?
        """, (user_id,))

        db.execute("""
            UPDATE world
            SET value=CAST(value AS INTEGER)+1
            WHERE key='echo_progress'
        """)

        db.execute("""
            INSERT INTO world_history(
                user_id,event,details,created_at
            )
            VALUES(?,?,?,?)
        """, (
            user_id,
            "ECHO signal",
            "O'yinchi global hodisada qatnashdi",
            stamp()
        ))

    log_event(user_id, "Global hodisa", "ECHO signal")

    return {
        "ok": True,
        "message": "+25 NEX va +10 XP olindi"
    }


# =====================================================
# SECRET ZONES
# =====================================================

@app.get("/api/discoveries")
async def discoveries(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    with database() as db:

        techs = {
            r["tech_key"]
            for r in db.execute(
                "SELECT tech_key FROM technologies WHERE user_id=?",
                (user_id,)
            ).fetchall()
        }

        opened = {
            r["zone"]
            for r in db.execute(
                "SELECT zone FROM discoveries WHERE user_id=?",
                (user_id,)
            ).fetchall()
        }

    zones = []

    for key, info in SECRET_ZONES.items():

        zones.append({
            "key": key,
            "name": info["name"],
            "description": info["description"],
            "opened": key in opened,
            "available": info["tech"] in techs
        })

    return {"zones": zones}


@app.post("/api/discoveries")
async def discover(
    data: DiscoveryRequest,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(x_telegram_init_data)

    key = data.zone

    if key not in SECRET_ZONES:
        raise HTTPException(404, "Hudud topilmadi")

    info = SECRET_ZONES[key]

    with database() as db:

        tech = db.execute("""
            SELECT id FROM technologies
            WHERE user_id=? AND tech_key=?
        """, (user_id, info["tech"])).fetchone()

        if not tech:
            raise HTTPException(
                400,
                "Kerakli texnologiya hali o'rganilmagan"
            )

        existing = db.execute("""
            SELECT id FROM discoveries
            WHERE user_id=? AND zone=?
        """, (user_id, key)).fetchone()

        if existing:
            raise HTTPException(400, "Hudud avval ochilgan")

        db.execute("""
            INSERT INTO discoveries(user_id,zone,created_at)
            VALUES(?,?,?)
        """, (user_id, key, stamp()))

        db.execute("""
            UPDATE users SET nex=nex+50,crystal=crystal+10
            WHERE user_id=?
        """, (user_id,))

    log_event(user_id, "Maxfiy hudud ochildi", info["name"])

    return {
        "ok": True,
        "message": info["name"] + " ochildi! +50 NEX, +10 kristall"
    }


# =====================================================
# CITY RANKING
# =====================================================

@app.get("/api/ranking")
async def ranking(
    x_telegram_init_data: str = Header(default="")
):

    authorized_user(x_telegram_init_data)

    with database() as db:

        rows = db.execute("""
            SELECT
                u.user_id,
                u.full_name,
                u.level,
                u.xp,
                c.city_name,
                c.population
            FROM users u
            LEFT JOIN cities c ON c.user_id=u.user_id
            ORDER BY u.level DESC,u.xp DESC
            LIMIT 30
        """).fetchall()

    return {
        "ranking": [dict(r) for r in rows]
    }


# =====================================================
# ADMIN WEB MONITORING
# =====================================================

@app.get("/api/admin")
async def admin_monitor(
    x_telegram_init_data: str = Header(default="")
):

    user = verify_telegram(x_telegram_init_data)

    if int(user["id"]) != ADMIN_ID:
        raise HTTPException(403, "Admin ruxsati kerak")

    stats = get_statistics()

    with database() as db:

        recent = db.execute("""
            SELECT user_id,action,details,created_at
            FROM activity
            ORDER BY id DESC LIMIT 25
        """).fetchall()

    return {
        "statistics": stats,
        "recent_activity": [dict(r) for r in recent]
    }


# =====================================================
# MINI APP UI
# =====================================================

HTML = r"""
<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NEXORA</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>

<style>
*{box-sizing:border-box;margin:0;padding:0}
body{
 background:#080d19;color:#fff;font-family:Arial,sans-serif;
 min-height:100vh
}
.container{max-width:680px;margin:auto;padding:16px}
.hero{
 padding:23px;border-radius:21px;
 background:linear-gradient(135deg,#17385c,#261b4b);
 border:1px solid #385783;margin-bottom:15px
}
.logo{font-size:34px;font-weight:900;letter-spacing:5px;color:#70dfff}
.sub{font-size:11px;color:#a9bfd9;letter-spacing:2px;margin-top:7px}
.welcome{font-size:19px;font-weight:bold;margin-top:20px}
.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:9px}
.card,.panel{
 background:#121e33;border:1px solid #293e60;
 border-radius:15px;padding:14px
}
.card small{color:#9cb2d0;font-size:11px}
.value{font-size:24px;font-weight:bold;margin-top:8px}
.blue{color:#72dfff}
.gold{color:#ffdc86}
.purple{color:#bd9cff}
.title{font-size:18px;font-weight:bold;margin:22px 0 11px}
.nav{
 display:grid;grid-template-columns:repeat(3,1fr);
 gap:7px;margin:17px 0
}
.nav button{margin:0;padding:11px 5px;font-size:11px}
button{
 border:0;border-radius:10px;padding:12px;
 color:white;background:linear-gradient(90deg,#278fc4,#7955ce);
 font-weight:bold;cursor:pointer;margin-top:9px;width:100%
}
button:disabled{opacity:.45}
input,select{
 width:100%;padding:12px;border-radius:10px;
 background:#0c1729;color:white;border:1px solid #385274;
 margin-top:8px
}
.item{
 background:#14243c;border:1px solid #2e4567;
 padding:13px;border-radius:13px;margin-bottom:9px
}
.item p{font-size:12px;color:#a9bad2;margin-top:6px;line-height:1.5}
.item button{font-size:12px}
.page{display:none}
.page.active{display:block}
.message{font-size:13px;color:#80dfff;margin-top:10px;line-height:1.5}
.muted{font-size:12px;color:#9eb1cb;line-height:1.6}
table{width:100%;font-size:12px;border-collapse:collapse}
td{padding:8px 4px;border-bottom:1px solid #283b58}
.footer{text-align:center;color:#647d9f;font-size:11px;padding:25px}
</style>
</head>

<body>
<div class="container">

<div class="hero">
 <div class="logo">NEXORA</div>
 <div class="sub">YOUR WORLD. YOUR LEGACY.</div>
 <div class="welcome" id="welcome">Dunyo yuklanmoqda...</div>
 <div class="sub">O'z sivilizatsiyangni yarat.</div>
</div>

<div id="loading" class="panel">🌌 NEXORA yuklanmoqda...</div>

<div id="game" style="display:none">

<div class="stats">
 <div class="card"><small>💎 NEX</small><div class="value blue" id="nex">0</div></div>
 <div class="card"><small>🏆 LEVEL</small><div class="value gold" id="level">1</div></div>
 <div class="card"><small>⚙️ METALL</small><div class="value" id="metal">0</div></div>
 <div class="card"><small>💠 KRISTALL</small><div class="value purple" id="crystal">0</div></div>
 <div class="card"><small>⚡ ENERGIYA</small><div class="value gold" id="energy">0</div></div>
 <div class="card"><small>👥 AHOLI</small><div class="value" id="population">0</div></div>
</div>

<div class="nav">
 <button onclick="showPage('city')">🏙 Shahar</button>
 <button onclick="showPage('build')">🏗 Qurilish</button>
 <button onclick="showPage('tech')">🔬 Texnologiya</button>
 <button onclick="showPage('clans')">👥 Klanlar</button>
 <button onclick="showPage('market')">🛒 Bozor</button>
 <button onclick="showPage('space')">🚀 Kosmos</button>
 <button onclick="showPage('world')">🌍 Dunyo</button>
 <button onclick="showPage('ranking')">🏆 Reyting</button>
 <button onclick="showPage('admin')">🛡 Monitoring</button>
</div>

<div class="page active" id="city">
 <div class="title">🏙 SHAXSIY SHAHAR</div>
 <div class="panel">
  <h3 id="cityname">New Horizon</h3>
  <p class="muted" id="cityinfo"></p>
  <p class="muted">Hudud: <b id="region"></b></p>
  <p class="muted">Kayfiyat: <b id="happiness"></b></p>
 </div>
 <div class="title">🏢 QURILGAN BINOLAR</div>
 <div id="mybuildings"></div>
 <div class="title">📅 KUNLIK TOPSHIRIQ</div>
 <div class="panel">
  <p class="muted">Kunlik mukofot: +10 NEX va +5 XP.</p>
  <button onclick="daily()">🚀 TOPSHIRIQNI BAJARISH</button>
 </div>
</div>

<div class="page" id="build">
 <div class="title">🏗 QURILISH MARKAZI</div>
 <p class="muted">Bino qurish yoki mavjud binoni yangilash mumkin.</p>
 <div id="buildinglist"></div>
</div>

<div class="page" id="tech">
 <div class="title">🔬 TEXNOLOGIYALAR DARAXTI</div>
 <div id="techlist"></div>
</div>

<div class="page" id="clans">
 <div class="title">👥 KLANLAR VA ITTIFOQLAR</div>
 <div class="panel">
  <input id="clanname" placeholder="Yangi klan nomi">
  <button onclick="createClan()">KLAN YARATISH</button>
 </div>
 <div class="title">MAVJUD KLANLAR</div>
 <div id="clanlist"></div>
 <div class="title">🤝 ITTIFOQLAR</div>
 <p class="muted">Klan rahbarlari boshqa klanlarga ittifoq taklifi yuborishi va kelgan taklifni tasdiqlashi mumkin.</p>
 <div id="alliancelist"></div>
</div>

<div class="page" id="market">
 <div class="title">🛒 SAVDO BOZORI</div>
 <div class="panel">
  <select id="sellresource">
   <option value="metal">Metall</option>
   <option value="crystal">Kristall</option>
   <option value="energy">Energiya</option>
   <option value="nex">NEX</option>
  </select>
  <input id="sellquantity" type="number" min="1" placeholder="Miqdor">
  <input id="sellprice" type="number" min="1" placeholder="Umumiy narx (NEX)">
  <button onclick="sellResource()">BOZORGA JOYLASH</button>
 </div>
 <div class="title">SOTUVDAGI RESURSLAR</div>
 <div id="marketlist"></div>
</div>

<div class="page" id="space">
 <div class="title">🚀 TRANSPORT VA KOSMODROM</div>
 <div class="panel">
  <p class="muted">Kosmodrom va Kosmik navigatsiya texnologiyasi kerak.</p>
  <select id="destination">
   <option>VERDANT</option>
   <option>SOLARIS</option>
   <option>FROST</option>
   <option>VOID</option>
   <option>AETHER</option>
  </select>
  <button onclick="travel()">HUDUDGA SAYOHAT</button>
 </div>
 <div class="title">🪐 SAYOHATLAR</div>
 <div id="journeylist"></div>
</div>

<div class="page" id="world">
 <div class="title">🌍 GLOBAL DUNYO</div>
 <div class="panel">
  <h3 id="eventname">ECHO SIGNAL</h3>
  <p class="muted" id="eventdesc"></p>
  <button onclick="participate()">GLOBAL HODISADA QATNASHISH</button>
  <p class="muted" id="echoprogress"></p>
 </div>
 <div class="title">🌌 ECHO DUNYO TARIXI</div>
 <div id="history"></div>
 <div class="title">🔐 MAXFIY HUDUDLAR</div>
 <div id="zones"></div>
</div>

<div class="page" id="ranking">
 <div class="title">🏆 SHAHARLAR REYTINGI</div>
 <div id="rankinglist"></div>
</div>

<div class="page" id="admin">
 <div class="title">🛡 ADMIN MONITORING</div>
 <div id="adminstats" class="panel">
  Admin ma'lumotlari yuklanmoqda...
 </div>
 <div class="title">📜 OXIRGI HARAKATLAR</div>
 <div id="adminactivity"></div>
</div>

<div class="message" id="message"></div>

</div>
<div class="footer">NEXORA © 2026</div>
</div>

<script>
const tg=window.Telegram.WebApp;
tg.ready();
tg.expand();

const initData=tg.initData;

const headers={
 "Content-Type":"application/json",
 "X-Telegram-Init-Data":initData
};

let state=null;

async function api(url,method="GET",body=null){
 const options={method,headers};
 if(body!==null) options.body=JSON.stringify(body);

 const response=await fetch(url,options);
 const result=await response.json();

 if(!response.ok) throw new Error(result.detail||"Xatolik");
 return result;
}

function message(text){
 document.getElementById("message").innerText=text;
}

function showPage(id){
 document.querySelectorAll(".page").forEach(
  p=>p.classList.remove("active")
 );
 document.getElementById(id).classList.add("active");

 const actions={
  city:loadState,
  build:loadBuildings,
  tech:loadTech,
  clans:loadClans,
  market:loadMarket,
  space:loadJourneys,
  world:loadWorld,
  ranking:loadRanking,
  admin:loadAdmin
 };

 if(actions[id]) actions[id]();
}

setInterval(()=>{
 const adminPage=document.getElementById("admin");
 if(adminPage && adminPage.classList.contains("active")) loadAdmin();
},15000);

async function loadState(){
 state=await api("/api/state");

 document.getElementById("welcome").innerText=
  "Xush kelibsan, "+(state.name||"Sayyoh")+"!";

 for(const key of ["nex","metal","crystal","energy","level","population"]){
  document.getElementById(key).innerText=state[key];
 }

 document.getElementById("cityname").innerText=state.city;
 document.getElementById("cityinfo").innerText=
  "Aholi: "+state.population+" | XP: "+state.xp;
 document.getElementById("region").innerText=state.region;
 document.getElementById("happiness").innerText=state.happiness+"%";

 const box=document.getElementById("mybuildings");
 box.innerHTML="";

 if(!state.buildings.length){
  box.innerHTML='<div class="item">Hozircha bino qurilmagan.</div>';
 }

 state.buildings.forEach(b=>{
  const item=document.createElement("div");
  item.className="item";
  item.textContent=b.name+" — Level "+b.level;
  box.appendChild(item);
 });
}

async function loadBuildings(){
 const box=document.getElementById("buildinglist");
 box.innerHTML="";

 const buildings=[
  ["house","🏠 Uy-joy",30,10,0],
  ["mine","⛏ Kon",50,20,0],
  ["power","⚡ Energiya markazi",80,30,5],
  ["lab","🔬 Laboratoriya",100,40,15],
  ["bank","🏦 Bank",120,50,10],
  ["port","🚀 Kosmodrom",250,100,50]
 ];

 for(const b of buildings){
  const item=document.createElement("div");
  item.className="item";

  const title=document.createElement("h3");
  title.textContent=b[1];

  const cost=document.createElement("p");
  cost.textContent="💎 "+b[2]+" NEX | ⚙️ "+b[3]+" Metall | 💠 "+b[4]+" Kristall";

  const btn=document.createElement("button");
  btn.textContent="QURISH / YANGILASH";
  btn.onclick=()=>build(b[0],btn);

  item.append(title,cost,btn);
  box.appendChild(item);
 }
}

async function build(id,btn){
 btn.disabled=true;
 try{
  const r=await api("/api/build","POST",{building:id});
  message("✅ "+r.message);
  await loadState();
 }catch(e){
  message("⚠️ "+e.message);
 }finally{
  btn.disabled=false;
 }
}

async function daily(){
 try{
  const r=await api("/api/daily","POST");
  message("✅ "+r.message);
  await loadState();
 }catch(e){message("⚠️ "+e.message);}
}

async function loadTech(){
 const r=await api("/api/technologies");
 const box=document.getElementById("techlist");
 box.innerHTML="";

 r.technologies.forEach(t=>{
  const item=document.createElement("div");
  item.className="item";

  const title=document.createElement("h3");
  title.textContent=t.name;

  const desc=document.createElement("p");
  desc.textContent=t.description;

  const cost=document.createElement("p");
  cost.textContent="NEX: "+t.nex+" | Metall: "+t.metal+" | Kristall: "+t.crystal;

  const btn=document.createElement("button");
  btn.textContent=t.researched?"✅ O'RGANILGAN":"O'RGANISH";
  btn.disabled=t.researched;
  btn.onclick=async()=>{
   try{
    const result=await api("/api/technologies/research","POST",{technology:t.key});
    message("✅ "+result.message);
    loadTech();
    loadState();
   }catch(e){message("⚠️ "+e.message);}
  };

  item.append(title,desc,cost,btn);
  box.appendChild(item);
 });
}

async function loadClans(){
 const r=await api("/api/clans");
 const box=document.getElementById("clanlist");
 box.innerHTML="";

 r.clans.forEach(c=>{
  const item=document.createElement("div");
  item.className="item";

  const title=document.createElement("h3");
  title.textContent=c.name;

  const desc=document.createElement("p");
  desc.textContent="A'zolar: "+c.members;

  const btn=document.createElement("button");
  btn.textContent="KLAN GA QO'SHILISH";
  btn.onclick=async()=>{
   try{
    const result=await api("/api/clans/join","POST",{clan_id:c.id});
    message("✅ "+result.message);
    loadClans();
   }catch(e){message("⚠️ "+e.message);}
  };
  const ally=document.createElement("button");
  ally.textContent="🤝 ITTIFOQ TAKLIF QILISH";
  ally.style.background="linear-gradient(90deg,#9b6b24,#bd8d3b)";
  ally.onclick=async()=>{
   try{
    const result=await api("/api/alliances","POST",{target_clan_id:c.id});
    message("✅ "+result.message);
    loadAlliances();
   }catch(e){message("⚠️ "+e.message);}
  };

  item.append(title,desc,btn,ally);
  box.appendChild(item);
 });
 await loadAlliances();
}

async function loadAlliances(){
 const box=document.getElementById("alliancelist");
 if(!box) return;
 box.innerHTML="";
 try{
  const r=await api("/api/alliances");
  if(!r.alliances.length){box.textContent="Hozircha ittifoq yoki taklif yo'q.";return;}
  r.alliances.forEach(a=>{
   const div=document.createElement("div");
   div.className="item";
   const title=document.createElement("h3");
   title.textContent=a.proposer_name+" ↔ "+a.target_name;
   const status=document.createElement("p");
   status.textContent=a.status==="accepted"?"✅ Ittifoq faol":"⏳ Taklif kutilmoqda";
   div.append(title,status);
   if(a.status==="pending" && a.target_clan_id===r.my_clan_id && r.is_leader){
    const accept=document.createElement("button");
    accept.textContent="TAKLIFNI QABUL QILISH";
    accept.onclick=async()=>{
     try{
      const result=await api("/api/alliances/"+a.id+"/accept","POST");
      message("✅ "+result.message);
      loadAlliances();
     }catch(e){message("⚠️ "+e.message);}
    };
    div.appendChild(accept);
   }
   box.appendChild(div);
  });
 }catch(e){box.textContent="Ittifoqlarni yuklab bo'lmadi: "+e.message;}
}

async function createClan(){
 const name=document.getElementById("clanname").value.trim();
 try{
  const r=await api("/api/clans/create","POST",{name});
  message("✅ "+r.message);
  document.getElementById("clanname").value="";
  loadClans();
 }catch(e){message("⚠️ "+e.message);}
}

async function loadMarket(){
 const r=await api("/api/market");
 const box=document.getElementById("marketlist");
 box.innerHTML="";

 r.items.forEach(item=>{
  const div=document.createElement("div");
  div.className="item";

  const title=document.createElement("h3");
  title.textContent=item.resource.toUpperCase()+" — "+item.quantity;

  const desc=document.createElement("p");
  desc.textContent="Narx: "+item.price+" NEX | Sotuvchi: "+(item.full_name||item.seller_id);

  const btn=document.createElement("button");
  btn.textContent="SOTIB OLISH";
  btn.onclick=async()=>{
   try{
    const result=await api("/api/market/buy","POST",{listing_id:item.id});
    message("✅ "+result.message);
    loadMarket();
    loadState();
   }catch(e){message("⚠️ "+e.message);}
  };

  div.append(title,desc,btn);
  box.appendChild(div);
 });
}

async function sellResource(){
 const resource=document.getElementById("sellresource").value;
 const quantity=Number(document.getElementById("sellquantity").value);
 const price=Number(document.getElementById("sellprice").value);

 try{
  const r=await api("/api/market/sell","POST",{resource,quantity,price});
  message("✅ "+r.message);
  loadMarket();
  loadState();
 }catch(e){message("⚠️ "+e.message);}
}

async function loadJourneys(){
 const r=await api("/api/journeys");
 const box=document.getElementById("journeylist");
 box.innerHTML="";

 const status=document.createElement("p");
 status.className="muted";
 status.textContent="Kosmodrom darajasi: "+r.port_level;
 box.appendChild(status);

 r.journeys.forEach(j=>{
  const div=document.createElement("div");
  div.className="item";
  div.textContent=j.destination+" — "+j.created_at;
  box.appendChild(div);
 });
}

async function travel(){
 const destination=document.getElementById("destination").value;
 try{
  const r=await api("/api/journeys","POST",{destination});
  message("🚀 "+r.message);
  loadJourneys();
  loadState();
 }catch(e){message("⚠️ "+e.message);}
}

async function loadWorld(){
 const r=await api("/api/world");

 document.getElementById("eventname").innerText=r.event;
 document.getElementById("eventdesc").innerText=r.description;
 document.getElementById("echoprogress").innerText=
  "🌌 ECHO qatnashuvchilari: "+r.echo_progress;

 const history=document.getElementById("history");
 history.innerHTML="";

 r.history.forEach(h=>{
  const div=document.createElement("div");
  div.className="item";
  div.textContent=h.event+" — "+h.details+" | "+h.created_at;
  history.appendChild(div);
 });

 const d=await api("/api/discoveries");
 const zones=document.getElementById("zones");
 zones.innerHTML="";

 d.zones.forEach(z=>{
  const div=document.createElement("div");
  div.className="item";

  const title=document.createElement("h3");
  title.textContent=z.name;

  const desc=document.createElement("p");
  desc.textContent=z.description;

  const btn=document.createElement("button");
  btn.textContent=z.opened?"✅ OCHILGAN":"HUDUDNI OCHISH";
  btn.disabled=z.opened||!z.available;

  btn.onclick=async()=>{
   try{
    const result=await api("/api/discoveries","POST",{zone:z.key});
    message("🌌 "+result.message);
    loadWorld();
    loadState();
   }catch(e){message("⚠️ "+e.message);}
  };

  div.append(title,desc,btn);
  zones.appendChild(div);
 });
}

async function participate(){
 try{
  const r=await api("/api/world/participate","POST");
  message("🌍 "+r.message);
  loadWorld();
  loadState();
 }catch(e){message("⚠️ "+e.message);}
}

async function loadRanking(){
 const r=await api("/api/ranking");
 const box=document.getElementById("rankinglist");
 box.innerHTML="";

 r.ranking.forEach((p,i)=>{
  const div=document.createElement("div");
  div.className="item";
  div.textContent=
   (i+1)+". "+(p.city_name||p.full_name||"Shahar")+
   " | Level "+p.level+
   " | Aholi "+(p.population||0);
  box.appendChild(div);
 });
}

async function loadAdmin(){
 const box=document.getElementById("adminstats");
 const activity=document.getElementById("adminactivity");

 try{
  const r=await api("/api/admin");
  const s=r.statistics;

  box.innerHTML="";
  const pre=document.createElement("p");
  pre.className="muted";
  pre.textContent=
   "O'yinchilar: "+s.users+
   "\nFaol: "+s.active+
   "\nBugungi yangi: "+s.new+
   "\nJami NEX: "+s.nex+
   "\nBinolar: "+s.buildings+
   "\nKlanlar: "+s.clans+
   "\nBozor e'lonlari: "+s.market+
   "\nHodisalar: "+s.activity;

  box.appendChild(pre);

  activity.innerHTML="";
  r.recent_activity.forEach(a=>{
   const div=document.createElement("div");
   div.className="item";
   div.textContent=a.user_id+" | "+a.action+" | "+a.details+" | "+a.created_at;
   activity.appendChild(div);
  });

 }catch(e){
  box.textContent="Bu bo'lim faqat admin uchun.";
  activity.innerHTML="";
 }
}

async function start(){

 if(!initData){
  document.getElementById("loading").innerText=
   "Telegram ichidagi Mini App orqali oching.";
  return;
 }

 try{
  await loadState();
  document.getElementById("loading").style.display="none";
  document.getElementById("game").style.display="block";
 }catch(e){
  document.getElementById("loading").innerText="⚠️ "+e.message;
 }
}

start();
</script>
</body>
</html>
"""


# =====================================================
# SERVER START
# =====================================================

async def run_web():

    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=PORT,
        log_level="info"
    )

    server = uvicorn.Server(config)
    await server.serve()


async def run_bot():

    if not BOT_TOKEN:
        log.warning("BOT_TOKEN kiritilmagan. Bot ishga tushmaydi.")
        return

    await dp.start_polling(bot)


async def main():

    init_database()

    log.info("NEXORA DATABASE READY")

    if not WEBAPP_URL.startswith("https://"):
        log.warning(
            "WEBAPP_URL HTTPS manzil emas. "
            "Mini App Telegram ichida ochilmaydi."
        )

    await asyncio.gather(
        run_web(),
        run_bot()
    )


if __name__ == "__main__":
    asyncio.run(main())
