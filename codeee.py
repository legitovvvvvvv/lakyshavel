import asyncio
import os
import random
import sqlite3
from typing import List

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

# ====================================================================
# НАСТРОЙКИ (УКАЖИ ТОКЕН И ID ОБОИХ АДМИНОВ)
# ====================================================================
BOT_TOKEN = "8638853460:AAFKLrW7LhlTMCAPpArQpjBcjHJ1Ek4ROaU"

# ДВА АДМИНА: первый - твой ID, второй - ID партнера/заказчика
ADMIN_IDS: List[int] = [7571098290, 0]  # Замени 0 на Telegram ID второго админа

WEBAPP_URL = "http://127.0.0.1:8000"  # На сервере укажешь публичную https:// ссылку

app = FastAPI()
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# ====================================================================
# БАЗА ДАННЫХ
# ====================================================================
def init_db():
    conn = sqlite3.connect("game.db")
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        coins REAL DEFAULT 100.0,
        stars INTEGER DEFAULT 0,
        ton REAL DEFAULT 0.0,
        shovel_level INTEGER DEFAULT 1
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS deposits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        username TEXT,
        amount REAL,
        currency TEXT,
        status TEXT DEFAULT 'success',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        username TEXT,
        amount REAL,
        currency TEXT,
        wallet TEXT,
        status TEXT DEFAULT 'pending'
    )
    """)
    conn.commit()
    conn.close()

init_db()

# ====================================================================
# PYDANTIC МОДЕЛИ
# ====================================================================
class DigRequest(BaseModel):
    user_id: int
    bet: float

class DepositRequest(BaseModel):
    user_id: int
    username: str
    amount: float
    currency: str  # "STARS" или "TON"

class WithdrawRequest(BaseModel):
    user_id: int
    username: str
    amount: float
    currency: str
    wallet: str

# ====================================================================
# УВЕДОМЛЕНИЕ ДЛЯ ОБОИХ АДМИНОВ
# ====================================================================
async def notify_admins(text: str, reply_markup=None):
    for admin_id in ADMIN_IDS:
        if admin_id and admin_id != 0:
            try:
                await bot.send_message(admin_id, text, parse_mode="Markdown", reply_markup=reply_markup)
            except Exception as e:
                print(f"Ошибка отправки админу {admin_id}: {e}")

# ====================================================================
# API ДЛЯ GAME MINI APP
# ====================================================================
@app.get("/", response_class=HTMLResponse)
async def get_index():
    if os.path.exists("index.html"):
        with open("index.html", "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>index.html не найден</h1>")

@app.get("/api/user/{user_id}")
async def get_user_data(user_id: int, username: str = "Игрок"):
    conn = sqlite3.connect("game.db")
    cur = conn.cursor()
    cur.execute("SELECT coins, stars, ton, shovel_level FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    
    if not row:
        cur.execute("INSERT INTO users (user_id, username, coins) VALUES (?, ?, 100.0)", (user_id, username))
        conn.commit()
        coins, stars, ton, shovel_level = 100.0, 0, 0.0, 1
    else:
        coins, stars, ton, shovel_level = row

    conn.close()
    return {
        "user_id": user_id,
        "coins": coins,
        "stars": stars,
        "ton": ton,
        "shovel_level": shovel_level
    }

@app.post("/api/dig")
async def process_dig(req: DigRequest):
    conn = sqlite3.connect("game.db")
    cur = conn.cursor()
    cur.execute("SELECT coins FROM users WHERE user_id = ?", (req.user_id,))
    row = cur.fetchone()
    
    if not row or row[0] < req.bet:
        conn.close()
        raise HTTPException(status_code=400, detail="Недостаточно монет для раскопки!")

    # ГЕНЕРАТОР ШАНСОВ (RNG - Максимум x50)
    rand = random.random() * 100

    if rand < 60.0:
        mult = 0.0       # 60% шанс — ПУСТО (Проигрыш)
    elif rand < 82.0:
        mult = 1.2       # 22% шанс — x1.2
    elif rand < 92.0:
        mult = 2.0       # 10% шанс — x2
    elif rand < 97.0:
        mult = 5.0       # 5% шанс — x5
    elif rand < 99.3:
        mult = 10.0      # 2.3% шанс — x10
    elif rand < 99.9:
        mult = 20.0      # 0.6% шанс — x20
    else:
        mult = 50.0      # 0.1% шанс — МАКСИМУМ x50 (1 из 1000)

    win_amount = req.bet * mult
    new_balance = row[0] - req.bet + win_amount

    cur.execute("UPDATE users SET coins = ? WHERE user_id = ?", (new_balance, req.user_id))
    conn.commit()
    conn.close()

    return {
        "multiplier": mult,
        "win_amount": win_amount,
        "new_balance": new_balance
    }

@app.post("/api/deposit")
async def process_deposit(req: DepositRequest):
    conn = sqlite3.connect("game.db")
    cur = conn.cursor()
    
    rate = 100 if req.currency == "STARS" else 1000
    added_coins = req.amount * rate

    cur.execute("UPDATE users SET coins = coins + ? WHERE user_id = ?", (added_coins, req.user_id))
    cur.execute("INSERT INTO deposits (user_id, username, amount, currency) VALUES (?, ?, ?, ?)",
                (req.user_id, req.username, req.amount, req.currency))
    conn.commit()
    conn.close()

    msg = (
        f"💳 **НОВОЕ ПОПОЛНЕНИЕ!**\n\n"
        f"👤 Игрок: @{req.username} (ID: `{req.user_id}`)\n"
        f"💰 Сумма: **{req.amount} {req.currency}**\n"
        f"🪙 Зачислено: **+{added_coins:.0f} Монет**"
    )
    asyncio.create_task(notify_admins(msg))

    return {"status": "ok", "added_coins": added_coins}

@app.post("/api/withdraw")
async def process_withdraw(req: WithdrawRequest):
    conn = sqlite3.connect("game.db")
    cur = conn.cursor()
    cur.execute("SELECT coins FROM users WHERE user_id = ?", (req.user_id,))
    row = cur.fetchone()

    coins_needed = req.amount * (100 if req.currency == "STARS" else 1000)

    if not row or row[0] < coins_needed:
        conn.close()
        raise HTTPException(status_code=400, detail="Недостаточно монет для вывода!")

    cur.execute("UPDATE users SET coins = coins - ? WHERE user_id = ?", (coins_needed, req.user_id))
    cur.execute("INSERT INTO withdrawals (user_id, username, amount, currency, wallet) VALUES (?, ?, ?, ?, ?)",
                (req.user_id, req.username, req.amount, req.currency, req.wallet))
    withdraw_id = cur.lastrowid
    conn.commit()
    conn.close()

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Одобрить", callback_data=f"app_w_{withdraw_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"rej_w_{withdraw_id}")
        ]
    ])

    msg = (
        f"📤 **ЗАЯВКА НА ВЫВОД #{withdraw_id}**\n\n"
        f"👤 Игрок: @{req.username} (ID: `{req.user_id}`)\n"
        f"💵 Запрошено: **{req.amount} {req.currency}**\n"
        f"💳 Кошелек: `{req.wallet}`"
    )
    asyncio.create_task(notify_admins(msg, reply_markup=kb))

    return {"status": "pending", "withdraw_id": withdraw_id}

# ====================================================================
# АДМИН ХЕНДЛЕРЫ ВЫВОДА
# ====================================================================
@dp.callback_query(F.data.startswith("app_w_"))
async def approve_withdraw_callback(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        return await call.answer("У вас нет прав!", show_alert=True)

    w_id = int(call.data.split("_")[2])
    conn = sqlite3.connect("game.db")
    cur = conn.cursor()
    cur.execute("SELECT user_id, amount, currency, wallet, status FROM withdrawals WHERE id = ?", (w_id,))
    row = cur.fetchone()

    if not row or row[4] != "pending":
        conn.close()
        return await call.answer("Заявка уже обработана!", show_alert=True)

    cur.execute("UPDATE withdrawals SET status = 'approved' WHERE id = ?", (w_id,))
    conn.commit()
    conn.close()

    await call.message.edit_text(f"{call.message.text}\n\n✅ **ОДОБРЕНО АДМИНОМ @{call.from_user.username}**", parse_mode="Markdown")
    try:
        await bot.send_message(row[0], f"🎉 Ваши **{row[1]} {row[2]}** выведены на реквизиты: `{row[3]}`!", parse_mode="Markdown")
    except:
        pass
    await call.answer("Вывод одобрен!")

@dp.callback_query(F.data.startswith("rej_w_"))
async def reject_withdraw_callback(call: types.CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        return await call.answer("У вас нет прав!", show_alert=True)

    w_id = int(call.data.split("_")[2])
    conn = sqlite3.connect("game.db")
    cur = conn.cursor()
    cur.execute("SELECT user_id, amount, currency, status FROM withdrawals WHERE id = ?", (w_id,))
    row = cur.fetchone()

    if not row or row[3] != "pending":
        conn.close()
        return await call.answer("Заявка уже обработана!", show_alert=True)

    coins_return = row[1] * (100 if row[2] == "STARS" else 1000)
    cur.execute("UPDATE users SET coins = coins + ? WHERE user_id = ?", (coins_return, row[0]))
    cur.execute("UPDATE withdrawals SET status = 'rejected' WHERE id = ?", (w_id,))
    conn.commit()
    conn.close()

    await call.message.edit_text(f"{call.message.text}\n\n❌ **ОТКЛОНЕНО АДМИНОМ @{call.from_user.username}**", parse_mode="Markdown")
    try:
        await bot.send_message(row[0], f"❌ Заявка на вывод **{row[1]} {row[2]}** отклонена. Монеты возвращены.", parse_mode="Markdown")
    except:
        pass
    await call.answer("Вывод отклонён!")

# ====================================================================
# ТЕЛЕГРАМ БОТ СТАРТ
# ====================================================================
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Играть в Домики (Mini App)", web_app=WebAppInfo(url=WEBAPP_URL))]
    ])
    await message.answer(
        f"🏰 **Привет, {message.from_user.first_name}!**\n\n"
        f"Добро пожаловать в игру **Домики & Сокровища**!\n"
        f"Раскапывай домики, выбивай иксы **до x50** и выводи криптовалюту **TON / Stars**!",
        reply_markup=kb,
        parse_mode="Markdown"
    )

async def run_bot():
    print("🚀 Бот игры запущен...")
    await dp.start_polling(bot)

@app.on_event("startup")
async def on_startup():
    asyncio.create_task(run_bot())

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
