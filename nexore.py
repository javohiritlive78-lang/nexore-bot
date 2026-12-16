
import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import sqlite3
import time

from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import parse_qsl

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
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


# =========================================
# CONFIG
# =========================================

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("9137516749:AAEP7nNvg5Y90ZK8nZzz-V3O_M2fBUyrY1I", "9137516749:AAEP7nNvg5Y90ZK8nZzz-V3O_M2fBUyrY1I")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
PORT = int(os.getenv("PORT", "10000"))

ADMIN_ID = 7676544759

DB_PATH = BASE_DIR / "nexora.db"

logging.basicConfig(level=logging.INFO)

log = logging.getLogger("NEXORA")


# =========================================
# DATABASE
# =========================================

@contextmanager
def database():

    conn = sqlite3.connect(DB_PATH)

    conn.row_factory = sqlite3.Row

    try:
        yield conn
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def utcnow():

    return datetime.now(timezone.utc)


def timestamp():

    return utcnow().isoformat(timespec="seconds")


def init_database():

    with database() as db:

        db.execute("""
        CREATE TABLE IF NOT EXISTS users (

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
            last_daily TEXT
        )
        """)

        db.execute("""
        CREATE TABLE IF NOT EXISTS buildings (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            user_id INTEGER,
            building_type TEXT,

            level INTEGER DEFAULT 1,

            created_at TEXT,

            FOREIGN KEY(user_id) REFERENCES users(user_id)
        )
        """)

        db.execute("""
        CREATE TABLE IF NOT EXISTS activity (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            user_id INTEGER,
            action TEXT,
            details TEXT,
            created_at TEXT
        )
        """)

        db.execute("""
        CREATE TABLE IF NOT EXISTS world (

            key TEXT PRIMARY KEY,
            value TEXT
        )
        """)

        db.execute("""
        INSERT OR IGNORE INTO world(key,value)
        VALUES('echo','0')
        """)

        db.execute("""
        INSERT OR IGNORE INTO world(key,value)
        VALUES('event','NEXORA dunyosi ochildi')
        """)


def activity(user_id, action, details=""):

    with database() as db:

        db.execute("""
        INSERT INTO activity(
            user_id,action,details,created_at
        )
        VALUES(?,?,?,?)
        """, (
            user_id,
            action,
            details[:500],
            timestamp()
        ))


def register_user(user):

    full_name = " ".join(
        filter(None, [user.first_name, user.last_name])
    )

    with database() as db:

        db.execute("""
        INSERT INTO users(
            user_id,
            username,
            full_name,
            created_at,
            last_seen
        )
        VALUES(?,?,?,?,?)

        ON CONFLICT(user_id) DO UPDATE SET

            username=excluded.username,
            full_name=excluded.full_name,
            last_seen=excluded.last_seen
        """, (
            user.id,
            user.username,
            full_name,
            timestamp(),
            timestamp()
        ))

    activity(user.id, "Login", "O'yinga kirdi")


# =========================================
# BOT
# =========================================

bot = Bot(
    BOT_TOKEN or "000000:PLACEHOLDER",
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML
    )
)

dp = Dispatcher()


def start_keyboard(user_id):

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

    return InlineKeyboardMarkup(
        inline_keyboard=buttons
    )


@dp.message(CommandStart())
async def start(message: Message):

    register_user(message.from_user)

    await message.answer(
        """
🌌 <b>NEXORA</b>

<i>YOUR WORLD. YOUR LEGACY.</i>

O'z sivilizatsiyangni yarat!

🏙 Shahar qur.
⛏ Resurs yig'.
🔬 Texnologiyalarni o'rgan.
🗺 Yangi hududlarni kashf et.
👑 O'z imperiyangni rivojlantir.

💎 Boshlang'ich balans: 100 NEX
        """,
        reply_markup=start_keyboard(message.from_user.id)
    )


@dp.message(Command("admin"))
async def admin_command(message: Message):

    if message.from_user.id != ADMIN_ID:

        await message.answer("⛔ Ruxsat yo'q.")

        return

    await show_admin(message)


# =========================================
# ADMIN PANEL
# =========================================

def statistics():

    cutoff = (
        utcnow() - timedelta(hours=24)
    ).isoformat()

    today = utcnow().date().isoformat()

    with database() as db:

        total = db.execute(
            "SELECT COUNT(*) n FROM users"
        ).fetchone()["n"]

        active = db.execute(
            "SELECT COUNT(*) n FROM users WHERE last_seen>=?",
            (cutoff,)
        ).fetchone()["n"]

        new_users = db.execute(
            """
            SELECT COUNT(*) n FROM users
            WHERE substr(created_at,1,10)=?
            """,
            (today,)
        ).fetchone()["n"]

        nex = db.execute(
            "SELECT COALESCE(SUM(nex),0) n FROM users"
        ).fetchone()["n"]

        xp = db.execute(
            "SELECT COALESCE(SUM(xp),0) n FROM users"
        ).fetchone()["n"]

        buildings = db.execute(
            "SELECT COUNT(*) n FROM buildings"
        ).fetchone()["n"]

        events = db.execute(
            "SELECT COUNT(*) n FROM activity"
        ).fetchone()["n"]

    return {
        "total": total,
        "active": active,
        "new": new_users,
        "nex": nex,
        "xp": xp,
        "buildings": buildings,
        "events": events
    }


async def show_admin(target):

    s = statistics()

    text = f"""
🛡 <b>NEXORA ADMIN</b>

━━━━━━━━━━━━━━

👥 O'yinchilar: <b>{s['total']}</b>

🟢 Faol (24 soat): <b>{s['active']}</b>

🆕 Bugungi yangi: <b>{s['new']}</b>

💎 Jami NEX: <b>{s['nex']}</b>

⭐ Jami XP: <b>{s['xp']}</b>

🏙 Qurilgan binolar: <b>{s['buildings']}</b>

📜 Hodisalar: <b>{s['events']}</b>

━━━━━━━━━━━━━━

NEXORA boshqaruv markazi.
"""

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[

            [
                InlineKeyboardButton(
                    text="📊 Statistika",
                    callback_data="stats"
                )
            ],

            [
                InlineKeyboardButton(
                    text="📜 Oxirgi hodisalar",
                    callback_data="events"
                )
            ],

            [
                InlineKeyboardButton(
                    text="👥 O'yinchilar",
                    callback_data="users"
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

        await target.answer(
            text,
            reply_markup=keyboard
        )

    else:

        await target.message.edit_text(
            text,
            reply_markup=keyboard
        )


@dp.callback_query(F.data.in_({
    "admin", "stats", "events", "users"
}))
async def admin_callbacks(call: CallbackQuery):

    if call.from_user.id != ADMIN_ID:

        await call.answer(
            "Ruxsat yo'q!",
            show_alert=True
        )

        return

    if call.data == "admin":

        await show_admin(call)

    elif call.data == "stats":

        s = statistics()

        await call.message.edit_text(
            f"""
📊 <b>NEXORA STATISTIKASI</b>

👥 O'yinchilar: {s['total']}

🟢 Faol: {s['active']}

🆕 Bugun: {s['new']}

💎 NEX: {s['nex']}

⭐ XP: {s['xp']}

🏙 Binolar: {s['buildings']}

📜 Hodisalar: {s['events']}
""",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(
                        text="⬅️ Orqaga",
                        callback_data="admin"
                    )
                ]]
            )
        )

    elif call.data == "events":

        with database() as db:

            rows = db.execute("""
                SELECT * FROM activity
                ORDER BY id DESC
                LIMIT 15
            """).fetchall()

        lines = ["📜 <b>OXIRGI HODISALAR</b>\n"]

        for row in rows:

            lines.append(
                f"• <code>{row['user_id']}</code>\n"
                f"{html.escape(row['action'])}: "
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

    elif call.data == "users":

        with database() as db:

            rows = db.execute("""
                SELECT * FROM users
                ORDER BY last_seen DESC
                LIMIT 20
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


# =========================================
# TELEGRAM MINI APP AUTH
# =========================================

def verify_telegram(init_data):

    if not BOT_TOKEN or not init_data:

        raise HTTPException(
            401,
            "Telegram sessiyasi topilmadi"
        )

    try:

        data = dict(
            parse_qsl(
                init_data,
                keep_blank_values=True
            )
        )

        received_hash = data.pop("hash", None)

        data.pop("signature", None)

        if not received_hash:
            raise ValueError("Hash topilmadi")

        check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(data.items())
        )

        secret = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated = hmac.new(
            secret,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            calculated,
            received_hash
        ):

            raise ValueError("Hash noto'g'ri")

        auth_date = int(data["auth_date"])

        if time.time() - auth_date > 86400:

            raise ValueError("Sessiya eskirgan")

        return json.loads(data["user"])

    except Exception as e:

        log.warning("Telegram auth: %s", e)

        raise HTTPException(
            401,
            "Telegram autentifikatsiyasi xato"
        )


def authorized_user(init_data):

    user = verify_telegram(init_data)

    user_id = int(user["id"])

    with database() as db:

        row = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if not row:

            raise HTTPException(
                404,
                "Botga avval /start yuboring"
            )

        db.execute(
            "UPDATE users SET last_seen=? WHERE user_id=?",
            (timestamp(), user_id)
        )

    return user_id


# =========================================
# FASTAPI
# =========================================

app = FastAPI(title="NEXORA")


@app.get("/", response_class=HTMLResponse)
async def index():

    return HTML


@app.get("/api/state")
async def state(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(
        x_telegram_init_data
    )

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        buildings = db.execute(
            """
            SELECT building_type,level
            FROM buildings
            WHERE user_id=?
            """,
            (user_id,)
        ).fetchall()

    return {
        "name": user["full_name"],
        "nex": user["nex"],
        "metal": user["metal"],
        "crystal": user["crystal"],
        "energy": user["energy"],
        "xp": user["xp"],
        "level": user["level"],
        "profession": user["profession"],
        "buildings": [
            {
                "type": b["building_type"],
                "level": b["level"]
            }
            for b in buildings
        ]
    }


# =========================================
# BUILDING SYSTEM
# =========================================

BUILDINGS = {

    "house": {
        "name": "🏠 Uy-joy",
        "nex": 30,
        "metal": 10,
        "crystal": 0
    },

    "mine": {
        "name": "⛏ Kon",
        "nex": 50,
        "metal": 20,
        "crystal": 0
    },

    "power": {
        "name": "⚡ Energiya markazi",
        "nex": 80,
        "metal": 30,
        "crystal": 5
    },

    "lab": {
        "name": "🔬 Laboratoriya",
        "nex": 100,
        "metal": 40,
        "crystal": 15
    },

    "bank": {
        "name": "🏦 Bank",
        "nex": 120,
        "metal": 50,
        "crystal": 10
    },

    "port": {
        "name": "🚀 Kosmik port",
        "nex": 250,
        "metal": 100,
        "crystal": 50
    }
}


class BuildRequest(BaseModel):

    building: str


@app.post("/api/build")
async def build(
    data: BuildRequest,
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(
        x_telegram_init_data
    )

    if data.building not in BUILDINGS:

        raise HTTPException(
            400,
            "Bunday bino mavjud emas"
        )

    item = BUILDINGS[data.building]

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if user["nex"] < item["nex"]:

            raise HTTPException(
                400,
                "NEX yetarli emas"
            )

        if user["metal"] < item["metal"]:

            raise HTTPException(
                400,
                "Metall yetarli emas"
            )

        if user["crystal"] < item["crystal"]:

            raise HTTPException(
                400,
                "Kristall yetarli emas"
            )

        db.execute("""
            UPDATE users
            SET nex=nex-?,
                metal=metal-?,
                crystal=crystal-?,
                xp=xp+10,
                level=1+(xp+10)/100
            WHERE user_id=?
        """, (
            item["nex"],
            item["metal"],
            item["crystal"],
            user_id
        ))

        db.execute("""
            INSERT INTO buildings(
                user_id,building_type,created_at
            )
            VALUES(?,?,?)
        """, (
            user_id,
            data.building,
            timestamp()
        ))

    activity(
        user_id,
        "Bino qurildi",
        item["name"]
    )

    return {
        "ok": True,
        "message": item["name"] + " qurildi!"
    }


# =========================================
# DAILY TASK
# =========================================

@app.post("/api/daily")
async def daily(
    x_telegram_init_data: str = Header(default="")
):

    user_id = authorized_user(
        x_telegram_init_data
    )

    with database() as db:

        user = db.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if user["last_daily"]:

            last = datetime.fromisoformat(
                user["last_daily"]
            )

            if utcnow() - last < timedelta(hours=24):

                raise HTTPException(
                    429,
                    "Kunlik topshiriq bajarilgan"
                )

        db.execute("""
            UPDATE users
            SET nex=nex+10,
                xp=xp+5,
                level=1+(xp+5)/100,
                last_daily=?
            WHERE user_id=?
        """, (
            timestamp(),
            user_id
        ))

    activity(
        user_id,
        "Kunlik topshiriq",
        "+10 NEX, +5 XP"
    )

    return {
        "ok": True,
        "message": "+10 NEX va +5 XP olindi!"
    }


# =========================================
# MINI APP DESIGN
# =========================================

HTML = r"""
<!DOCTYPE html>
<html lang="uz">
<head>

<meta charset="UTF-8">

<meta name="viewport"
content="width=device-width,initial-scale=1">

<title>NEXORA</title>

<script src="https://telegram.org/js/telegram-web-app.js"></script>

<style>

* {
    box-sizing:border-box;
    margin:0;
    padding:0;
}

body {
    background:#080d19;
    color:white;
    font-family:Arial,sans-serif;
}

.container {
    max-width:650px;
    margin:auto;
    padding:18px;
}

.hero {
    padding:25px;
    border-radius:22px;
    background:linear-gradient(135deg,#16365a,#231b48);
    border:1px solid #385783;
    margin-bottom:17px;
}

.logo {
    font-size:34px;
    font-weight:900;
    letter-spacing:5px;
    color:#70dfff;
}

.sub {
    font-size:11px;
    color:#9eb7d7;
    letter-spacing:2px;
    margin-top:7px;
}

.welcome {
    margin-top:22px;
    font-size:20px;
    font-weight:bold;
}

.cards {
    display:grid;
    grid-template-columns:1fr 1fr;
    gap:11px;
}

.card {
    background:#121e33;
    border:1px solid #293e60;
    border-radius:17px;
    padding:16px;
}

.card small {
    color:#9cb2d0;
}

.value {
    margin-top:10px;
    font-size:25px;
    font-weight:bold;
}

.blue {
    color:#72dfff;
}

.purple {
    color:#bd9cff;
}

.gold {
    color:#ffdc86;
}

.title {
    margin:25px 0 12px;
    font-size:19px;
    font-weight:bold;
}

.buildings {
    display:grid;
    grid-template-columns:1fr 1fr;
    gap:10px;
}

.building {
    background:#14223b;
    border:1px solid #304768;
    padding:15px;
    border-radius:15px;
}

.building h3 {
    font-size:14px;
}

.building p {
    margin-top:8px;
    font-size:11px;
    color:#9fb1ca;
}

button {
    width:100%;
    padding:12px;
    border:0;
    border-radius:10px;
    margin-top:12px;
    background:linear-gradient(90deg,#278fc4,#7955ce);
    color:white;
    font-weight:bold;
    cursor:pointer;
}

button:disabled {
    opacity:.5;
}

.task {
    background:#14223b;
    border:1px solid #304768;
    padding:17px;
    border-radius:16px;
}

.task p {
    margin-top:9px;
    font-size:13px;
    line-height:1.5;
    color:#a9bad2;
}

.map {
    display:grid;
    grid-template-columns:repeat(3,1fr);
    gap:8px;
}

.region {
    text-align:center;
    padding:20px 5px;
    background:#162943;
    border:1px solid #365478;
    border-radius:13px;
    font-size:12px;
}

.message {
    margin-top:12px;
    font-size:13px;
    color:#79dfff;
}

.footer {
    text-align:center;
    color:#6e84a5;
    font-size:11px;
    padding:30px 0;
}

</style>
</head>

<body>

<div class="container">

    <div class="hero">

        <div class="logo">NEXORA</div>

        <div class="sub">
            YOUR WORLD. YOUR LEGACY.
        </div>

        <div class="welcome" id="welcome">
            Dunyo yuklanmoqda...
        </div>

        <p class="sub">
            O'z sivilizatsiyangni yarat.
        </p>

    </div>

    <div id="loading">
        🌌 NEXORA yuklanmoqda...
    </div>

    <div id="game" style="display:none">

        <div class="cards">

            <div class="card">
                <small>💎 NEX</small>
                <div class="value blue" id="nex">0</div>
            </div>

            <div class="card">
                <small>🏆 LEVEL</small>
                <div class="value gold" id="level">1</div>
            </div>

            <div class="card">
                <small>⚙️ METALL</small>
                <div class="value" id="metal">0</div>
            </div>

            <div class="card">
                <small>💠 KRISTALL</small>
                <div class="value purple" id="crystal">0</div>
            </div>

            <div class="card">
                <small>⚡ ENERGIYA</small>
                <div class="value gold" id="energy">0</div>
            </div>

            <div class="card">
                <small>⭐ XP</small>
                <div class="value purple" id="xp">0</div>
            </div>

        </div>

        <div class="title">
            🏙 SHAXSIY SHAHAR
        </div>

        <div class="cards" id="mybuildings"></div>

        <div class="title">
            🏗 QURILISH MARKAZI
        </div>

        <div class="buildings" id="buildings"></div>

        <div class="title">
            🗺 DUNYO XARITASI
        </div>

        <div class="map">

            <div class="region">
                🌳<br>VERDANT
            </div>

            <div class="region">
                ☀️<br>SOLARIS
            </div>

            <div class="region">
                ❄️<br>FROST
            </div>

            <div class="region">
                🌌<br>VOID
            </div>

            <div class="region">
                ✨<br>AETHER
            </div>

            <div class="region">
                🔒<br>UNKNOWN
            </div>

        </div>

        <div class="title">
            🔬 KUNLIK TOPSHIRIQ
        </div>

        <div class="task">

            <h3>🌌 Dunyo tadqiqoti</h3>

            <p>
                NEXORA dunyosini o'rganing.
                Bugungi mukofotingizni oling.
            </p>

            <p>
                💎 +10 NEX
                <br>
                ⭐ +5 XP
            </p>

            <button onclick="daily()">
                🚀 TOPSHIRIQNI BAJARISH
            </button>

        </div>

        <div class="message" id="message"></div>

    </div>

    <div class="footer">
        NEXORA © 2026
        <br>
        YOUR WORLD. YOUR LEGACY.
    </div>

</div>

<script>

const tg = window.Telegram.WebApp;

tg.ready();
tg.expand();

const initData = tg.initData;

const headers = {
    "Content-Type":"application/json",
    "X-Telegram-Init-Data":initData
};

const BUILDINGS = [

    {
        id:"house",
        name:"🏠 Uy-joy",
        nex:30,
        metal:10,
        crystal:0
    },

    {
        id:"mine",
        name:"⛏ Kon",
        nex:50,
        metal:20,
        crystal:0
    },

    {
        id:"power",
        name:"⚡ Energiya markazi",
        nex:80,
        metal:30,
        crystal:5
    },

    {
        id:"lab",
        name:"🔬 Laboratoriya",
        nex:100,
        metal:40,
        crystal:15
    },

    {
        id:"bank",
        name:"🏦 Bank",
        nex:120,
        metal:50,
        crystal:10
    },

    {
        id:"port",
        name:"🚀 Kosmik port",
        nex:250,
        metal:100,
        crystal:50
    }

];

async function api(url,method="GET",body=null){

    const options = {
        method,
        headers
    };

    if(body){
        options.body=JSON.stringify(body);
    }

    const response=await fetch(url,options);

    const result=await response.json();

    if(!response.ok){
        throw new Error(result.detail || "Xatolik");
    }

    return result;
}


function showMessage(text){

    document.getElementById("message").innerText=text;

}


async function loadGame(){

    if(!initData){

        document.getElementById("loading").innerText =
            "Telegram ichidagi Mini App orqali kiring.";

        return;

    }

    try{

        const user=await api("/api/state");

        document.getElementById("welcome").innerText =
            "Xush kelibsan, "+(user.name || "Sayyoh")+"!";

        document.getElementById("nex").innerText=user.nex;

        document.getElementById("metal").innerText=user.metal;

        document.getElementById("crystal").innerText=user.crystal;

        document.getElementById("energy").innerText=user.energy;

        document.getElementById("xp").innerText=user.xp;

        document.getElementById("level").innerText=user.level;

        document.getElementById("loading").style.display="none";

        document.getElementById("game").style.display="block";

        renderBuildings(user.buildings);

    }catch(error){

        document.getElementById("loading").innerText =
            "⚠️ "+error.message;

    }

}


function renderBuildings(myBuildings){

    const container=document.getElementById("buildings");

    container.innerHTML="";

    BUILDINGS.forEach(b=>{

        const div=document.createElement("div");

        div.className="building";

        const title=document.createElement("h3");

        title.textContent=b.name;

        const cost=document.createElement("p");

        cost.textContent=
            "💎 "+b.nex+
            " | ⚙️ "+b.metal+
            " | 💠 "+b.crystal;

        const button=document.createElement("button");

        button.textContent="QURISH";

        button.onclick=()=>build(b.id,button);

        div.append(title,cost,button);

        container.appendChild(div);

    });

    const mine=document.getElementById("mybuildings");

    mine.innerHTML="";

    if(myBuildings.length===0){

        mine.innerHTML=
            '<div class="card">🏗 Hozircha bino qurilmagan.</div>';

        return;

    }

    myBuildings.forEach(b=>{

        const item=document.createElement("div");

        item.className="card";

        item.textContent=
            b.type.toUpperCase()+" | LEVEL "+b.level;

        mine.appendChild(item);

    });

}


async function build(id,button){

    button.disabled=true;

    button.textContent="QURILMOQDA...";

    try{

        const result=await api(
            "/api/build",
            "POST",
            {building:id}
        );

        showMessage("✅ "+result.message);

        await loadGame();

    }catch(error){

        showMessage("⚠️ "+error.message);

    }finally{

        button.disabled=false;

        button.textContent="QURISH";

    }

}


async function daily(){

    try{

        const result=await api(
            "/api/daily",
            "POST"
        );

        showMessage("✅ "+result.message);

        await loadGame();

    }catch(error){

        showMessage("⚠️ "+error.message);

    }

}


loadGame();

</script>

</body>
</html>
"""


# =========================================
# START SERVER
# =========================================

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

        log.warning("BOT_TOKEN kiritilmagan.")

        return

    await dp.start_polling(bot)


async def main():

    init_database()

    log.info("NEXORA DATABASE READY")

    await asyncio.gather(
        run_web(),
        run_bot()
    )


if __name__ == "__main__":

    asyncio.run(main())
