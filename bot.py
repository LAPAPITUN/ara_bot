import asyncio
import html
import logging
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types, F
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN", "").strip()
_admin_raw = os.getenv("ADMIN_ID", "").strip()
if not TOKEN or not _admin_raw.isdigit():
    sys.exit("Задайте BOT_TOKEN и числовой ADMIN_ID в .env")
ADMIN_ID = int(_admin_raw)

TELEGRAM = "karapetyan_araik"
SHOP_PHONE = "+7 933 180-26-05"
MAP_URL = "https://yandex.ru/maps/-/CXvkJ8kq"

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR))
DB_PATH = DATA_DIR / "shop.db"


def legacy_file(name: str) -> Path:
    in_data = DATA_DIR / name
    if in_data.exists():
        return in_data
    return BASE_DIR / name

SPAM_LIMIT = 3
SPAM_WINDOW = timedelta(hours=1)
BROADCAST_PAUSE = 0.05
CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("ara_bot")

bot = Bot(token=TOKEN)
dp = Dispatcher()
dp.message.filter(F.chat.type == ChatType.PRIVATE)
dp.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def fmt_local(iso: str) -> str:
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%d.%m.%Y %H:%M")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                comment TEXT NOT NULL,
                user_id INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS news (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                text TEXT NOT NULL,
                photo_id TEXT
            );
            CREATE TABLE IF NOT EXISTS order_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        migrated = conn.execute(
            "SELECT 1 FROM meta WHERE key = 'legacy_txt'"
        ).fetchone()
        if migrated is None and _import_legacy(conn):
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('legacy_txt', '1')"
            )


def _import_legacy(conn: sqlite3.Connection) -> bool:
    now = utcnow().isoformat()
    users_file = legacy_file("users.txt")
    orders_file = legacy_file("orders.txt")
    news_file = legacy_file("news.txt")
    if not any(path.exists() for path in (users_file, orders_file, news_file)):
        return False
    if users_file.exists():
        for line in users_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.isdigit():
                conn.execute(
                    "INSERT OR IGNORE INTO users (user_id, created_at) VALUES (?, ?)",
                    (int(line), now),
                )
    if orders_file.exists():
        for line in orders_file.read_text(encoding="utf-8").splitlines():
            parsed = _parse_legacy_order(line.strip())
            if parsed:
                conn.execute(
                    """
                    INSERT INTO orders (created_at, name, phone, comment, user_id)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    parsed,
                )
    if news_file.exists():
        for line in news_file.read_text(encoding="utf-8").splitlines():
            parsed = _parse_legacy_news(line.strip())
            if parsed:
                conn.execute(
                    "INSERT INTO news (created_at, text, photo_id) VALUES (?, ?, ?)",
                    parsed,
                )
    log.info("Старые txt импортированы в shop.db")
    return True


def _parse_legacy_order(line: str) -> tuple[str, str, str, str, int] | None:
    parts = [p.strip() for p in line.split("|")]
    if len(parts) < 5:
        return None
    try:
        created = datetime.strptime(parts[0].strip("[] "), "%d.%m.%Y %H:%M")
        created = created.replace(tzinfo=datetime.now().astimezone().tzinfo)
    except ValueError:
        return None
    name = parts[1].removeprefix("Имя:").strip()
    phone = parts[2].removeprefix("Телефон:").strip()
    comment = parts[3].removeprefix("Запрос:").strip()
    user_raw = parts[4].removeprefix("User ID:").strip()
    if not user_raw.isdigit():
        return None
    return (created.astimezone(timezone.utc).isoformat(), name, phone, comment, int(user_raw))


def _parse_legacy_news(line: str) -> tuple[str, str, str] | None:
    parts = [p.strip() for p in line.split("|")]
    if len(parts) != 3:
        return None
    try:
        created = datetime.strptime(parts[0].strip("[] "), "%d.%m.%Y %H:%M")
        created = created.replace(tzinfo=datetime.now().astimezone().tzinfo)
    except ValueError:
        return None
    return (
        created.astimezone(timezone.utc).isoformat(),
        parts[1],
        parts[2],
    )


def add_user(user_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users (user_id, created_at) VALUES (?, ?)",
            (user_id, utcnow().isoformat()),
        )


def get_users() -> list[int]:
    with connect() as conn:
        rows = conn.execute("SELECT user_id FROM users").fetchall()
    return [row["user_id"] for row in rows]


def remove_user(user_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))


def save_news(text: str, photo_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO news (created_at, text, photo_id) VALUES (?, ?, ?)",
            (utcnow().isoformat(), text, photo_id or None),
        )


def get_last_news(limit: int = 5) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            "SELECT created_at, text, photo_id FROM news ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()


def save_order(name: str, phone: str, comment: str, user_id: int) -> int:
    now = utcnow().isoformat()
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO orders (created_at, name, phone, comment, user_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (now, name, phone, comment, user_id),
        )
        conn.execute(
            "INSERT INTO order_events (user_id, created_at) VALUES (?, ?)",
            (user_id, now),
        )
        conn.execute(
            "DELETE FROM order_events WHERE created_at < ?",
            ((utcnow() - SPAM_WINDOW).isoformat(),),
        )
        return int(cur.lastrowid)


def is_spam(user_id: int) -> bool:
    since = (utcnow() - SPAM_WINDOW).isoformat()
    with connect() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS n FROM order_events
            WHERE user_id = ? AND created_at >= ?
            """,
            (user_id, since),
        ).fetchone()
    return row["n"] >= SPAM_LIMIT


def count_table(table: str) -> int:
    if table not in {"users", "orders", "news"}:
        raise ValueError(table)
    with connect() as conn:
        row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
    return int(row["n"])


def get_last_orders(limit: int = 5) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            """
            SELECT created_at, name, phone, comment, user_id
            FROM orders ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()


def export_orders_text() -> str:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT created_at, name, phone, comment, user_id
            FROM orders ORDER BY id
            """
        ).fetchall()
    lines = []
    for row in rows:
        lines.append(
            f"[{fmt_local(row['created_at'])}] | "
            f"Имя: {row['name']} | Телефон: {row['phone']} | "
            f"Запрос: {row['comment']} | User ID: {row['user_id']}"
        )
    return "\n".join(lines)


def is_valid_phone(text: str) -> bool:
    digits = "".join(ch for ch in text if ch.isdigit())
    return 10 <= len(digits) <= 15


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


def h(value: object) -> str:
    return html.escape(str(value), quote=True)


def main_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Оставить заявку", callback_data="order")],
        [InlineKeyboardButton(text="📰 Новости", callback_data="news")],
        [
            InlineKeyboardButton(text="🏪 О магазине", callback_data="about"),
            InlineKeyboardButton(text="📞 Контакты", callback_data="contacts"),
        ],
    ])


def back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="main_menu")]
    ])


def after_order_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 В главное меню", callback_data="main_menu")]
    ])


def news_skip_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏭️ Пропустить (без фото)", callback_data="news_skip_photo")]
    ])


def phone_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить мой номер", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Отправить", callback_data="order_confirm")],
        [InlineKeyboardButton(text="✏️ Заполнить заново", callback_data="order_redo")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="main_menu")],
    ])


class OrderForm(StatesGroup):
    name = State()
    phone = State()
    comment = State()
    confirm = State()


class NewsForm(StatesGroup):
    text = State()
    photo = State()


MAIN_TEXT = (
    "🏪 <b>Магазин автозапчастей</b>\n\n"
    "Выберите действие в меню ниже 👇"
)


def order_preview(data: dict) -> str:
    return (
        "📋 <b>Проверьте заявку</b>\n\n"
        f"👤 Имя: {h(data['name'])}\n"
        f"📱 Телефон: {h(data['phone'])}\n"
        f"💬 Запрос: {h(data['comment'])}"
    )


@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    add_user(message.from_user.id)
    await message.answer(
        f"Здравствуйте, {h(message.from_user.first_name)}! 👋\n\n" + MAIN_TEXT,
        parse_mode="HTML",
        reply_markup=main_menu_kb(),
    )


@dp.callback_query(F.data == "main_menu")
async def cb_main_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await callback.message.edit_text(
            MAIN_TEXT, parse_mode="HTML", reply_markup=main_menu_kb()
        )
    except TelegramBadRequest:
        await callback.message.answer(
            MAIN_TEXT, parse_mode="HTML", reply_markup=main_menu_kb()
        )
    await callback.answer()


@dp.callback_query(F.data == "about")
async def cb_about(callback: types.CallbackQuery):
    text = (
        "🏪 <b>О магазине</b>\n\n"
        "Работаем с 2002 года.\n"
        "Широкий выбор запчастей для отечественных и импортных авто.\n"
        "Поможем подобрать деталь по VIN или артикулу.\n\n"
        "✅ <i>Только проверенные детали для вашей уверенности на дороге</i>"
    )
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=back_kb())
    await callback.answer()


@dp.callback_query(F.data == "contacts")
async def cb_contacts(callback: types.CallbackQuery):
    text = (
        "📞 <b>Наши контакты</b>\n\n"
        "📍 Адрес: пос. Иноземцево, ул. Маяковского, д.29\n"
        "🕒 Режим работы: ежедневно с 8:00 до 18:00\n"
        f"📱 Телефон: {SHOP_PHONE}\n"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📍 Мы на карте", url=MAP_URL)],
        [InlineKeyboardButton(text="💬 Написать в Telegram", url=f"https://t.me/{TELEGRAM}")],
        [InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="main_menu")],
    ])
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


@dp.callback_query(F.data == "news")
async def cb_news(callback: types.CallbackQuery):
    news = list(reversed(get_last_news(5)))
    if not news:
        await callback.message.edit_text("📰 Пока новостей нет.", reply_markup=back_kb())
        await callback.answer()
        return

    await callback.message.edit_text(
        "📰 <b>Последние новости:</b>",
        parse_mode="HTML",
        reply_markup=back_kb(),
    )
    for row in news:
        msg = f"🕒 <i>{h(fmt_local(row['created_at']))}</i>\n\n{row['text']}"
        photo_id = row["photo_id"] or ""
        try:
            if photo_id and len(msg) <= CAPTION_LIMIT:
                await callback.message.answer_photo(photo_id, caption=msg, parse_mode="HTML")
            else:
                await callback.message.answer(msg[:MESSAGE_LIMIT], parse_mode="HTML")
        except TelegramBadRequest:
            log.warning("Не удалось показать новость id-пользователя %s", callback.from_user.id)
    await callback.answer()


@dp.message(Command("news"))
async def cmd_news(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У вас нет доступа к этой команде.")
        return
    await state.set_state(NewsForm.text)
    await message.answer(
        "📰 <b>Создание новости</b>\n\n"
        "Отправьте текст новости. HTML-разметка сохранится: <b>жирный</b>, <i>курсив</i>.\n"
        f"С фото текст не длиннее {CAPTION_LIMIT} символов.\n"
        "Для отмены — /cancel",
        parse_mode="HTML",
    )


@dp.message(NewsForm.text)
async def news_text(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    if not message.text:
        await message.answer("⚠️ Отправьте текстовое сообщение.")
        return
    if len(message.text) > MESSAGE_LIMIT:
        await message.answer(f"⚠️ Текст длиннее {MESSAGE_LIMIT} символов. Сократите его.")
        return
    await state.update_data(news_text=message.text)
    await state.set_state(NewsForm.photo)
    await message.answer(
        "📎 Теперь прикрепите фото (или нажмите «Пропустить»):",
        reply_markup=news_skip_kb(),
    )


async def publish_news(message: types.Message, state: FSMContext, photo_id: str) -> None:
    data = await state.get_data()
    text = data.get("news_text", "")
    if photo_id and len(text) > CAPTION_LIMIT:
        await state.set_state(NewsForm.text)
        await message.answer(
            f"⚠️ С фото подпись не длиннее {CAPTION_LIMIT} символов "
            f"(сейчас {len(text)}). Отправьте более короткий текст."
        )
        return
    await state.clear()
    await message.answer("⏳ Рассылаю новость...")
    await send_news_to_all(message, text, photo_id)


@dp.callback_query(F.data == "news_skip_photo", NewsForm.photo)
async def news_skip_photo(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await state.clear()
        await callback.answer()
        return
    await publish_news(callback.message, state, "")
    await callback.answer()


@dp.message(NewsForm.photo, F.photo)
async def news_photo(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    await publish_news(message, state, message.photo[-1].file_id)


@dp.message(NewsForm.photo)
async def news_photo_invalid(message: types.Message):
    await message.answer("⚠️ Отправьте фото или нажмите «Пропустить».")


async def send_one(user_id: int, text: str, photo_id: str) -> None:
    if photo_id:
        await bot.send_photo(user_id, photo_id, caption=text, parse_mode="HTML")
    else:
        await bot.send_message(user_id, text, parse_mode="HTML")


async def send_news_to_all(message: types.Message, text: str, photo_id: str) -> None:
    save_news(text, photo_id)
    sent, failed, removed = 0, 0, 0
    for user_id in get_users():
        try:
            await send_one(user_id, text, photo_id)
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                await send_one(user_id, text, photo_id)
                sent += 1
            except TelegramForbiddenError:
                remove_user(user_id)
                removed += 1
            except Exception:
                failed += 1
                log.warning("Повтор рассылки не удался, user_id=%s", user_id)
        except TelegramForbiddenError:
            remove_user(user_id)
            removed += 1
        except TelegramBadRequest as exc:
            if "chat not found" in str(exc).lower() or "user is deactivated" in str(exc).lower():
                remove_user(user_id)
                removed += 1
            else:
                failed += 1
                log.warning("Рассылка отклонена, user_id=%s: %s", user_id, exc)
        except Exception:
            failed += 1
            log.exception("Ошибка рассылки user_id=%s", user_id)
        await asyncio.sleep(BROADCAST_PAUSE)

    await message.answer(
        "✅ <b>Рассылка завершена</b>\n\n"
        f"📬 Доставлено: {sent}\n"
        f"🚫 Удалено из базы: {removed}\n"
        f"❌ Ошибок: {failed}",
        parse_mode="HTML",
        reply_markup=main_menu_kb(),
    )


@dp.message(Command("cancel"))
async def cmd_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "❌ Действие отменено.",
        reply_markup=main_menu_kb(),
    )


@dp.message(Command("stats"))
async def cmd_stats(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У вас нет доступа к этой команде.")
        return
    await message.answer(
        "📊 <b>Статистика бота</b>\n\n"
        f"👥 Пользователей: {count_table('users')}\n"
        f"📋 Заявок: {count_table('orders')}\n"
        f"📰 Новостей: {count_table('news')}",
        parse_mode="HTML",
        reply_markup=main_menu_kb(),
    )


def format_order(row: sqlite3.Row) -> str:
    return (
        f"🕒 {h(fmt_local(row['created_at']))}\n"
        f"👤 {h(row['name'])}\n"
        f"📱 {h(row['phone'])}\n"
        f"💬 {h(row['comment'])}\n"
        f"🆔 {row['user_id']}"
    )


@dp.message(Command("last"))
async def cmd_last(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У вас нет доступа к этой команде.")
        return
    orders = get_last_orders(5)
    if not orders:
        await message.answer("📭 Заявок пока нет.", reply_markup=main_menu_kb())
        return
    text = "📋 <b>Последние заявки:</b>\n\n" + "\n\n".join(
        format_order(row) for row in orders
    )
    await message.answer(text[:MESSAGE_LIMIT], parse_mode="HTML", reply_markup=main_menu_kb())


@dp.message(Command("users"))
async def cmd_users(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У вас нет доступа к этой команде.")
        return
    await message.answer(
        f"👥 В базе <b>{count_table('users')}</b> пользователей.",
        parse_mode="HTML",
        reply_markup=main_menu_kb(),
    )


@dp.callback_query(F.data == "order")
async def cb_order_start(callback: types.CallbackQuery, state: FSMContext):
    if is_spam(callback.from_user.id):
        await callback.answer(
            "⚠️ Вы отправили слишком много заявок. Попробуйте через час.",
            show_alert=True,
        )
        return
    await state.set_state(OrderForm.name)
    await callback.message.edit_text(
        "📋 <b>Оформление заявки</b>\n\nШаг 1 из 3. Как вас зовут?",
        parse_mode="HTML",
        reply_markup=back_kb(),
    )
    await callback.answer()


@dp.callback_query(F.data == "order_redo")
async def cb_order_redo(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(OrderForm.name)
    await callback.message.edit_text(
        "📋 <b>Оформление заявки</b>\n\nШаг 1 из 3. Как вас зовут?",
        parse_mode="HTML",
        reply_markup=back_kb(),
    )
    await callback.answer()


@dp.message(OrderForm.name)
async def order_name(message: types.Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Пожалуйста, отправьте текстовое сообщение.")
        return
    name = message.text.strip()
    if len(name) < 2 or len(name) > 50:
        await message.answer("⚠️ Имя должно быть от 2 до 50 символов. Введите ещё раз:")
        return
    await state.update_data(name=name)
    await state.set_state(OrderForm.phone)
    await message.answer(
        "📋 Шаг 2 из 3. Нажмите кнопку ниже или введите телефон "
        "в формате <b>+7 999 123-45-67</b>.",
        parse_mode="HTML",
        reply_markup=phone_kb(),
    )


async def accept_phone(message: types.Message, state: FSMContext, phone: str) -> None:
    await state.update_data(phone=phone)
    await state.set_state(OrderForm.comment)
    await message.answer(
        "📋 Шаг 3 из 3. Что вас интересует?\n"
        "Напишите название детали, артикул или VIN авто:",
        reply_markup=ReplyKeyboardRemove(),
    )


@dp.message(OrderForm.phone, F.contact)
async def order_phone_contact(message: types.Message, state: FSMContext):
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer("⚠️ Отправьте свой номер кнопкой «Отправить мой номер».")
        return
    phone = contact.phone_number.strip()
    if not is_valid_phone(phone):
        await message.answer("⚠️ Этот номер не подходит. Введите телефон текстом.")
        return
    await accept_phone(message, state, phone)


@dp.message(OrderForm.phone)
async def order_phone(message: types.Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Отправьте номер кнопкой или текстом.")
        return
    phone = message.text.strip()
    if not is_valid_phone(phone):
        await message.answer(
            "⚠️ Похоже, номер введён неверно.\n\n"
            "Введите телефон в формате <b>+7 999 123-45-67</b> "
            "(от 10 до 15 цифр).",
            parse_mode="HTML",
        )
        return
    await accept_phone(message, state, phone)


@dp.message(OrderForm.comment)
async def order_comment(message: types.Message, state: FSMContext):
    if not message.text:
        await message.answer("⚠️ Пожалуйста, отправьте текстовое сообщение.")
        return
    comment = message.text.strip()
    if len(comment) < 3 or len(comment) > 500:
        await message.answer("⚠️ Запрос должен быть от 3 до 500 символов. Введите ещё раз:")
        return
    await state.update_data(comment=comment)
    data = await state.get_data()
    await state.set_state(OrderForm.confirm)
    await message.answer(order_preview(data), parse_mode="HTML", reply_markup=confirm_kb())


@dp.message(OrderForm.confirm)
async def order_confirm_text(message: types.Message):
    await message.answer("Нажмите «Отправить» или «Заполнить заново».", reply_markup=confirm_kb())


@dp.callback_query(F.data == "order_confirm", OrderForm.confirm)
async def order_confirm(callback: types.CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    if is_spam(user_id):
        await state.clear()
        await callback.answer(
            "⚠️ Слишком много заявок. Попробуйте через час.",
            show_alert=True,
        )
        return

    data = await state.get_data()
    name = (data.get("name") or "").strip()
    phone = (data.get("phone") or "").strip()
    comment = (data.get("comment") or "").strip()
    if not (2 <= len(name) <= 50 and is_valid_phone(phone) and 3 <= len(comment) <= 500):
        await state.clear()
        await callback.answer("Заявка устарела, заполните её заново.", show_alert=True)
        return

    await state.clear()
    try:
        order_id = save_order(name, phone, comment, user_id)
    except Exception:
        log.exception("Не удалось сохранить заявку user_id=%s", user_id)
        await callback.message.edit_text(
            f"⚠️ Не удалось сохранить заявку. Позвоните нам: {SHOP_PHONE}",
            reply_markup=after_order_kb(),
        )
        await callback.answer()
        return

    admin_text = (
        f"🆕 <b>Новая заявка #{order_id}</b>\n"
        f"🕒 {h(datetime.now().strftime('%d.%m.%Y %H:%M'))}\n\n"
        f"👤 Имя: {h(name)}\n"
        f"📱 Телефон: {h(phone)}\n"
        f"💬 Запрос: {h(comment)}\n"
        f"🆔 User ID: {user_id}"
    )
    try:
        await bot.send_message(ADMIN_ID, admin_text, parse_mode="HTML")
        sent_ok = True
    except Exception:
        log.exception("Не удалось отправить заявку #%s админу", order_id)
        sent_ok = False

    if sent_ok:
        await callback.message.edit_text(
            "✅ <b>Спасибо! Ваша заявка принята.</b>\n"
            "Мы свяжемся с вами в ближайшее время.",
            parse_mode="HTML",
            reply_markup=after_order_kb(),
        )
    else:
        await callback.message.edit_text(
            f"⚠️ Заявка сохранена, но уведомление не ушло. "
            f"Позвоните нам: {SHOP_PHONE}",
            reply_markup=after_order_kb(),
        )
    await callback.answer()
    log.info("Заявка #%s сохранена, user_id=%s", order_id, user_id)


@dp.message(Command("export"))
async def cmd_export(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У вас нет доступа к этой команде.")
        return
    text = export_orders_text()
    if not text:
        await message.answer("📭 Заявок пока нет.")
        return
    payload = BufferedInputFile(
        text.encode("utf-8"),
        filename=f"orders_{datetime.now().strftime('%Y%m%d_%H%M')}.txt",
    )
    try:
        await message.answer_document(
            payload,
            caption=f"📋 Все заявки на {datetime.now().strftime('%d.%m.%Y %H:%M')}",
        )
    except Exception:
        log.exception("Экспорт заявок не удался")
        await message.answer("❌ Не удалось отправить файл. Попробуйте позже.")


@dp.message()
async def fallback(message: types.Message):
    await message.answer(
        "🤔 Я вас не понял.\nВоспользуйтесь кнопками меню ниже 👇",
        reply_markup=main_menu_kb(),
    )


async def main() -> None:
    init_db()
    log.info("Бот запущен")
    try:
        await bot.send_message(
            ADMIN_ID,
            "✅ <b>Бот запущен</b>\n"
            f"🕒 {h(datetime.now().strftime('%d.%m.%Y %H:%M'))}\n"
            "🤖 Работаю в штатном режиме.",
            parse_mode="HTML",
        )
    except Exception:
        log.exception("Не удалось отправить уведомление о запуске")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
