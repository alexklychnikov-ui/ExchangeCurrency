import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

import sqlite3
import telebot
from dotenv import load_dotenv
from telebot import apihelper, types

from current_api import convert_currency

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CURRENCY_ACCESS_KEY = os.getenv("CURRENCY_ACCESS_KEY")
DB_PATH = os.getenv("WALLET_DB_PATH", "travel_wallet.db")
PROXY_URL = os.getenv("TELEGRAM_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")

if not TELEGRAM_TOKEN or not CURRENCY_ACCESS_KEY:
    raise RuntimeError("Нужно задать TELEGRAM_TOKEN и CURRENCY_ACCESS_KEY в .env")

if PROXY_URL:
    apihelper.proxy = {"https": PROXY_URL, "http": PROXY_URL}
else:
    apihelper.proxy = {}

bot = telebot.TeleBot(TELEGRAM_TOKEN, parse_mode="HTML")


def quantize_amount(value: Any, digits: str = "0.01") -> Decimal:
    return Decimal(str(value)).quantize(Decimal(digits), rounding=ROUND_HALF_UP)


def now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


def fmt_money(amount: Decimal, currency: str) -> str:
    return f"{quantize_amount(amount):f} {currency}"


@dataclass
class Trip:
    id: int
    user_id: int
    title: str
    country_from: str
    country_to: str
    home_currency: str
    dest_currency: str
    rate: float
    manual_rate: int
    balance_home: float
    balance_dest: float
    created_at: str


class TravelDB:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self.lock:
            cur = self.conn.cursor()
            cur.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS trips(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    country_from TEXT,
                    country_to TEXT,
                    home_currency TEXT NOT NULL,
                    dest_currency TEXT NOT NULL,
                    rate REAL NOT NULL,
                    manual_rate INTEGER DEFAULT 0,
                    balance_home REAL NOT NULL,
                    balance_dest REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS expenses(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trip_id INTEGER NOT NULL,
                    amount_dest REAL NOT NULL,
                    amount_home REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(trip_id) REFERENCES trips(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS active_trip(
                    user_id INTEGER PRIMARY KEY,
                    trip_id INTEGER NOT NULL,
                    FOREIGN KEY(trip_id) REFERENCES trips(id) ON DELETE CASCADE
                );
                """
            )
            self.conn.commit()

    def create_trip(
        self,
        user_id: int,
        title: str,
        country_from: str,
        country_to: str,
        home_currency: str,
        dest_currency: str,
        rate: Decimal,
        start_home: Decimal,
        start_dest: Decimal,
        manual_rate: bool,
    ) -> int:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO trips(
                    user_id, title, country_from, country_to,
                    home_currency, dest_currency, rate, manual_rate,
                    balance_home, balance_dest, created_at
                )
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    user_id,
                    title,
                    country_from,
                    country_to,
                    home_currency,
                    dest_currency,
                    float(rate),
                    int(manual_rate),
                    float(start_home),
                    float(start_dest),
                    now_iso(),
                ),
            )
            trip_id = cur.lastrowid
            self.conn.commit()
            return trip_id

    def list_trips(self, user_id: int) -> List[Trip]:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                "SELECT * FROM trips WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            )
            rows = cur.fetchall()
        return [Trip(**dict(r)) for r in rows]

    def get_trip(self, trip_id: int) -> Optional[Trip]:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM trips WHERE id = ?", (trip_id,))
            row = cur.fetchone()
        return Trip(**dict(row)) if row else None

    def set_active_trip(self, user_id: int, trip_id: int) -> None:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                "INSERT INTO active_trip(user_id, trip_id) VALUES(?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET trip_id=excluded.trip_id",
                (user_id, trip_id),
            )
            self.conn.commit()

    def get_active_trip(self, user_id: int) -> Optional[Trip]:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT t.* FROM trips t
                JOIN active_trip a ON a.trip_id = t.id
                WHERE a.user_id = ?
                """,
                (user_id,),
            )
            row = cur.fetchone()
        return Trip(**dict(row)) if row else None

    def add_expense(
        self, trip_id: int, amount_dest: Decimal, amount_home: Decimal
    ) -> None:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO expenses(trip_id, amount_dest, amount_home, created_at)
                VALUES(?,?,?,?)
                """,
                (trip_id, float(amount_dest), float(amount_home), now_iso()),
            )
            cur.execute(
                """
                UPDATE trips
                SET balance_dest = balance_dest - ?,
                    balance_home = balance_home - ?
                WHERE id = ?
                """,
                (float(amount_dest), float(amount_home), trip_id),
            )
            self.conn.commit()

    def get_history(self, trip_id: int, limit: int = 15) -> List[sqlite3.Row]:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT amount_dest, amount_home, created_at
                FROM expenses
                WHERE trip_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (trip_id, limit),
            )
            return cur.fetchall()

    def update_rate(self, trip_id: int, rate: Decimal, manual_rate: bool) -> None:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                "UPDATE trips SET rate = ?, manual_rate = ? WHERE id = ?",
                (float(rate), int(manual_rate), trip_id),
            )
            self.conn.commit()


db = TravelDB(DB_PATH)


def currency_supported(code: str) -> bool:
    code = code.upper()
    # Проверяем через convert; если API вернул success, валютный код рабочий
    data = convert_currency(1, code, code, CURRENCY_ACCESS_KEY)
    return bool(data and data.get("success"))


COUNTRY_TO_CURRENCY = {
    "россия": "RUB",
    "сша": "USD",
    "китай": "CNY",
    "таиланд": "THB",
    "турция": "TRY",
    "вьетнам": "VND",
    "индия": "INR",
    "япония": "JPY",
    "германия": "EUR",
    "франция": "EUR",
    "италия": "EUR",
    "испания": "EUR",
    "греция": "EUR",
    "польша": "PLN",
    "великобритания": "GBP",
    "англия": "GBP",
    "швейцария": "CHF",
    "канада": "CAD",
    "австралия": "AUD",
    "новая зеландия": "NZD",
    "аргентина": "ARS",
    "бразилия": "BRL",
    "мексика": "MXN",
    "египет": "EGP",
    "оаэ": "AED",
    "саудовская аравия": "SAR",
    "израиль": "ILS",
    "южная корея": "KRW",
    "сингапур": "SGD",
    "малайзия": "MYR",
    "индонезия": "IDR",
    "филиппины": "PHP",
}


def get_currency_for_country(country: str) -> Optional[str]:
    return COUNTRY_TO_CURRENCY.get(country.lower().strip())


def get_rate(from_currency: str, to_currency: str) -> Optional[Decimal]:
    data = convert_currency(1, from_currency, to_currency, CURRENCY_ACCESS_KEY)
    if not data:
        return None
    rate_value = data.get("result") or data.get("info", {}).get("rate")
    if rate_value is None:
        return None
    return quantize_amount(rate_value, "0.0001")


def convert_amount(amount: Decimal, from_currency: str, to_currency: str) -> Optional[Decimal]:
    data = convert_currency(float(amount), from_currency, to_currency, CURRENCY_ACCESS_KEY)
    if not data:
        return None
    result = data.get("result")
    return quantize_amount(result) if result is not None else None


user_state: Dict[int, Dict[str, Any]] = {}
pending_expenses: Dict[int, Dict[str, Any]] = {}


def main_menu() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(types.InlineKeyboardButton("🆕 Создать путешествие", callback_data="menu_create"))
    kb.add(
        types.InlineKeyboardButton("🌍 Мои путешествия", callback_data="menu_trips"),
        types.InlineKeyboardButton("💰 Баланс", callback_data="menu_balance"),
    )
    kb.add(
        types.InlineKeyboardButton("📊 История расходов", callback_data="menu_history"),
        types.InlineKeyboardButton("♻ Изменить курс", callback_data="menu_setrate"),
    )
    return kb


def ask_new_trip(user_id: int, chat_id: int) -> None:
    user_state[user_id] = {"stage": "country_from", "data": {}}
    bot.send_message(chat_id, "Стартуем новое путешествие.\nУкажи страну отправления:")


def ensure_active_trip(user_id: int, chat_id: int) -> Optional[Trip]:
    trip = db.get_active_trip(user_id)
    if not trip:
        bot.send_message(chat_id, "Нет активного путешествия. Создай или выбери его.", reply_markup=main_menu())
    return trip


def render_trip_card(trip: Trip) -> str:
    return (
        f"«{trip.title}»\n"
        f"{trip.country_from} → {trip.country_to}\n"
        f"{trip.home_currency} ⇄ {trip.dest_currency}\n"
        f"Текущий курс: 1 {trip.dest_currency} = {quantize_amount(trip.rate, '0.0001')} {trip.home_currency}\n"
        f"Баланс: {fmt_money(Decimal(trip.balance_dest), trip.dest_currency)} = "
        f"{fmt_money(Decimal(trip.balance_home), trip.home_currency)}"
    )


@bot.message_handler(commands=["start"])
def handle_start(message: types.Message) -> None:
    bot.send_message(
        message.chat.id,
        "👋 Привет! Я ваш личный помощник для учёта расходов в путешествиях.\n"
        "Создайте новое путешествие, чтобы начать отслеживать расходы.",
        reply_markup=main_menu(),
    )


@bot.message_handler(commands=["newtrip"])
def handle_newtrip(message: types.Message) -> None:
    ask_new_trip(message.from_user.id, message.chat.id)


@bot.message_handler(commands=["switch"])
def handle_switch(message: types.Message) -> None:
    show_trips(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["balance"])
def handle_balance_cmd(message: types.Message) -> None:
    show_balance(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["history"])
def handle_history_cmd(message: types.Message) -> None:
    show_history(message.chat.id, message.from_user.id)


@bot.message_handler(commands=["setrate"])
def handle_setrate_cmd(message: types.Message) -> None:
    start_rate_change(message.chat.id, message.from_user.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("menu_"))
def handle_menu(call: types.CallbackQuery) -> None:
    data = call.data
    if data == "menu_create":
        ask_new_trip(call.from_user.id, call.message.chat.id)
    elif data == "menu_trips":
        show_trips(call.message.chat.id, call.from_user.id)
    elif data == "menu_balance":
        show_balance(call.message.chat.id, call.from_user.id)
    elif data == "menu_history":
        show_history(call.message.chat.id, call.from_user.id)
    elif data == "menu_setrate":
        start_rate_change(call.message.chat.id, call.from_user.id)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("trip_"))
def handle_trip_switch(call: types.CallbackQuery) -> None:
    trip_id = int(call.data.split("_")[1])
    trip = db.get_trip(trip_id)
    if not trip:
        bot.answer_callback_query(call.id, "Путешествие не найдено")
        return
    db.set_active_trip(call.from_user.id, trip_id)
    bot.edit_message_text(
        f"Активировано путешествие «{trip.title}».",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        reply_markup=main_menu(),
    )
    bot.answer_callback_query(call.id, "Готово")


@bot.callback_query_handler(func=lambda call: call.data in {"rate_ok", "rate_manual"})
def handle_rate_decision(call: types.CallbackQuery) -> None:
    state = user_state.get(call.from_user.id)
    if not state or state.get("stage") != "rate_confirm":
        bot.answer_callback_query(call.id, "Нет ожидаемого курса.")
        return
    bot.answer_callback_query(call.id)
    if call.data == "rate_ok":
        state["stage"] = "initial_amount"
        bot.send_message(
            call.message.chat.id,
            "Введи стартовую сумму в домашней валюте:",
        )
    else:
        state["stage"] = "manual_rate"
        bot.send_message(
            call.message.chat.id,
            "Введи желаемый курс (1 валюта назначения = ? домашней):",
        )


@bot.callback_query_handler(func=lambda call: call.data in {"expense_yes", "expense_no"})
def handle_expense_decision(call: types.CallbackQuery) -> None:
    data = pending_expenses.get(call.from_user.id)
    if not data:
        bot.answer_callback_query(call.id, "Нет суммы к записи.")
        return
    bot.answer_callback_query(call.id)
    if call.data == "expense_no":
        pending_expenses.pop(call.from_user.id, None)
        bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
        bot.send_message(call.message.chat.id, "Ок, не записываю.", reply_markup=main_menu())
        return
    trip = db.get_trip(data["trip_id"])
    if not trip:
        bot.send_message(call.message.chat.id, "Путешествие не найдено.")
        pending_expenses.pop(call.from_user.id, None)
        return
    db.add_expense(trip.id, data["amount_dest"], data["amount_home"])
    pending_expenses.pop(call.from_user.id, None)
    updated = db.get_trip(trip.id)
    bot.edit_message_text(
        f"Расход учтён.\nОстаток: {fmt_money(Decimal(updated.balance_dest), updated.dest_currency)} = "
        f"{fmt_money(Decimal(updated.balance_home), updated.home_currency)}",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        reply_markup=main_menu(),
    )


def show_trips(chat_id: int, user_id: int) -> None:
    trips = db.list_trips(user_id)
    if not trips:
        bot.send_message(chat_id, "Пока нет путешествий. Создай новое.", reply_markup=main_menu())
        return
    active = db.get_active_trip(user_id)
    kb = types.InlineKeyboardMarkup()
    for trip in trips:
        label = f"⭐ {trip.title}" if active and trip.id == active.id else trip.title
        kb.add(types.InlineKeyboardButton(label, callback_data=f"trip_{trip.id}"))
    bot.send_message(chat_id, "Выбери путешествие:", reply_markup=kb)


def show_balance(chat_id: int, user_id: int) -> None:
    trip = ensure_active_trip(user_id, chat_id)
    if not trip:
        return
    bot.send_message(chat_id, render_trip_card(trip), reply_markup=main_menu())


def show_history(chat_id: int, user_id: int) -> None:
    trip = ensure_active_trip(user_id, chat_id)
    if not trip:
        return
    rows = db.get_history(trip.id)
    if not rows:
        bot.send_message(chat_id, "Расходов пока нет.", reply_markup=main_menu())
        return
    lines = ["Последние расходы:"]
    for row in rows:
        lines.append(
            f"- {fmt_money(Decimal(row['amount_dest']), trip.dest_currency)} → "
            f"{fmt_money(Decimal(row['amount_home']), trip.home_currency)} ({row['created_at']})"
        )
    bot.send_message(chat_id, "\n".join(lines), reply_markup=main_menu())


def start_rate_change(chat_id: int, user_id: int) -> None:
    trip = ensure_active_trip(user_id, chat_id)
    if not trip:
        return
    user_state[user_id] = {"stage": "set_rate", "data": {"trip_id": trip.id}}
    bot.send_message(
        chat_id,
        f"Сейчас: 1 {trip.dest_currency} = {quantize_amount(trip.rate, '0.0001')} {trip.home_currency}\n"
        "Введи новый курс:",
    )


def parse_number(text: str) -> Optional[Decimal]:
    cleaned = text.replace(",", ".").strip()
    try:
        return quantize_amount(cleaned)
    except Exception:
        return None


@bot.message_handler(func=lambda m: user_state.get(m.from_user.id, {}).get("stage") in {
    "country_from", "country_to", "manual_home_currency", "manual_dest_currency", "rate_confirm", "manual_rate", "initial_amount", "set_rate"
})
def handle_flow(message: types.Message) -> None:
    state = user_state.get(message.from_user.id)
    stage = state.get("stage") if state else None
    data = state.get("data", {})
    if stage == "country_from":
        country_from = message.text.strip()
        data["country_from"] = country_from
        home_currency = get_currency_for_country(country_from)
        if home_currency:
            data["home_currency"] = home_currency
            state["stage"] = "country_to"
            bot.send_message(message.chat.id, f"Валюта отправления: {home_currency}\n\nСтрана назначения:")
        else:
            state["stage"] = "manual_home_currency"
            bot.send_message(message.chat.id, "Не нашёл валюту для этой страны. Введи код ISO (например USD):")
    elif stage == "manual_home_currency":
        code = message.text.strip().upper()
        if not currency_supported(code):
            bot.send_message(message.chat.id, "Не нашёл такую валюту. Введи корректный код ISO.")
            return
        data["home_currency"] = code
        state["stage"] = "country_to"
        bot.send_message(message.chat.id, "Страна назначения:")
    elif stage == "country_to":
        country_to = message.text.strip()
        data["country_to"] = country_to
        dest_currency = get_currency_for_country(country_to)
        if dest_currency:
            data["dest_currency"] = dest_currency
            rate = get_rate(dest_currency, data["home_currency"])
            if rate is None:
                bot.send_message(message.chat.id, "Не удалось получить курс. Введи его вручную.")
                state["stage"] = "manual_rate"
                return
            data["rate"] = rate
            state["stage"] = "rate_confirm"
            kb = types.InlineKeyboardMarkup()
            kb.add(
                types.InlineKeyboardButton("✅ Да", callback_data="rate_ok"),
                types.InlineKeyboardButton("❌ Нет", callback_data="rate_manual"),
            )
            bot.send_message(
                message.chat.id,
                f"Валюта назначения: {dest_currency}\n\nКурс: 1 {dest_currency} = {rate} {data['home_currency']}. Подходит?",
                reply_markup=kb,
            )
        else:
            state["stage"] = "manual_dest_currency"
            bot.send_message(message.chat.id, "Не нашёл валюту для этой страны. Введи код ISO (например THB):")
    elif stage == "manual_dest_currency":
        code = message.text.strip().upper()
        if not currency_supported(code):
            bot.send_message(message.chat.id, "Не нашёл такую валюту. Введи корректный код ISO.")
            return
        data["dest_currency"] = code
        rate = get_rate(code, data["home_currency"])
        if rate is None:
            bot.send_message(message.chat.id, "Не удалось получить курс. Введи его вручную.")
            state["stage"] = "manual_rate"
            return
        data["rate"] = rate
        state["stage"] = "rate_confirm"
        kb = types.InlineKeyboardMarkup()
        kb.add(
            types.InlineKeyboardButton("✅ Да", callback_data="rate_ok"),
            types.InlineKeyboardButton("❌ Нет", callback_data="rate_manual"),
        )
        bot.send_message(
            message.chat.id,
            f"Курс: 1 {code} = {rate} {data['home_currency']}. Подходит?",
            reply_markup=kb,
        )
    elif stage == "manual_rate":
        rate = parse_number(message.text)
        if rate is None or rate <= 0:
            bot.send_message(message.chat.id, "Нужен положительный курс числом.")
            return
        data["rate"] = rate
        data["manual_rate"] = True
        state["stage"] = "initial_amount"
        bot.send_message(message.chat.id, "Введи стартовую сумму в домашней валюте:")
    elif stage == "initial_amount":
        amount = parse_number(message.text)
        if amount is None or amount <= 0:
            bot.send_message(message.chat.id, "Нужно число больше нуля.")
            return
        rate = data.get("rate")
        home_currency = data["home_currency"]
        dest_currency = data["dest_currency"]
        manual_rate = data.get("manual_rate", False)
        dest_amount = (
            quantize_amount(amount / rate) if manual_rate else convert_amount(amount, home_currency, dest_currency)
        )
        if dest_amount is None:
            bot.send_message(message.chat.id, "Не вышло конвертировать. Попробуй ещё раз.")
            return
        title = f"{data['country_to']}"
        trip_id = db.create_trip(
            user_id=message.from_user.id,
            title=title,
            country_from=data["country_from"],
            country_to=data["country_to"],
            home_currency=home_currency,
            dest_currency=dest_currency,
            rate=rate,
            start_home=amount,
            start_dest=dest_amount,
            manual_rate=manual_rate,
        )
        db.set_active_trip(message.from_user.id, trip_id)
        user_state.pop(message.from_user.id, None)
        trip = db.get_trip(trip_id)
        bot.send_message(
            message.chat.id,
            f"Создано путешествие «{trip.title}».\n"
            f"Старт: {fmt_money(Decimal(trip.balance_home), trip.home_currency)} = "
            f"{fmt_money(Decimal(trip.balance_dest), trip.dest_currency)}",
            reply_markup=main_menu(),
        )
    elif stage == "set_rate":
        rate = parse_number(message.text)
        trip_id = data.get("trip_id")
        if rate is None or rate <= 0 or not trip_id:
            bot.send_message(message.chat.id, "Нужен курс числом больше нуля.")
            return
        db.update_rate(trip_id, rate, True)
        user_state.pop(message.from_user.id, None)
        trip = db.get_trip(trip_id)
        bot.send_message(
            message.chat.id,
            f"Курс обновлён: 1 {trip.dest_currency} = {quantize_amount(trip.rate, '0.0001')} {trip.home_currency}",
            reply_markup=main_menu(),
        )


@bot.message_handler(func=lambda m: True)
def handle_expense_or_text(message: types.Message) -> None:
    # если идёт сценарий — не обрабатываем здесь
    if message.from_user.id in user_state:
        return
    amount = parse_number(message.text)
    if amount is None:
        bot.send_message(message.chat.id, "Если хочешь записать расход, пришли сумму числом.", reply_markup=main_menu())
        return
    trip = ensure_active_trip(message.from_user.id, message.chat.id)
    if not trip:
        return
    amount_home = quantize_amount(amount * Decimal(str(trip.rate)))
    pending_expenses[message.from_user.id] = {
        "trip_id": trip.id,
        "amount_dest": amount,
        "amount_home": amount_home,
    }
    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton("✅ Да", callback_data="expense_yes"),
        types.InlineKeyboardButton("❌ Нет", callback_data="expense_no"),
    )
    bot.send_message(
        message.chat.id,
        f"{fmt_money(amount, trip.dest_currency)} = {fmt_money(amount_home, trip.home_currency)}\nУчесть как расход?",
        reply_markup=kb,
    )


def run() -> None:
    bot.infinity_polling(skip_pending=True, timeout=20)


if __name__ == "__main__":
    run()
