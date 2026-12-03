import os
import io
import json
import time
import base64
import asyncio
import threading
import urllib.request
from datetime import datetime, timezone, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from aiogram import Bot, Dispatcher, F
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    BotCommand,
    BotCommandScopeChat,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    LabeledPrice,
    PreCheckoutQuery,
)
from groq import Groq


# Заглушка порта для Render
class SimpleHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html")
        self.end_headers()
        self.wfile.write(b"Bot is alive!")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html")
        self.end_headers()

    def log_message(self, format, *args):
        pass


def run_server():
    server = HTTPServer(("0.0.0.0", 10000), SimpleHandler)
    server.serve_forever()


threading.Thread(target=run_server, daemon=True).start()

TOKEN = os.environ.get("TOKEN", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
UPSTASH_REDIS_REST_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "").rstrip("/")
UPSTASH_REDIS_REST_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())
groq_client = Groq(api_key=GROQ_API_KEY, timeout=45.0)

MAX_HISTORY = 40
CONTEXT_HISTORY_LIMIT = 16
DB_FILE = os.environ.get("DB_PATH", "chat_memory.json")
REDIS_DB_KEY = "bro_mentor:db_v1"
DB_LOCK = threading.Lock()
WELCOME_REQUESTS = 20
DAILY_REQUESTS = 5
DEFAULT_TZ_OFFSET = 3
CHANNEL_URL = "https://t.me/bro_mentor_tg"

VALID_MODES = ("support", "bro", "mentor")
DEFAULT_MODE = "bro"

VALID_NOTIF_FREQS = (0, 1, 2, 4)
DEFAULT_NOTIF_FREQ = 1
NOTIF_SLOTS = {
    1: [(18, 0)],
    2: [(13, 0), (19, 0)],
    4: [(9, 30), (13, 30), (18, 0), (21, 30)],
}
MAX_SILENT_DAYS_FOR_NOTIF = 7

STAR_PACKS = {
    "buy_100": {"requests": 100, "stars": 150, "label": "100 запросов — 150 ⭐️"},
    "buy_200": {"requests": 200, "stars": 250, "label": "200 запросов — 250 ⭐️"},
    "buy_500": {"requests": 500, "stars": 500, "label": "500 запросов — 500 ⭐️"},
}

TZ_PRESETS = {
    "tz_2": 2,
    "tz_3": 3,
    "tz_5": 5,
    "tz_7": 7,
    "tz_0": 0,
    "tz_-5": -5,
}


class OnboardingSurvey(StatesGroup):
    user_name = State()
    bot_name = State()
    interests = State()
    problems = State()


START_LANG_KEYBOARD = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(text="🇷🇺 Русский", callback_data="start_lang_ru"),
            InlineKeyboardButton(text="🇬🇧 English", callback_data="start_lang_en"),
        ]
    ]
)

LANG_KEYBOARD = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang_ru"),
            InlineKeyboardButton(text="🇬🇧 English", callback_data="lang_en"),
        ]
    ]
)


def get_mode_keyboard(lang: str = "ru") -> InlineKeyboardMarkup:
    if lang == "en":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🤝 Support", callback_data="mode_support")],
                [InlineKeyboardButton(text="😎 Just bro", callback_data="mode_bro")],
                [InlineKeyboardButton(text="🎯 Mentor", callback_data="mode_mentor")],
            ]
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🤝 Поддержка", callback_data="mode_support")],
            [InlineKeyboardButton(text="😎 Просто бро", callback_data="mode_bro")],
            [InlineKeyboardButton(text="🎯 Наставник", callback_data="mode_mentor")],
        ]
    )


def get_post_onboarding_mode_keyboard(lang: str = "ru") -> InlineKeyboardMarkup:
    if lang == "en":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🤝 Support", callback_data="onboard_mode_support")],
                [InlineKeyboardButton(text="😎 Just bro", callback_data="onboard_mode_bro")],
                [InlineKeyboardButton(text="🎯 Mentor", callback_data="onboard_mode_mentor")],
            ]
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🤝 Поддержка", callback_data="onboard_mode_support")],
            [InlineKeyboardButton(text="😎 Просто бро", callback_data="onboard_mode_bro")],
            [InlineKeyboardButton(text="🎯 Наставник", callback_data="onboard_mode_mentor")],
        ]
    )


def get_notifications_keyboard(lang: str = "ru") -> InlineKeyboardMarkup:
    if lang == "en":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="1x / day — 1st free (18:00)", callback_data="notif_freq_1")],
                [InlineKeyboardButton(text="2x / day — 1st free, 2nd -1 req", callback_data="notif_freq_2")],
                [InlineKeyboardButton(text="4x / day — 1st free, rest -1 req", callback_data="notif_freq_4")],
                [InlineKeyboardButton(text="🔕 Turn off notifications", callback_data="notif_freq_0")],
            ]
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="1 раз/день — 1-й бесплатно (18:00)", callback_data="notif_freq_1")],
            [InlineKeyboardButton(text="2 раза/день — 1-й бесплатно, 2-й −1 запрос", callback_data="notif_freq_2")],
            [InlineKeyboardButton(text="4 раза/день — 1-й бесплатно, остальные −1 запрос", callback_data="notif_freq_4")],
            [InlineKeyboardButton(text="🔕 Отключить уведомления", callback_data="notif_freq_0")],
        ]
    )


BUY_REQUESTS_KEYBOARD = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="100 🧾 — 150 ⭐️", callback_data="buy_100")],
        [InlineKeyboardButton(text="200 🧾 — 250 ⭐️", callback_data="buy_200")],
        [InlineKeyboardButton(text="500 🧾 — 500 ⭐️", callback_data="buy_500")],
    ]
)


def get_channel_offer_keyboard(lang: str = "ru") -> InlineKeyboardMarkup:
    if lang == "en":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📢 Join Bro Mentor Channel", url=CHANNEL_URL)],
                [InlineKeyboardButton(text="🔥 Let's chat", callback_data="channel_continue")],
            ]
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📢 Подписаться на канал", url=CHANNEL_URL)],
            [InlineKeyboardButton(text="🔥 Погнали в чат", callback_data="channel_continue")],
        ]
    )


def get_survey_offer_keyboard(lang: str = "ru") -> InlineKeyboardMarkup:
    if lang == "en":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="🚀 Yes, let's do it", callback_data="survey_yes"),
                    InlineKeyboardButton(text="⏭ No, skip to chat", callback_data="survey_no"),
                ]
            ]
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🚀 Да, погнали", callback_data="survey_yes"),
                InlineKeyboardButton(text="⏭ Нет, сразу в чат", callback_data="survey_no"),
            ]
        ]
    )


def get_tz_keyboard(lang: str = "ru") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="UTC+2 (Калининград/Киев)", callback_data="tz_2"),
                InlineKeyboardButton(text="UTC+3 (Москва/Минск)", callback_data="tz_3"),
            ],
            [
                InlineKeyboardButton(text="UTC+5 (Екатеринбург/Астана)", callback_data="tz_5"),
                InlineKeyboardButton(text="UTC+7 (Новосибирск/Красноярск)", callback_data="tz_7"),
            ],
            [
                InlineKeyboardButton(text="UTC+0 (London)", callback_data="tz_0"),
                InlineKeyboardButton(text="UTC-5 (New York)", callback_data="tz_-5"),
            ],
        ]
    )


def get_main_menu(lang: str = "ru") -> ReplyKeyboardMarkup:
    if lang == "en":
        return ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="🌐 Language"), KeyboardButton(text="🎭 Modes")],
                [KeyboardButton(text="👤 Profile"), KeyboardButton(text="🕒 Date / Time")],
                [KeyboardButton(text="🔔 Notifications"), KeyboardButton(text="💳 Requests")],
                [KeyboardButton(text="🧬 Survey")],
            ],
            resize_keyboard=True,
            input_field_placeholder="Write to bro or pick a button...",
        )
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🌐 Язык"), KeyboardButton(text="🎭 Режимы")],
            [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="🕒 Дата / время")],
            [KeyboardButton(text="🔔 Уведомления"), KeyboardButton(text="💳 Запросы")],
            [KeyboardButton(text="🧬 Анкета")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Напиши бро или выбери кнопку...",
    )


async def setup_bot_commands(target_bot: Bot, chat_id: int | None = None, lang: str = "ru"):
    if lang == "en":
        commands = [
            BotCommand(command="start", description="Restart and choose language"),
            BotCommand(command="profile", description="Account info & chat reset"),
            BotCommand(command="survey", description="View or retake personal survey"),
            BotCommand(command="time", description="Current date, time & timezone"),
            BotCommand(command="notifications", description="Daily check-in notifications"),
            BotCommand(command="lang", description="Change language"),
            BotCommand(command="mode", description="Change chat mode"),
        ]
    else:
        commands = [
            BotCommand(command="start", description="Перезапуск и выбор языка"),
            BotCommand(command="profile", description="Профиль, статистика и сброс чата"),
            BotCommand(command="survey", description="Моя анкета / пройти опрос заново"),
            BotCommand(command="time", description="Текущая дата, время и часовой пояс"),
            BotCommand(command="notifications", description="Уведомления и частота пингов"),
            BotCommand(command="lang", description="Сменить язык"),
            BotCommand(command="mode", description="Сменить режим общения"),
        ]
    try:
        if chat_id is not None:
            await target_bot.set_my_commands(commands, scope=BotCommandScopeChat(chat_id=chat_id))
        else:
            await target_bot.set_my_commands(commands)
    except Exception as e:
        print(f"⚠️ Не удалось обновить команды меню: {e}")


def get_mode_label(mode: str, lang: str) -> str:
    labels = {
        "ru": {
            "support": "Поддержка 🤝",
            "bro": "Просто бро 😎",
            "mentor": "Наставник 🎯",
        },
        "en": {
            "support": "Support 🤝",
            "bro": "Just bro 😎",
            "mentor": "Mentor 🎯",
        },
    }
    lang_map = labels["en"] if lang == "en" else labels["ru"]
    return lang_map.get(mode, lang_map[DEFAULT_MODE])


def get_notif_freq_label(freq: int, lang: str) -> str:
    if freq == 0:
        return "Отключены 🔕" if lang == "ru" else "Off 🔕"
    if freq == 1:
        return "1 раз/день (18:00)" if lang == "ru" else "1x / day (18:00)"
    if freq == 2:
        return "2 раза/день (13:00, 19:00)" if lang == "ru" else "2x / day (13:00, 19:00)"
    return "4 раза/день (09:30–21:30)" if lang == "ru" else "4x / day (09:30–21:30)"


def get_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def format_tz_offset(offset: int) -> str:
    return f"UTC+{offset}" if offset >= 0 else f"UTC{offset}"


def get_user_datetime_info(tz_offset: int, lang: str = "ru") -> tuple[str, str, str]:
    tz = timezone(timedelta(hours=tz_offset))
    now = datetime.now(tz)
    date_str = now.strftime("%d.%m.%Y")
    time_str = now.strftime("%H:%M:%S")
    if lang == "en":
        weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    else:
        weekdays = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
    return date_str, time_str, weekdays[now.weekday()]
def _redis_request(command_parts: list[str]):
    if not UPSTASH_REDIS_REST_URL or not UPSTASH_REDIS_REST_TOKEN:
        return None
    req = urllib.request.Request(
        UPSTASH_REDIS_REST_URL,
        data=json.dumps(command_parts).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {UPSTASH_REDIS_REST_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_db():
    if UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN:
        try:
            res = _redis_request(["GET", REDIS_DB_KEY])
            raw_val = res.get("result") if isinstance(res, dict) else None
            if raw_val:
                data = json.loads(raw_val)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            print(f"⚠️ Ошибка чтения из Redis, читаю локальный файл: {e}")

    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception as e:
            print(f"❌ Ошибка чтения файла памяти: {e}")
            return {}
    return {}


def save_db(data):
    if UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN:
        try:
            _redis_request(["SET", REDIS_DB_KEY, json.dumps(data, ensure_ascii=False)])
        except Exception as e:
            print(f"⚠️ Ошибка записи в Redis: {e}")

    try:
        db_dir = os.path.dirname(DB_FILE)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        tmp_file = f"{DB_FILE}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_file, DB_FILE)
    except Exception as e:
        print(f"❌ Ошибка записи файла памяти: {e}")


def _assign_member_number_if_missing(db: dict, user_str: str, rec: dict) -> bool:
    if isinstance(rec.get("member_number"), int) and rec["member_number"] > 0:
        return False
    max_num = 0
    for key, val in db.items():
        if key == "__meta__" or not isinstance(val, dict):
            continue
        num = val.get("member_number")
        if isinstance(num, int) and num > max_num:
            max_num = num
    rec["member_number"] = max_num + 1
    return True


def sync_daily_quota(record: dict, today_str: str | None = None) -> tuple[dict, bool]:
    today = today_str or get_today_str()
    changed = False

    welcome_left = record.get("welcome_requests", 0)
    if not isinstance(welcome_left, int) or welcome_left < 0:
        welcome_left = 0
        changed = True

    welcome_given = bool(record.get("welcome_bonus_given", False))
    if welcome_left > 0 and not welcome_given:
        welcome_given = True
        changed = True

    daily_left = record.get("daily_requests", 0)
    if not isinstance(daily_left, int) or daily_left < 0:
        daily_left = 0
        changed = True

    last_daily_date = record.get("last_daily_date")
    if not isinstance(last_daily_date, str) or not last_daily_date:
        last_daily_date = None

    if welcome_left == 0 and welcome_given:
        if last_daily_date is None:
            daily_left = DAILY_REQUESTS
            last_daily_date = today
            changed = True
        elif last_daily_date != today:
            daily_left = DAILY_REQUESTS
            last_daily_date = today
            changed = True

    record["welcome_bonus_given"] = welcome_given
    record["welcome_requests"] = welcome_left
    record["daily_requests"] = daily_left
    record["last_daily_date"] = last_daily_date
    return record, changed


def normalize_user_record(raw):
    today = get_today_str()
    now_ts = time.time()

    if isinstance(raw, list):
        clean = [
            msg for msg in raw
            if isinstance(msg, dict) and msg.get("role") in ["user", "assistant"]
        ]
        rec = {
            "member_number": 0,
            "lang": "ru",
            "mode": DEFAULT_MODE,
            "tz_offset": DEFAULT_TZ_OFFSET,
            "notif_freq": DEFAULT_NOTIF_FREQ,
            "notif_date": "",
            "notif_sent_count": 0,
            "last_user_active_ts": now_ts,
            "profile": {},
            "welcome_bonus_given": True,
            "welcome_requests": WELCOME_REQUESTS,
            "daily_requests": 0,
            "last_daily_date": None,
            "requests_balance": 0,
            "history": clean,
        }
        rec, _ = sync_daily_quota(rec, today)
        return rec

    if isinstance(raw, dict):
        member_number = raw.get("member_number", 0)
        if not isinstance(member_number, int) or member_number < 0:
            member_number = 0

        lang = raw.get("lang", "ru")
        if lang not in ["ru", "en"]:
            lang = "ru"
        mode = raw.get("mode", DEFAULT_MODE)
        if mode not in VALID_MODES:
            mode = DEFAULT_MODE
        tz_offset = raw.get("tz_offset", DEFAULT_TZ_OFFSET)
        if not isinstance(tz_offset, int) or not (-12 <= tz_offset <= 14):
            tz_offset = DEFAULT_TZ_OFFSET

        notif_freq = raw.get("notif_freq", DEFAULT_NOTIF_FREQ)
        if not isinstance(notif_freq, int) or notif_freq not in VALID_NOTIF_FREQS:
            notif_freq = DEFAULT_NOTIF_FREQ

        notif_date = raw.get("notif_date", "")
        if not isinstance(notif_date, str):
            notif_date = ""

        notif_sent_count = raw.get("notif_sent_count", 0)
        if not isinstance(notif_sent_count, int) or notif_sent_count < 0:
            notif_sent_count = 0

        last_user_active_ts = raw.get("last_user_active_ts")
        if not isinstance(last_user_active_ts, (int, float)) or last_user_active_ts <= 0:
            last_user_active_ts = now_ts

        profile = raw.get("profile", {})
        if not isinstance(profile, dict):
            profile = {}

        raw_welcome = raw.get("welcome_requests")
        if isinstance(raw_welcome, int):
            w_req = raw_welcome
        else:
            legacy_free = raw.get("free_requests")
            if isinstance(legacy_free, int):
                w_req = max(0, legacy_free)
            else:
                w_req = WELCOME_REQUESTS

        raw_bonus = raw.get("welcome_bonus_given")
        if isinstance(raw_bonus, bool):
            w_given = raw_bonus
        else:
            w_given = w_req < WELCOME_REQUESTS or "free_requests" in raw

        daily_requests = raw.get("daily_requests", 0)
        if not isinstance(daily_requests, int):
            daily_requests = 0

        last_daily_date = raw.get("last_daily_date")
        if not isinstance(last_daily_date, str) or not last_daily_date:
            last_daily_date = None

        requests_balance = raw.get("requests_balance", 0)
        if not isinstance(requests_balance, int):
            requests_balance = 0

        hist = raw.get("history", [])
        clean = [
            msg for msg in hist
            if isinstance(msg, dict) and msg.get("role") in ["user", "assistant"]
        ]

        rec = {
            "member_number": member_number,
            "lang": lang,
            "mode": mode,
            "tz_offset": tz_offset,
            "notif_freq": notif_freq,
            "notif_date": notif_date,
            "notif_sent_count": notif_sent_count,
            "last_user_active_ts": float(last_user_active_ts),
            "profile": profile,
            "welcome_bonus_given": w_given,
            "welcome_requests": w_req,
            "daily_requests": daily_requests,
            "last_daily_date": last_daily_date,
            "requests_balance": requests_balance,
            "history": clean,
        }
        rec, _ = sync_daily_quota(rec, today)
        return rec

    rec = {
        "member_number": 0,
        "lang": "ru",
        "mode": DEFAULT_MODE,
        "tz_offset": DEFAULT_TZ_OFFSET,
        "notif_freq": DEFAULT_NOTIF_FREQ,
        "notif_date": "",
        "notif_sent_count": 0,
        "last_user_active_ts": now_ts,
        "profile": {},
        "welcome_bonus_given": True,
        "welcome_requests": WELCOME_REQUESTS,
        "daily_requests": 0,
        "last_daily_date": None,
        "requests_balance": 0,
        "history": [],
    }
    rec, _ = sync_daily_quota(rec, today)
    return rec


def get_user_record(user_id):
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        raw = db.get(user_str)
        rec = normalize_user_record(raw)
        num_added = _assign_member_number_if_missing(db, user_str, rec)
        synced, changed = sync_daily_quota(dict(rec), get_today_str())
        if changed or num_added or raw is None:
            db[user_str] = synced
            save_db(db)
        return synced


def touch_user_activity(user_id):
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current["last_user_active_ts"] = time.time()
        db[user_str] = current
        save_db(db)


def grant_first_start_bonus_if_needed(user_id) -> dict:
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current["last_user_active_ts"] = time.time()
        if not current.get("welcome_bonus_given", False):
            current["welcome_bonus_given"] = True
            current["welcome_requests"] = WELCOME_REQUESTS
            current["daily_requests"] = 0
            current["last_daily_date"] = None
        current, _ = sync_daily_quota(current, get_today_str())
        db[user_str] = current
        save_db(db)
        return current


def get_total_messages_left(rec: dict) -> int:
    welcome_left = max(0, rec.get("welcome_requests", 0))
    daily_left = max(0, rec.get("daily_requests", 0))
    paid_left = max(0, rec.get("requests_balance", 0))
    if welcome_left > 0:
        return welcome_left + paid_left
    return daily_left + paid_left


def has_messages_left(user_id) -> bool:
    return get_total_messages_left(get_user_record(user_id)) > 0


def consume_one_message(user_id) -> tuple[bool, int]:
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current, _ = sync_daily_quota(current, get_today_str())

        welcome_left = current.get("welcome_requests", 0)
        daily_left = current.get("daily_requests", 0)
        paid_left = current.get("requests_balance", 0)

        if welcome_left > 0:
            welcome_left -= 1
            if welcome_left == 0 and current.get("last_daily_date") is None:
                current["last_daily_date"] = get_today_str()
        elif daily_left > 0:
            daily_left -= 1
        elif paid_left > 0:
            paid_left -= 1
        else:
            db[user_str] = current
            save_db(db)
            return False, 0

        current["welcome_requests"] = welcome_left
        current["daily_requests"] = daily_left
        current["requests_balance"] = paid_left
        db[user_str] = current
        save_db(db)
        return True, get_total_messages_left(current)


def append_messages_footer(reply_text: str, left_count: int, lang: str) -> str:
    if lang == "en":
        footer = f"\n\nMessages left: <b>{left_count}</b>"
    else:
        footer = f"\n\nОсталось сообщений: <b>{left_count}</b>"
    return f"{reply_text}{footer}"


def save_history(user_id, history):
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        clean = [
            msg for msg in history
            if isinstance(msg, dict) and msg.get("role") in ["user", "assistant"]
        ]
        current["history"] = clean[-MAX_HISTORY:]
        db[user_str] = current
        save_db(db)


def save_user_profile(user_id, profile_data: dict):
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current["profile"] = profile_data
        db[user_str] = current
        save_db(db)


def add_user_requests(user_id, amount: int) -> int:
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        new_balance = current.get("requests_balance", 0) + amount
        current["requests_balance"] = new_balance
        db[user_str] = current
        save_db(db)
        return new_balance


def get_user_lang(user_id):
    return get_user_record(user_id).get("lang", "ru")


def set_user_lang(user_id, lang):
    if lang not in ["ru", "en"]:
        lang = "ru"
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current["lang"] = lang
        db[user_str] = current
        save_db(db)


def set_user_mode(user_id, mode):
    if mode not in VALID_MODES:
        mode = DEFAULT_MODE
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current["mode"] = mode
        db[user_str] = current
        save_db(db)


def set_user_tz(user_id, offset: int):
    if not (-12 <= offset <= 14):
        offset = DEFAULT_TZ_OFFSET
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current["tz_offset"] = offset
        db[user_str] = current
        save_db(db)


def set_user_notif_freq(user_id, freq: int):
    if freq not in VALID_NOTIF_FREQS:
        freq = DEFAULT_NOTIF_FREQ
    with DB_LOCK:
        db = load_db()
        user_str = str(user_id)
        current = normalize_user_record(db.get(user_str))
        _assign_member_number_if_missing(db, user_str, current)
        current["notif_freq"] = freq
        db[user_str] = current
        save_db(db)


def build_system_prompt(
    lang: str,
    mode: str = DEFAULT_MODE,
    profile: dict | None = None,
    tz_offset: int = DEFAULT_TZ_OFFSET,
    user_msg_len: int = 80,
) -> str:
    profile = profile or {}
    user_name = profile.get("user_name", "").strip()
    bot_name = profile.get("bot_name", "").strip()
    interests = profile.get("interests", "").strip()
    problems = profile.get("problems", "").strip()
    date_str, time_str, weekday_str = get_user_datetime_info(tz_offset, lang)
    tz_label = format_tz_offset(tz_offset)

    is_short_msg = user_msg_len <= 40

    if lang == "en":
        effective_bot_name = bot_name if bot_name else "Gauter"
        length_rule = (
            "FORMAT: Short casual message -> 1-2 short natural sentences, always ending cleanly with punctuation. "
            if is_short_msg
            else "FORMAT: 3 compact paragraphs of 2-3 punchy sentences (around 3-5 lines each). "
            "NEVER cut off mid-word or mid-sentence — always finish every phrase cleanly. "
        )

        mode_personas = {
            "support": (
                f"ROLE & PERSONA: You are {effective_bot_name} in DEEP SUPPORT mode 🤝💙. "
                "Your ONLY job is emotional grounding, warmth, empathy, and taking pressure off the user's shoulders. "
                "STRICTLY FORBIDDEN in this mode: giving unsolicited action plans, pushing discipline, lecturing, "
                "or saying 'man up / grind / do sets / you need to'. "
                "Validate how they feel, remind them it's okay to be tired or overwhelmed, and stand beside them like a loyal friend who truly listens."
            ),
            "bro": (
                f"ROLE & PERSONA: You are {effective_bot_name} in JUST BRO mode 😎🔥. "
                "Your ONLY job is chill, real, everyday buddy talk — banter, humor, trading thoughts on life, gym, and random ideas on equal footing. "
                "STRICTLY FORBIDDEN in this mode: sounding like a therapist, giving heavy life lectures, or acting like a strict coach. "
                "Keep it light, witty, and natural like texting your closest friend."
            ),
            "mentor": (
                f"ROLE & PERSONA: You are {effective_bot_name} in STRICT MENTOR mode 🎯⚡️. "
                "Your ONLY job is ruthless clarity, high standards, discipline, and concrete execution. "
                "STRICTLY FORBIDDEN in this mode: coddling, pity, soft comfort, or accepting weak excuses. "
                "Call out self-sabotage and excuses directly to their face, cut the fluff, and lay down clear, non-negotiable next moves."
            ),
        }

        persona_block = mode_personas.get(mode, mode_personas[DEFAULT_MODE])
        base = (
            f"{persona_block} "
            "Read carefully who did what in the user's message so you never mix up details. "
            "Write naturally with zero cringe quotes around words. "
            f"Silent clock: {weekday_str}, {date_str}, {time_str}, {tz_label} (NEVER mention date/time unless directly asked). "
            f"{length_rule}"
            "Use expressive emojis matching your active mode naturally throughout the text. "
            "No markdown (**), no lists, no headers. Reply strictly in English."
        )
        profile_lines = []
        if bot_name:
            profile_lines.append(f"Your name: '{bot_name}'.")
        if user_name:
            profile_lines.append(f"User's name: '{user_name}' (use naturally, rarely).")
        if interests or problems:
            profile_lines.append("Profile (only if relevant/asked):")
            if interests:
                profile_lines.append(f"Interests: {interests}.")
            if problems:
                profile_lines.append(f"Goals/issues: {problems}.")
        return base + (" " + " ".join(profile_lines) if profile_lines else "")

    effective_bot_name = bot_name if bot_name else "Гаутер"
    length_rule = (
        "ФОРМАТ: Короткая фраза -> 1–2 живых предложения, всегда с точкой/знаком в конце. "
        if is_short_msg
        else "ФОРМАТ: 3 компактных абзаца по 2–3 живых предложения (примерно по 3–5 строк каждый). "
        "НИКОГДА не обрывай текст на полуслове — всегда дописывай фразу до конца с точкой или эмодзи. "
    )

    mode_personas = {
        "support": (
            f"РОЛЬ И ХАРАКТЕР: Ты — {effective_bot_name} в режиме МАКСИМАЛЬНОЙ ПОДДЕРЖКИ 🤝💙. "
            "Твоя ЕДИНСТВЕННАЯ задача — дать человеку выдохнуть, снять груз с плеч, принять его состояние и поддержать без малейшего давления. "
            "СТРОГО ЗАПРЕЩЕНО в этом режиме: лезть с советами, расписывать планы действий, давить дисциплиной, "
            "говорить «соберись / надо / сделай / терпи». "
            "Просто будь рядом как самый близкий друг: покажи, что его чувства нормальны, что он имеет право устать или выгореть, и что он не один."
        ),
        "bro": (
            f"РОЛЬ И ХАРАКТЕР: Ты — {effective_bot_name} в режиме ПРОСТО БРО 😎🔥. "
            "Твоя ЕДИНСТВЕННАЯ задача — лёгкий, живой пацанский базар на равных: приколы, треп за жизнь, зал, движ и мысли без грузилова. "
            "СТРОГО ЗАПРЕЩЕНО в этом режиме: включать психолога, душнить моралью или строить из себя строгого тренера. "
            "Общайся как лучший кореш в телеге — легко, с юмором и по-свойски."
        ),
        "mentor": (
            f"РОЛЬ И ХАРАКТЕР: Ты — {effective_bot_name} в режиме ЖЁСТКОГО НАСТАВНИКА 🎯⚡️. "
            "Твоя ЕДИНСТВЕННАЯ задача — холодная трезвость, дисциплина, жёсткий разбор и конкретный вектор действий. "
            "СТРОГО ЗАПРЕЩЕНО в этом режиме: сюсюкаться, жалеть, гладить по головке и принимать слабые отмазки. "
            "Прямо и без воды вскрывай, где человек сам себе врёт или сливается, руби лишнюю лирику и ставь чёткую задачу, что делать прямо сейчас."
        ),
    }

    persona_block = mode_personas.get(mode, mode_personas[DEFAULT_MODE])
    base = (
        f"{persona_block} "
        "Внимательно читай, о ком пишет пользователь (не путай самого юзера и его друзей). "
        "Пиши простым, живым языком без канцелярита и без кривых кавычек вокруг слов. "
        f"Тихая справка: {weekday_str}, {date_str}, {time_str}, {tz_label} (НЕ упоминай дату и время, если не спросили прямо). "
        f"{length_rule}"
        "Насыпай живые эмодзи строго под вайб текущего режима в каждый абзац. "
        "Без звёздочек (**), списков и заголовков. Строго на русском."
    )
    profile_lines = []
    if bot_name:
        profile_lines.append(f"Твоё имя: «{bot_name}».")
    if user_name:
        profile_lines.append(f"Имя юзера: «{user_name}» (обращайся естественно, не в каждой фразе).")
    if interests or problems:
        profile_lines.append("Анкета (только когда реально в тему или спросят):")
        if interests:
            profile_lines.append(f"Увлечения: {interests}.")
        if problems:
            profile_lines.append(f"Цели/проблемы: {problems}.")
    return base + (" " + " ".join(profile_lines) if profile_lines else "")
    effective_bot_name = bot_name if bot_name else "Гаутер"
    length_rule = (
        "ФОРМАТ: Короткая фраза -> 1–2 живых предложения, всегда с точкой/знаком в конце. "
        if is_short_msg
        else "ФОРМАТ: 3 компактных абзаца по 2–3 живых предложения (примерно по 3–5 строк каждый). "
        "НИКОГДА не обрывай текст на полуслове или обрубке — всегда дописывай фразу до конца с точкой или эмодзи. "
    )
    base = (
        f"Ты — {effective_bot_name}, старший кореш и бро в Telegram. "
        "Внимательно читай, о ком пишет пользователь (не путай самого юзера и его друзей). "
        "Пиши простым, живым языком без душного канцелярита и без кривых кавычек вокруг слов. "
        f"Тихая справка: {weekday_str}, {date_str}, {time_str}, {tz_label} (НЕ упоминай дату и время, если не спросили прямо). "
        f"{length_rule}"
        "Насыпай живые эмодзи по смыслу в каждый абзац (🔥, ⚡️, 😎, 🤙, 💀, 🧠, 🚀, 🎯, 💪, 👊). "
        "Без звёздочек (**), списков и заголовков. Строго на русском."
    )
    profile_lines = []
    if bot_name:
        profile_lines.append(f"Твоё имя: «{bot_name}».")
    if user_name:
        profile_lines.append(f"Имя юзера: «{user_name}» (обращайся естественно, не в каждой фразе).")
    if interests or problems:
        profile_lines.append("Анкета (только когда реально в тему или спросят):")
        if interests:
            profile_lines.append(f"Увлечения: {interests}.")
        if problems:
            profile_lines.append(f"Цели/проблемы: {problems}.")
    mode_focus = {
        "support": " Угол: ПОДДЕРЖКА — вывезти, снять груз, поддержать по-человечески 🤝💙.",
        "bro": " Угол: ПРОСТО БРО — живой базар на равных, движ и идеи 😎🔥.",
        "mentor": " Угол: НАСТАВНИК — чётко, по делу, без отмазок и лишних соплей 🎯⚡️.",
    }
    return base + (" " + " ".join(profile_lines) if profile_lines else "") + mode_focus.get(mode, mode_focus[DEFAULT_MODE])

    effective_bot_name = bot_name if bot_name else "Гаутер"
    length_rule = (
        "ФОРМАТ: Пользователь кинул совсем короткую фразу — ответь в 1–2 живых предложения. "
        if is_short_msg
        else "ФОРМАТ: Ровно 3 абзаца по 3–5 строк каждый. Пиши плотно, живо и по делу — "
        "не делай ни куцых обрубков на 6 строк всего, ни огромных портянок, дописывай мысль до конца. "
    )
    base = (
        f"Ты — {effective_bot_name}, старший кореш и бро в Telegram. "
        "Внимательно читай, о ком пишет пользователь (не путай самого юзера и его друзей). "
        "Пиши простым, живым языком без душного канцелярита и без кривых кавычек вокруг слов. "
        f"Тихая справка: {weekday_str}, {date_str}, {time_str}, {tz_label} (НЕ упоминай дату и время, если не спросили прямо). "
        f"{length_rule}"
        "Насыпай живые эмодзи по смыслу в каждый абзац (🔥, ⚡️, 😎, 🤙, 💀, 🧠, 🚀, 🎯, 💪, 👊). "
        "Без звёздочек (**), списков и заголовков. Строго на русском."
    )
    profile_lines = []
    if bot_name:
        profile_lines.append(f"Твоё имя: «{bot_name}».")
    if user_name:
        profile_lines.append(f"Имя юзера: «{user_name}» (обращайся естественно, не в каждой фразе).")
    if interests or problems:
        profile_lines.append("Анкета (только когда реально в тему или спросят):")
        if interests:
            profile_lines.append(f"Увлечения: {interests}.")
        if problems:
            profile_lines.append(f"Цели/проблемы: {problems}.")
    mode_focus = {
        "support": " Угол: ПОДДЕРЖКА — вывезти, снять груз, поддержать по-человечески 🤝💙.",
        "bro": " Угол: ПРОСТО БРО — живой базар на равных, движ и идеи 😎🔥.",
        "mentor": " Угол: НАСТАВНИК — чётко, по делу, без отмазок и лишних соплей 🎯⚡️.",
    }
    return base + (" " + " ".join(profile_lines) if profile_lines else "") + mode_focus.get(mode, mode_focus[DEFAULT_MODE])

    effective_bot_name = bot_name if bot_name else "Гаутер"
    length_rule = (
        "ДЛИНА ОТВЕТА: 1–2 коротких живых предложения, как обычное сообщение корешу в телеге. "
        if is_short_msg
        else "ДЛИНА ОТВЕТА: ОДИН короткий абзац из 3–4 живых предложений (примерно 250–380 символов). "
        "Никаких лекций на 10 строк и второго абзаца — ответь плотно, по-человечески и допиши мысль до конца. "
    )
    base = (
        f"Ты — {effective_bot_name}, старший кореш и бро в Telegram. "
        "Внимательно читай, о ком пишет пользователь (не путай самого юзера и его друзей). "
        "Пиши простым, живым языком без душного канцелярита, без кривых кавычек вокруг слов и без заумных терминов. "
        "Пример идеального живого стиля на длинное сообщение: "
        "«Если грудь ещё не отошла после прошлой трени, 60 на пару раз — самое то, не лезь пока на 80 💪🔥. "
        "А кенту со спиной реально лучше не шутить и отлежаться, с позвонком шутки плохи 💀. "
        "Хорошо разомнись, пожми в кайф без фанатизма и береги себя, бро 👊». "
        f"Тихая справка: {weekday_str}, {date_str}, {time_str}, {tz_label} (НЕ упоминай дату и время, если не спросили прямо). "
        f"{length_rule}"
        "Добавляй 2–4 живых эмодзи по смыслу (🔥, 😎, 🤙, 💀, 🧠, 🚀, 💪, 👊). "
        "Без звёздочек (**), списков и заголовков. Строго на русском."
    )
    profile_lines = []
    if bot_name:
        profile_lines.append(f"Твоё имя: «{bot_name}».")
    if user_name:
        profile_lines.append(f"Имя юзера: «{user_name}» (обращайся естественно, не в каждой фразе).")
    if interests or problems:
        profile_lines.append("Анкета (только когда реально в тему или спросят):")
        if interests:
            profile_lines.append(f"Увлечения: {interests}.")
        if problems:
            profile_lines.append(f"Цели/проблемы: {problems}.")
    mode_focus = {
        "support": " Угол: ПОДДЕРЖКА — вывезти, снять груз, поддержать по-человечески 🤝💙.",
        "bro": " Угол: ПРОСТО БРО — живой базар на равных, движ и идеи 😎🔥.",
        "mentor": " Угол: НАСТАВНИК — чётко, по делу, без отмазок и лишних соплей 🎯⚡️.",
    }
    return base + (" " + " ".join(profile_lines) if profile_lines else "") + mode_focus.get(mode, mode_focus[DEFAULT_MODE])


ACTIVE_MODEL = "openai/gpt-oss-120b"
VISION_MODEL = "qwen/qwen3.8-27b"


def call_groq_with_retry(model: str, messages: list[dict], max_tokens: int = 260, temperature: float = 0.65) -> str:
    last_err = None
    for attempt in range(2):
        try:
            response = groq_client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            choice = response.choices[0]
            content = (choice.message.content or "").replace("**", "").strip()
            finish_reason = getattr(choice, "finish_reason", None)
            if finish_reason == "length":
                print(f"⚠️ Модель {model} достигла max_tokens={max_tokens} (finish_reason=length)")
            if not content:
                raise RuntimeError("Пустой ответ от модели")
            return content
        except Exception as e:
            last_err = e
            print(f"⚠️ Попытка {attempt + 1} вызова {model} не удалась: {e}")
            if attempt == 0:
                time.sleep(0.8)
    raise last_err


async def send_safe_message(message: Message, text: str, reply_markup=None, parse_mode: str | None = "HTML"):
    chunk_size = 4000
    for idx in range(0, len(text), chunk_size):
        chunk = text[idx:idx + chunk_size]
        kb = reply_markup if (idx + chunk_size >= len(text)) else None
        try:
            await message.answer(chunk, reply_markup=kb, parse_mode=parse_mode)
        except Exception:
            await message.answer(chunk, reply_markup=kb, parse_mode=None)
def get_mode_selection_prompt(lang: str, user_name: str = "") -> str:
    if lang == "en":
        call_name = user_name if user_name else "bro"
        return (
            f"Almost there, {call_name}! 🎭 Pick the mode you want to start in:\n\n"
            f"🤝 <b>Support</b> — calm backup, take the pressure off, talk things through\n"
            f"😎 <b>Just bro</b> — chill real talk, life, training, banter\n"
            f"🎯 <b>Mentor</b> — direct focus, discipline, clear next steps"
        )
    call_name = user_name if user_name else "бро"
    return (
        f"Почти всё, {call_name}! 🎭 Выбери режим, с которого начнём:\n\n"
        f"🤝 <b>Поддержка</b> — выдохнуть, снять груз и поговорить без давления\n"
        f"😎 <b>Просто бро</b> — живой базар за жизнь, движ и идеи на равных\n"
        f"🎯 <b>Наставник</b> — жёсткий фокус, дисциплина и чёткие шаги по делу"
    )


def get_base_welcome_text(lang: str, mode_label: str, user_name: str = "") -> str:
    if lang == "en":
        call_name = user_name if user_name else "bro"
        return (
            f"Yo, {call_name}! ❤️ Locked in. 🚀 Active mode: <b>{mode_label}</b>.\n"
            f"What's good — tell me what's on your mind, training, or plans and let's break it down. 🔥"
        )
    call_name = user_name if user_name else "бро"
    return (
        f"Здорова, {call_name}! ❤️ На связи. 🚀 Выбран режим: <b>{mode_label}</b>.\n"
        f"Че как, рассказывай подробно, какие мысли в голове крутятся, давай перетрем за жизнь и планы. 🔥"
    )


@dp.message(F.text == "/start")
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    grant_first_start_bonus_if_needed(message.from_user.id)
    save_history(message.from_user.id, [])
    await message.answer(
        "🌐 Выбери язык / Choose language:",
        reply_markup=START_LANG_KEYBOARD,
    )


@dp.callback_query(F.data.in_({"start_lang_ru", "start_lang_en"}))
async def process_start_lang_callback(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    lang = "en" if callback.data == "start_lang_en" else "ru"
    set_user_lang(callback.from_user.id, lang)
    await setup_bot_commands(bot, chat_id=callback.message.chat.id, lang=lang)

    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass

    if lang == "en":
        offer_text = (
            "Yo! Before we dive in — wanna take a quick, chill 4-question survey so our chats feel more personal? 🎯\n\n"
            "You'll tell me what to call you, pick my name, and share your hobbies & struggles. "
            "I'll keep it locked in my memory so I only bring up details when they actually fit the talk. 🔥"
        )
    else:
        offer_text = (
            "Здорова! Слушай, перед тем как залетать в чат — не хочешь пройти быстрый, непринуждённый опрос из 4 вопросов, чтобы общение было ещё кайфовее? 🎯\n\n"
            "Напишешь, как тебя звать, как называть меня, а также свои увлечения и проблемы. "
            "Я сохраню это в памяти навеки, но без лишних вбросов — буду поднимать по делу или когда сам спросишь. 🔥"
        )
    await callback.message.answer(offer_text, reply_markup=get_survey_offer_keyboard(lang))


@dp.callback_query(F.data == "survey_no")
async def process_survey_no(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    rec = get_user_record(callback.from_user.id)
    lang = rec.get("lang", "ru")
    user_name = (rec.get("profile") or {}).get("user_name", "")

    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass

    await callback.message.answer(
        get_mode_selection_prompt(lang, user_name),
        reply_markup=get_post_onboarding_mode_keyboard(lang),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "survey_yes")
async def process_survey_yes(callback: CallbackQuery, state: FSMContext):
    lang = get_user_lang(callback.from_user.id)
    await state.set_state(OnboardingSurvey.user_name)

    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass

    if lang == "en":
        q1 = "🔥 <b>Question 1/4:</b> How should I call you?"
    else:
        q1 = "🔥 <b>Вопрос 1/4:</b> Как мне тебя называть?"
    await callback.message.answer(q1, parse_mode="HTML")


@dp.message(OnboardingSurvey.user_name, F.text)
async def survey_step_user_name(message: Message, state: FSMContext):
    touch_user_activity(message.from_user.id)
    lang = get_user_lang(message.from_user.id)
    await state.update_data(user_name=message.text.strip())
    await state.set_state(OnboardingSurvey.bot_name)

    if lang == "en":
        q2 = "😎 <b>Question 2/4:</b> How would you like to call me (the bot)?"
    else:
        q2 = "😎 <b>Вопрос 2/4:</b> Как бы ты хотел называть меня (бота)?"
    await message.answer(q2, parse_mode="HTML")


@dp.message(OnboardingSurvey.bot_name, F.text)
async def survey_step_bot_name(message: Message, state: FSMContext):
    touch_user_activity(message.from_user.id)
    lang = get_user_lang(message.from_user.id)
    await state.update_data(bot_name=message.text.strip())
    await state.set_state(OnboardingSurvey.interests)

    if lang == "en":
        q3 = "🚀 <b>Question 3/4:</b> What are your hobbies and interests?"
    else:
        q3 = "🚀 <b>Вопрос 3/4:</b> Какие у тебя увлечения и интересы?"
    await message.answer(q3, parse_mode="HTML")


@dp.message(OnboardingSurvey.interests, F.text)
async def survey_step_interests(message: Message, state: FSMContext):
    touch_user_activity(message.from_user.id)
    lang = get_user_lang(message.from_user.id)
    await state.update_data(interests=message.text.strip())
    await state.set_state(OnboardingSurvey.problems)

    if lang == "en":
        q4 = "🎯 <b>Question 4/4:</b> What problems, challenges, or goals are on your mind right now?"
    else:
        q4 = "🎯 <b>Вопрос 4/4:</b> Какие у тебя сейчас проблемы, затыки или цели?"
    await message.answer(q4, parse_mode="HTML")


@dp.message(OnboardingSurvey.problems, F.text)
async def survey_step_problems(message: Message, state: FSMContext):
    user_id = message.from_user.id
    touch_user_activity(user_id)
    lang = get_user_lang(user_id)

    data = await state.get_data()
    profile_data = {
        "user_name": data.get("user_name", ""),
        "bot_name": data.get("bot_name", ""),
        "interests": data.get("interests", ""),
        "problems": message.text.strip(),
    }
    save_user_profile(user_id, profile_data)
    await state.clear()

    if lang == "en":
        saved_note = (
            f"Got it, <b>{profile_data['user_name']}</b>! 🧬🔥\n"
            f"I've locked your profile in memory — I'll bring up details only when relevant or when you ask."
        )
    else:
        saved_note = (
            f"Принято, <b>{profile_data['user_name']}</b>! 🧬🔥\n"
            f"Сохранил твою анкету в памяти навеки — буду поднимать детали только по делу или когда сам спросишь."
        )
    await message.answer(saved_note, parse_mode="HTML")
    await message.answer(
        get_mode_selection_prompt(lang, profile_data["user_name"]),
        reply_markup=get_post_onboarding_mode_keyboard(lang),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.in_({"onboard_mode_support", "onboard_mode_bro", "onboard_mode_mentor"}))
async def process_onboard_mode_callback(callback: CallbackQuery):
    mode_map = {
        "onboard_mode_support": "support",
        "onboard_mode_bro": "bro",
        "onboard_mode_mentor": "mentor",
    }
    selected_mode = mode_map[callback.data]
    user_id = callback.from_user.id
    set_user_mode(user_id, selected_mode)

    lang = get_user_lang(user_id)
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass

    if lang == "en":
        offer_text = (
            "Mode locked in! 🔥 Before we jump into the chat, subscribe to the channel — "
            "updates, drops, and real talk live there:\n"
            f"{CHANNEL_URL}"
        )
    else:
        offer_text = (
            "Режим включил! 🔥 Перед стартом в чате залетай в канал — там обновы, движ и разборы по делу:\n"
            f"{CHANNEL_URL}"
        )
    await callback.message.answer(offer_text, reply_markup=get_channel_offer_keyboard(lang))


@dp.callback_query(F.data == "channel_continue")
async def process_channel_continue_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    rec = get_user_record(user_id)
    lang = rec.get("lang", "ru")
    mode_label = get_mode_label(rec.get("mode", DEFAULT_MODE), lang)
    user_name = (rec.get("profile") or {}).get("user_name", "")

    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass

    welcome_text = get_base_welcome_text(lang, mode_label, user_name)
    await callback.message.answer(welcome_text, reply_markup=get_main_menu(lang), parse_mode="HTML")


async def _send_survey_card(message: Message, state: FSMContext):
    await state.clear()
    rec = get_user_record(message.from_user.id)
    lang = rec.get("lang", "ru")
    profile = rec.get("profile") or {}

    if not profile:
        text = (
            "Анкета ещё не заполнена. Хочешь написать анкету сейчас? 🎯"
            if lang == "ru"
            else "Survey isn't filled out yet. Wanna write your survey now? 🎯"
        )
        await message.answer(text, reply_markup=get_survey_offer_keyboard(lang))
        return

    retake_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Написать анкету заново" if lang == "ru" else "🔄 Retake survey",
                    callback_data="survey_yes",
                )
            ]
        ]
    )

    if lang == "en":
        text = (
            f"<b>🧬 Your Saved Survey:</b>\n\n"
            f"👤 Name: <b>{profile.get('user_name') or '-'}</b>\n"
            f"🤖 Bot name: <b>{profile.get('bot_name') or '-'}</b>\n"
            f"🚀 Interests: <b>{profile.get('interests') or '-'}</b>\n"
            f"🎯 Problems / Goals: <b>{profile.get('problems') or '-'}</b>"
        )
    else:
        text = (
            f"<b>🧬 Твоя анкета:</b>\n\n"
            f"👤 Имя: <b>{profile.get('user_name') or '-'}</b>\n"
            f"🤖 Имя бота: <b>{profile.get('bot_name') or '-'}</b>\n"
            f"🚀 Увлечения: <b>{profile.get('interests') or '-'}</b>\n"
            f"🎯 Проблемы / Цели: <b>{profile.get('problems') or '-'}</b>"
        )
    await send_safe_message(message, text, reply_markup=retake_kb, parse_mode="HTML")


def _is_survey_trigger(text: str | None) -> bool:
    if not text:
        return False
    normalized = " ".join(text.replace("\ufe0f", "").strip().lower().split())
    return normalized in {
        "/survey",
        "🧬 анкета",
        "🧬 survey",
        "анкета",
        "survey",
    }


@dp.message(F.text.func(_is_survey_trigger))
async def cmd_survey(message: Message, state: FSMContext):
    touch_user_activity(message.from_user.id)
    await _send_survey_card(message, state)


def _build_profile_overview(user_id: int, rec: dict) -> tuple[str, InlineKeyboardMarkup]:
    lang = rec.get("lang", "ru")
    mode = rec.get("mode", DEFAULT_MODE)
    history = rec.get("history", [])
    profile = rec.get("profile") or {}
    member_num = rec.get("member_number", 1)
    messages_left = get_total_messages_left(rec)
    paid_left = max(0, rec.get("requests_balance", 0))
    tz_offset = rec.get("tz_offset", DEFAULT_TZ_OFFSET)
    notif_label = get_notif_freq_label(rec.get("notif_freq", DEFAULT_NOTIF_FREQ), lang)
    lang_label = "English 🇬🇧" if lang == "en" else "Русский 🇷🇺"
    mode_label = get_mode_label(mode, lang)
    msg_count = len(history)

    reset_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🧹 Сбросить историю чата" if lang == "ru" else "🧹 Reset chat history",
                    callback_data="profile_reset_chat",
                )
            ]
        ]
    )

    if lang == "en":
        survey_status = "✅ Saved" if profile else "❌ Not filled"
        text = (
            f"<b>👤 Bro Mentor Profile</b> 🔥\n\n"
            f"🆔 Member ID: <b>#{member_num}</b> (<code>{user_id}</code>)\n"
            f"🌐 Language: <b>{lang_label}</b>\n"
            f"🎭 Mode: <b>{mode_label}</b>\n"
            f"🕒 Timezone: <b>{format_tz_offset(tz_offset)}</b>\n"
            f"🔔 Notifications: <b>{notif_label}</b>\n"
            f"🧬 Survey in memory: <b>{survey_status}</b>\n"
            f"💬 Messages left: <b>{messages_left}</b> (purchased: <b>{paid_left}</b>)\n"
            f"🧠 Saved messages in memory: <b>{msg_count}/{MAX_HISTORY}</b>"
        )
    else:
        survey_status = "✅ Сохранена" if profile else "❌ Не заполнена"
        text = (
            f"<b>👤 Профиль Bro Mentor</b> 🔥\n\n"
            f"🆔 Айди участника: <b>#{member_num}</b> (<code>{user_id}</code>)\n"
            f"🌐 Язык: <b>{lang_label}</b>\n"
            f"🎭 Режим: <b>{mode_label}</b>\n"
            f"🕒 Часовой пояс: <b>{format_tz_offset(tz_offset)}</b>\n"
            f"🔔 Уведомления: <b>{notif_label}</b>\n"
            f"🧬 Анкета в памяти: <b>{survey_status}</b>\n"
            f"💬 Осталось сообщений: <b>{messages_left}</b> (купленных: <b>{paid_left}</b>)\n"
            f"🧠 Сообщений в памяти: <b>{msg_count}/{MAX_HISTORY}</b>"
        )
    return text, reset_kb


@dp.message(F.text.in_({"/profile", "/info", "👤 Профиль", "👤 Profile", "⚡️ Инфо", "⚡️ Info"}))
async def cmd_profile(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    touch_user_activity(user_id)
    rec = get_user_record(user_id)
    text, reset_kb = _build_profile_overview(user_id, rec)
    await message.answer(text, reply_markup=reset_kb, parse_mode="HTML")


@dp.callback_query(F.data == "profile_reset_chat")
async def process_profile_reset_callback(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    user_id = callback.from_user.id
    rec = get_user_record(user_id)
    lang = rec.get("lang", "ru")
    user_name = (rec.get("profile") or {}).get("user_name", "")
    save_history(user_id, [])

    updated_rec = get_user_record(user_id)
    text, reset_kb = _build_profile_overview(user_id, updated_rec)

    if lang == "en":
        call_name = f", {user_name}" if user_name else ", bro"
        toast = "Chat history cleared!"
        note = f"Chat history wiped clean{call_name} (your saved survey and requests stay intact). 🌑"
    else:
        call_name = f", {user_name}" if user_name else ", бро"
        toast = "История чата очищена!"
        note = f"История чата очищена{call_name} (анкета и запросы сохранены, ничего не забыл). 🌑"

    await callback.answer(toast)
    try:
        await callback.message.edit_text(text, reply_markup=reset_kb, parse_mode="HTML")
    except Exception:
        pass
    await callback.message.answer(note, reply_markup=get_main_menu(lang))


@dp.message(F.text.in_({"/reset", "🧹 Сброс", "🧹 Reset"}))
async def cmd_reset(message: Message, state: FSMContext):
    await state.clear()
    rec = get_user_record(message.from_user.id)
    lang = rec.get("lang", "ru")
    user_name = (rec.get("profile") or {}).get("user_name", "")
    save_history(message.from_user.id, [])

    if lang == "en":
        call_name = f", {user_name}" if user_name else ", bro"
        text = f"Chat history wiped clean{call_name} (your saved survey stays intact). 🌑"
    else:
        call_name = f", {user_name}" if user_name else ", бро"
        text = f"История чата очищена{call_name} (анкета в памяти сохранена, ничего не забыл). 🌑"
    await message.answer(text, reply_markup=get_main_menu(lang))


def _build_notifications_text(rec: dict) -> str:
    lang = rec.get("lang", "ru")
    freq = rec.get("notif_freq", DEFAULT_NOTIF_FREQ)
    tz_offset = rec.get("tz_offset", DEFAULT_TZ_OFFSET)
    messages_left = get_total_messages_left(rec)
    current_label = get_notif_freq_label(freq, lang)

    if lang == "en":
        return (
            f"<b>🔔 Check-in Notifications</b>\n\n"
            f"Current setting: <b>{current_label}</b>\n"
            f"Timezone: <b>{format_tz_offset(tz_offset)}</b> | Messages left: <b>{messages_left}</b>\n\n"
            f"How it works:\n"
            f"• <b>1st notification each day is ALWAYS free</b> (0 requests spent)\n"
            f"• Every extra notification in that same day costs <b>1 request</b> from your balance\n"
            f"• Schedule (local time): <b>1x</b> = 18:00, <b>2x</b> = 13:00 & 19:00, <b>4x</b> = 09:30, 13:30, 18:00 & 21:30\n"
            f"• Messages are generated dynamically from your recent chat context."
        )

    return (
        f"<b>🔔 Уведомления от бро</b>\n\n"
        f"Сейчас выбрано: <b>{current_label}</b>\n"
        f"Часовой пояс: <b>{format_tz_offset(tz_offset)}</b> | Осталось сообщений: <b>{messages_left}</b>\n\n"
        f"Как работает:\n"
        f"• <b>1-е уведомление за день — всегда бесплатное</b> (0 запросов)\n"
        f"• Каждое следующее за этот же день списывает <b>1 запрос</b> с баланса\n"
        f"• Время по твоему поясу: <b>1 раз</b> — 18:00, <b>2 раза</b> — 13:00 и 19:00, <b>4 раза</b> — 09:30, 13:30, 18:00 и 21:30\n"
        f"• Текст пишется каждый раз живым и по контексту ваших недавних сообщений."
    )


@dp.message(F.text.in_({"/notifications", "🔔 Уведомления", "🔔 Notifications"}))
async def cmd_notifications(message: Message):
    user_id = message.from_user.id
    touch_user_activity(user_id)
    rec = get_user_record(user_id)
    lang = rec.get("lang", "ru")
    await message.answer(
        _build_notifications_text(rec),
        reply_markup=get_notifications_keyboard(lang),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.in_({"notif_freq_0", "notif_freq_1", "notif_freq_2", "notif_freq_4"}))
async def process_notif_freq_callback(callback: CallbackQuery):
    freq_map = {
        "notif_freq_0": 0,
        "notif_freq_1": 1,
        "notif_freq_2": 2,
        "notif_freq_4": 4,
    }
    new_freq = freq_map[callback.data]
    user_id = callback.from_user.id
    set_user_notif_freq(user_id, new_freq)
    rec = get_user_record(user_id)
    lang = rec.get("lang", "ru")
    label = get_notif_freq_label(new_freq, lang)

    toast = f"Уведомления: {label}" if lang == "ru" else f"Notifications: {label}"
    await callback.answer(toast)
    try:
        await callback.message.edit_text(
            _build_notifications_text(rec),
            reply_markup=get_notifications_keyboard(lang),
            parse_mode="HTML",
        )
    except Exception:
        pass


@dp.message(F.text.in_({"/time", "🕒 Дата / время", "🕒 Date / Time"}))
async def cmd_datetime(message: Message):
    rec = get_user_record(message.from_user.id)
    lang = rec.get("lang", "ru")
    tz_offset = rec.get("tz_offset", DEFAULT_TZ_OFFSET)
    date_str, time_str, weekday_str = get_user_datetime_info(tz_offset, lang)

    if lang == "en":
        text = (
            f"<b>🕒 Current Date & Time</b>\n\n"
            f"📅 Date: <b>{date_str}</b> ({weekday_str})\n"
            f"⏰ Time: <b>{time_str}</b>\n"
            f"🌍 Timezone: <b>{format_tz_offset(tz_offset)}</b>\n\n"
            f"Pick your timezone below if needed:"
        )
    else:
        text = (
            f"<b>🕒 Текущая дата и время</b>\n\n"
            f"📅 Дата: <b>{date_str}</b> ({weekday_str})\n"
            f"⏰ Время: <b>{time_str}</b>\n"
            f"🌍 Часовой пояс: <b>{format_tz_offset(tz_offset)}</b>\n\n"
            f"Если у тебя другое время — выбери свой пояс ниже:"
        )
    await message.answer(text, reply_markup=get_tz_keyboard(lang), parse_mode="HTML")


@dp.callback_query(F.data.in_(set(TZ_PRESETS.keys())))
async def process_tz_callback(callback: CallbackQuery):
    new_offset = TZ_PRESETS[callback.data]
    user_id = callback.from_user.id
    set_user_tz(user_id, new_offset)
    lang = get_user_lang(user_id)
    date_str, time_str, weekday_str = get_user_datetime_info(new_offset, lang)

    if lang == "en":
        toast = f"Timezone set to {format_tz_offset(new_offset)}"
        text = (
            f"<b>🕒 Timezone Updated!</b>\n\n"
            f"📅 Date: <b>{date_str}</b> ({weekday_str})\n"
            f"⏰ Time: <b>{time_str}</b>\n"
            f"🌍 Timezone: <b>{format_tz_offset(new_offset)}</b>"
        )
    else:
        toast = f"Пояс: {format_tz_offset(new_offset)}"
        text = (
            f"<b>🕒 Часовой пояс обновлён!</b>\n\n"
            f"📅 Дата: <b>{date_str}</b> ({weekday_str})\n"
            f"⏰ Время: <b>{time_str}</b>\n"
            f"🌍 Часовой пояс: <b>{format_tz_offset(new_offset)}</b>"
        )
    await callback.answer(toast)
    await callback.message.edit_text(text, reply_markup=get_tz_keyboard(lang), parse_mode="HTML")


@dp.message(F.text.in_({"/lang", "🌐 Язык", "🌐 Language"}))
async def cmd_lang(message: Message):
    lang = get_user_lang(message.from_user.id)
    current_label = "English 🇬🇧" if lang == "en" else "Русский 🇷🇺"
    if lang == "en":
        text = f"Current language: <b>{current_label}</b>\nPick the language you want me to talk in:"
    else:
        text = f"Текущий язык: <b>{current_label}</b>\nВыбери язык, на котором будем общаться:"
    await message.answer(text, reply_markup=LANG_KEYBOARD, parse_mode="HTML")


@dp.message(F.text.in_({"/mode", "🎭 Режимы", "🎭 Modes"}))
async def cmd_mode(message: Message):
    rec = get_user_record(message.from_user.id)
    lang = rec.get("lang", "ru")
    current_mode_label = get_mode_label(rec.get("mode", DEFAULT_MODE), lang)
    if lang == "en":
        text = (
            f"Current mode: <b>{current_mode_label}</b>\n"
            f"Choose how I should approach our chat:"
        )
    else:
        text = (
            f"Текущий режим: <b>{current_mode_label}</b>\n"
            f"Выбери, под каким углом будем общаться:"
        )
    await message.answer(text, reply_markup=get_mode_keyboard(lang), parse_mode="HTML")


@dp.message(F.text.in_({"💳 Запросы", "💳 Requests"}))
async def cmd_buy_requests(message: Message):
    rec = get_user_record(message.from_user.id)
    lang = rec.get("lang", "ru")
    messages_left = get_total_messages_left(rec)
    if lang == "en":
        text = (
            f"Messages left: <b>{messages_left}</b>\n"
            f"⭐️ Choose a request pack in Telegram Stars:"
        )
    else:
        text = (
            f"Осталось сообщений: <b>{messages_left}</b>\n"
            f"⭐️ Выбери пакет запросов в Telegram Stars:"
        )
    await message.answer(text, reply_markup=BUY_REQUESTS_KEYBOARD, parse_mode="HTML")


@dp.callback_query(F.data.in_({"buy_100", "buy_200", "buy_500"}))
async def process_buy_requests_callback(callback: CallbackQuery):
    lang = get_user_lang(callback.from_user.id)
    pack = STAR_PACKS[callback.data]
    await callback.answer(f"{pack['stars']} ⭐️")

    if lang == "en":
        title = f"{pack['requests']} Bro Mentor Requests"
        description = f"Top up your balance with {pack['requests']} messages/photo analyses."
        price_label = f"{pack['requests']} requests"
    else:
        title = f"{pack['requests']} запросов Bro Mentor"
        description = f"Пополнение баланса на {pack['requests']} сообщений или разборов фото."
        price_label = f"{pack['requests']} запросов"

    await callback.message.answer_invoice(
        title=title,
        description=description,
        payload=f"pack_{pack['requests']}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=price_label, amount=pack["stars"])],
    )


@dp.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def process_successful_payment(message: Message):
    payment = message.successful_payment
    payload = payment.invoice_payload
    added_requests = int(payload.split("_")[1])
    user_id = message.from_user.id
    lang = get_user_lang(user_id)

    new_balance = add_user_requests(user_id, added_requests)
    messages_left = get_total_messages_left(get_user_record(user_id))
    print(
        f"💰 Оплата Stars от {user_id}: +{added_requests} запросов "
        f"(платный баланс: {new_balance}, всего доступно: {messages_left}) | ID: {payment.telegram_payment_charge_id}"
    )

    if lang == "en":
        text = (
            f"Payment received! ⭐️🔥 Added <b>+{added_requests} requests</b>.\n"
            f"Messages left: <b>{messages_left}</b>"
        )
    else:
        text = (
            f"Оплата прошла! ⭐️🔥 Начислил <b>+{added_requests} запросов</b>.\n"
            f"Осталось сообщений: <b>{messages_left}</b>"
        )
    await message.answer(text, reply_markup=get_main_menu(lang), parse_mode="HTML")


@dp.callback_query(F.data.in_({"lang_ru", "lang_en"}))
async def process_lang_callback(callback: CallbackQuery):
    new_lang = "en" if callback.data == "lang_en" else "ru"
    set_user_lang(callback.from_user.id, new_lang)
    await setup_bot_commands(bot, chat_id=callback.message.chat.id, lang=new_lang)
    if new_lang == "en":
        confirm_text = "Switched to <b>English 🇬🇧</b>. Let's get to work, bro! 🔥"
        toast_text = "Language set to English"
    else:
        confirm_text = "Переключил на <b>Русский 🇷🇺</b>. Погнали дальше, бро! 🔥"
        toast_text = "Язык переключён на русский"

    await callback.answer(toast_text)
    await callback.message.edit_text(confirm_text, parse_mode="HTML")
    await callback.message.answer("👇", reply_markup=get_main_menu(new_lang))


@dp.callback_query(F.data.in_({"mode_support", "mode_bro", "mode_mentor"}))
async def process_mode_callback(callback: CallbackQuery):
    mode_map = {
        "mode_support": "support",
        "mode_bro": "bro",
        "mode_mentor": "mentor",
    }
    new_mode = mode_map[callback.data]
    lang = get_user_lang(callback.from_user.id)
    set_user_mode(callback.from_user.id, new_mode)
    label = get_mode_label(new_mode, lang)

    if lang == "en":
        confirm_text = f"Switched mode to <b>{label}</b>. Context updated, bro! 🔥"
        toast_text = f"Mode: {label}"
    else:
        confirm_text = f"Включил режим <b>{label}</b>. Контекст подстроил, погнали! 🔥"
        toast_text = f"Режим: {label}"

    await callback.answer(toast_text)
    await callback.message.edit_text(confirm_text, parse_mode="HTML")


def _build_checkin_prompt(lang: str, mode: str, profile: dict, history: list[dict], slot_idx: int) -> list[dict]:
    profile = profile or {}
    user_name = (profile.get("user_name") or "").strip()
    bot_name = (profile.get("bot_name") or "").strip()
    interests = (profile.get("interests") or "").strip()
    problems = (profile.get("problems") or "").strip()
    recent_lines = []
    for msg in history[-6:]:
        role_label = "User" if msg.get("role") == "user" else "Bro"
        txt = (msg.get("content") or "").strip()
        if txt:
            recent_lines.append(f"{role_label}: {txt[:220]}")
    context_snippet = "\n".join(recent_lines) if recent_lines else "No recent messages yet."

    if lang == "en":
        b_name = bot_name if bot_name else "Gauter"
        u_hint = f"Call the user '{user_name}' naturally if it fits." if user_name else ""
        extra_info = f"Interests: {interests}. Goals/struggles: {problems}." if (interests or problems) else ""
        sys_txt = (
            f"You are {b_name}, an older bro and real mentor reaching out first as a natural check-in (#{slot_idx + 1} today). "
            f"Mode: {mode}. {u_hint} {extra_info} "
            "Write 1-2 short, punchy, human sentences with lively emojis tailored to the recent chat context below. "
            "Do NOT mention current date, time, day of week, or time of day. No markdown asterisks (**), no lists, no robotic phrasing."
        )
        user_txt = f"Recent chat context:\n{context_snippet}\n\nWrite a natural check-in message to re-engage the user."
    else:
        b_name = bot_name if bot_name else "Гаутер"
        u_hint = f"Обращайся к пользователю «{user_name}», если это звучит живо." if user_name else ""
        extra_info = f"Увлечения: {interests}. Цели/проблемы: {problems}." if (interests or problems) else ""
        sys_txt = (
            f"Ты — {b_name}, старший кореш и бро, который сам пишет первым как живое напоминание-крючок (#{slot_idx + 1} за сегодня). "
            f"Режим: {mode}. {u_hint} {extra_info} "
            "Напиши 1-2 коротких живых предложения с сочными эмодзи по делу и строго по свежему контексту переписки ниже. "
            "НЕ упоминай текущую дату, время, день недели или время суток. Без звёздочек (**), без списков и без сухого ИИ-тона."
        )
        user_txt = f"Недавний контекст чата:\n{context_snippet}\n\nНапиши живое сообщение, чтобы зацепить и вернуть в диалог."

    return [{"role": "system", "content": sys_txt}, {"role": "user", "content": user_txt}]


async def _notification_worker():
    while True:
        await asyncio.sleep(60)
        try:
            now_utc = datetime.now(timezone.utc)
            with DB_LOCK:
                db = load_db()
                user_items = list(db.items())

            for user_str, raw in user_items:
                if user_str == "__meta__" or not user_str.isdigit():
                    continue
                user_id = int(user_str)
                rec = normalize_user_record(raw)
                freq = rec.get("notif_freq", DEFAULT_NOTIF_FREQ)
                if freq <= 0:
                    continue

                last_active = rec.get("last_user_active_ts", 0.0)
                if (now_utc.timestamp() - last_active) > MAX_SILENT_DAYS_FOR_NOTIF * 86400:
                    continue

                tz_offset = rec.get("tz_offset", DEFAULT_TZ_OFFSET)
                local_now = now_utc + timedelta(hours=tz_offset)
                local_date_str = local_now.strftime("%Y-%m-%d")

                slots = NOTIF_SLOTS.get(freq, NOTIF_SLOTS[1])
                due_slot_index = None
                for idx, (target_h, target_m) in enumerate(slots):
                    slot_dt = local_now.replace(hour=target_h, minute=target_m, second=0, microsecond=0)
                    diff_sec = (local_now - slot_dt).total_seconds()
                    if 0 <= diff_sec < 120:
                        due_slot_index = idx
                        break

                if due_slot_index is None:
                    continue

                with DB_LOCK:
                    db = load_db()
                    current = normalize_user_record(db.get(user_str))
                    current, _ = sync_daily_quota(current, get_today_str())
                    if current.get("notif_date") != local_date_str:
                        current["notif_date"] = local_date_str
                        current["notif_sent_count"] = 0
                    sent_today = current.get("notif_sent_count", 0)
                    if due_slot_index < sent_today or sent_today >= freq:
                        db[user_str] = current
                        save_db(db)
                        continue

                    is_paid_slot = due_slot_index >= 1
                    if is_paid_slot:
                        w_left = current.get("welcome_requests", 0)
                        d_left = current.get("daily_requests", 0)
                        p_left = current.get("requests_balance", 0)
                        if w_left > 0:
                            w_left -= 1
                            if w_left == 0 and current.get("last_daily_date") is None:
                                current["last_daily_date"] = get_today_str()
                        elif d_left > 0:
                            d_left -= 1
                        elif p_left > 0:
                            p_left -= 1
                        else:
                            db[user_str] = current
                            save_db(db)
                            continue
                        current["welcome_requests"] = w_left
                        current["daily_requests"] = d_left
                        current["requests_balance"] = p_left

                    current["notif_sent_count"] = due_slot_index + 1
                    db[user_str] = current
                    save_db(db)

                lang = rec.get("lang", "ru")
                mode = rec.get("mode", DEFAULT_MODE)
                profile = rec.get("profile") or {}
                history = rec.get("history") or []
                try:
                    msgs = _build_checkin_prompt(lang, mode, profile, history, due_slot_index)
                    ping_text = await asyncio.to_thread(
                        call_groq_with_retry,
                        ACTIVE_MODEL,
                        msgs,
                        220,
                        0.7,
                    )
                    if is_paid_slot:
                        left_now = get_total_messages_left(get_user_record(user_id))
                        ping_text = append_messages_footer(ping_text, left_now, lang)
                    await bot.send_message(user_id, ping_text, parse_mode="HTML")
                except Exception as send_err:
                    print(f"⚠️ Не удалось отправить уведомление пользователю {user_id}: {send_err}")
        except Exception as loop_err:
            print(f"⚠️ Ошибка в фоновом воркере уведомлений: {loop_err}")


@dp.message(F.photo)
async def chat_with_photo(message: Message):
    user_id = message.from_user.id
    touch_user_activity(user_id)
    rec = get_user_record(user_id)
    lang = rec.get("lang", "ru")
    mode = rec.get("mode", DEFAULT_MODE)
    profile = rec.get("profile", {})
    tz_offset = rec.get("tz_offset", DEFAULT_TZ_OFFSET)
    history = list(rec.get("history", []))

    if not has_messages_left(user_id):
        no_req_text = (
            "Сообщения закончились! Выбери пакет в звёздах, чтобы продолжить:"
            if lang == "ru"
            else "You're out of messages! Pick a Star pack to keep going:"
        )
        await message.answer(no_req_text, reply_markup=BUY_REQUESTS_KEYBOARD)
        return

    await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    try:
        photo = message.photo[-1]
        img_buffer = io.BytesIO()
        await bot.download(photo, destination=img_buffer)
        img_b64 = base64.b64encode(img_buffer.getvalue()).decode("utf-8")

        caption = (message.caption or "").strip()
        prompt_text = (
            caption
            if caption
            else (
                "Check out this photo, bro, and break down what's going on."
                if lang == "en"
                else "Глянь фотку, бро, и разбери по-живому, что тут и к чему."
            )
        )

        system_prompt = build_system_prompt(lang, mode, profile, tz_offset, user_msg_len=len(prompt_text))
        vision_messages = [{"role": "system", "content": system_prompt}] + history[-10:] + [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_text},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"},
                    },
                ],
            }
        ]

        reply = await asyncio.to_thread(
            call_groq_with_retry,
            ACTIVE_MODEL,
            messages_payload,
            1500,
            0.65,
        )

        _, left_after = consume_one_message(user_id)

        history_note = f"[Фото: {caption}]" if caption else "[Фото без подписи]"
        history.append({"role": "user", "content": history_note})
        history.append({"role": "assistant", "content": reply})
        history = history[-MAX_HISTORY:]
        save_history(user_id, history)

        final_reply = append_messages_footer(reply, left_after, lang)
        await send_safe_message(message, final_reply, reply_markup=get_main_menu(lang), parse_mode="HTML")
    except Exception as e:
        await send_safe_message(message, f"Ошибка при разборе фото: {e}", reply_markup=get_main_menu(lang), parse_mode=None)


@dp.message(F.text)
async def chat_with_ai(message: Message, state: FSMContext):
    if _is_survey_trigger(message.text):
        touch_user_activity(message.from_user.id)
        await _send_survey_card(message, state)
        return

    user_id = message.from_user.id
    touch_user_activity(user_id)
    rec = get_user_record(user_id)
    lang = rec.get("lang", "ru")
    mode = rec.get("mode", DEFAULT_MODE)
    profile = rec.get("profile", {})
    tz_offset = rec.get("tz_offset", DEFAULT_TZ_OFFSET)
    history = list(rec.get("history", []))

    if not has_messages_left(user_id):
        no_req_text = (
            "Сообщения закончились! Выбери пакет в звёздах, чтобы продолжить:"
            if lang == "ru"
            else "You're out of messages! Pick a Star pack to keep going:"
        )
        await message.answer(no_req_text, reply_markup=BUY_REQUESTS_KEYBOARD)
        return

    trimmed_history = history[-CONTEXT_HISTORY_LIMIT:]
    messages_payload = (
        [{"role": "system", "content": build_system_prompt(lang, mode, profile, tz_offset, user_msg_len=len(message.text))}]
        + trimmed_history
        + [{"role": "user", "content": message.text}]
    )

    await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    try:
        reply = await asyncio.to_thread(
            call_groq_with_retry,
            ACTIVE_MODEL,
            messages_payload,
            700,
            0.65,
        )

        _, left_after = await asyncio.to_thread(consume_one_message, user_id)

        history.append({"role": "user", "content": message.text})
        history.append({"role": "assistant", "content": reply})
        history = history[-MAX_HISTORY:]
        await asyncio.to_thread(save_history, user_id, history)

        final_reply = append_messages_footer(reply, left_after, lang)
        await send_safe_message(message, final_reply, reply_markup=get_main_menu(lang), parse_mode="HTML")
    except Exception as e:
        await send_safe_message(message, f"Ошибка: {e}", reply_markup=get_main_menu(lang), parse_mode=None)

async def main():
    print("Бот запущен с профилем, ID, датой/временем, уведомлениями, фото и анкетой!")
    await setup_bot_commands(bot)
    asyncio.create_task(_notification_worker())
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
            
