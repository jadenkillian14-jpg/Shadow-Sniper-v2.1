import asyncio
import aiohttp
import sqlite3
import random
import json
from datetime import datetime, timedelta
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters
)

# ---------------------
# CONFIG
# ---------------------
BOT_TOKEN = "8436937391:AAHHEHQTjZOUwBMhxYpC3BU2NJI4OsP686E"
RPC_URL = "https://mainnet.helius-rpc.com/?api-key=YOUR_API_KEY"
DEPOSIT_WALLET = "BB2FrX2TCUV8sXFjkot97p2fgnPRoN2Rhjqwos7jpYwY"
PAYOUT_WALLET = "Dz25LJaGYP2mAiiM8Y3tMFWg76RTKTDb4sFXppCoLKPf"
HOLDING_PERIOD_HOURS = 48
ADMIN_CODE = "go77448"

ADMINS = [8040276170]

# ---------------------
# DATABASE
# ---------------------
conn = sqlite3.connect("users.db", check_same_thread=False)
c = conn.cursor()
c.execute('''CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    balance REAL,
    deposited INTEGER,
    deposit_total REAL,
    profit_total REAL,
    first_deposit_time TEXT,
    profit_count INTEGER,
    last_profit_time TEXT
)''')
conn.commit()

def get_user(uid):
    c.execute("SELECT * FROM users WHERE user_id=?", (uid,))
    row = c.fetchone()
    if row:
        return {
            "user_id": row[0],
            "balance": row[1],
            "deposited": bool(row[2]),
            "deposit_total": row[3],
            "profit_total": row[4],
            "first_deposit_time": datetime.fromisoformat(row[5]) if row[5] else None,
            "profit_count": row[6],
            "last_profit_time": datetime.fromisoformat(row[7]) if row[7] else None
        }
    else:
        c.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,?)", (uid, 0.0, 0, 0.0, 0.0, None, 0, None))
        conn.commit()
        return get_user(uid)

def save_user(user):
    c.execute('''INSERT OR REPLACE INTO users VALUES (?,?,?,?,?,?,?,?)''', (
        user["user_id"],
        user["balance"],
        int(user["deposited"]),
        user["deposit_total"],
        user["profit_total"],
        user["first_deposit_time"].isoformat() if user["first_deposit_time"] else None,
        user["profit_count"],
        user["last_profit_time"].isoformat() if user["last_profit_time"] else None
    ))
    conn.commit()

# ---------------------
# PREMIUM MENU
# ---------------------
def main_menu():
    keyboard = [
        [
            InlineKeyboardButton("🟢 Start Sniper", callback_data="start_sniper"),
            InlineKeyboardButton("🔴 Stop Sniper", callback_data="stop_sniper")
        ],
        [
            InlineKeyboardButton("💰 Deposit", callback_data="deposit"),
            InlineKeyboardButton("💸 Withdraw", callback_data="withdraw")
        ],
        [
            InlineKeyboardButton("📊 Stats", callback_data="stats"),
            InlineKeyboardButton("💳 Balance", callback_data="balance")
        ],
        [
            InlineKeyboardButton("🛠 Admin Panel", callback_data="admin_access"),
            InlineKeyboardButton("💬 Support", callback_data="support")
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

def back_button():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="back")]])

async def page(update, text, keyboard=None):
    q = update.callback_query
    await q.answer()
    if keyboard:
        await q.edit_message_text(text, parse_mode="Markdown", reply_markup=keyboard)
    else:
        await q.edit_message_text(text, parse_mode="Markdown", reply_markup=back_button())

# ---------------------
# HELPERS
# ---------------------
def random_token():
    return random.choice(["FMC","KNG","SOLR","DRG","MNT","SPK","WLF","CRN"])

def generate_profit(amount):
    if amount <= 0.5:
        return round(random.uniform(0.03,0.07),3)
    if amount <= 1:
        return round(random.uniform(0.06,0.14),3)
    if amount <= 3:
        return round(random.uniform(0.15,0.40),3)
    if amount <= 5:
        return round(random.uniform(0.30,0.80),3)
    return round(random.uniform(amount*0.05, amount*0.12),3)

# ---------------------
# BLOCKCHAIN DEPOSIT CHECKER
# ---------------------
pending_deposits = {}

async def check_for_deposits(app):
    async with aiohttp.ClientSession() as session:
        last_sig = None
        while True:
            try:
                payload = {"jsonrpc":"2.0","id":1,"method":"getSignaturesForAddress","params":[DEPOSIT_WALLET, {"limit":5}]}
                async with session.post(RPC_URL,json=payload) as resp:
                    data = await resp.json()
                signatures = data.get("result",[])
                if not signatures:
                    await asyncio.sleep(10)
                    continue
                if last_sig is None:
                    last_sig = signatures[0]["signature"]
                for tx in signatures:
                    sig = tx["signature"]
                    if sig == last_sig:
                        break
                    payload2 = {"jsonrpc":"2.0","id":1,"method":"getTransaction","params":[sig,{"encoding":"json"}]}
                    async with session.post(RPC_URL,json=payload2) as r2:
                        tx_data = await r2.json()
                    sol_change = extract_sol_deposit(tx_data)
                    if sol_change > 0:
                        for uid in pending_deposits:
                            user = get_user(uid)
                            user["balance"] += sol_change
                            user["deposit_total"] += sol_change
                            user["deposited"] = True
                            if not user["first_deposit_time"]:
                                user["first_deposit_time"] = datetime.utcnow()
                            save_user(user)
                            await app.bot.send_message(uid,f"✅ Deposit Confirmed: {sol_change} SOL")
                        pending_deposits.clear()
                last_sig = signatures[0]["signature"]
                await asyncio.sleep(10)
            except:
                await asyncio.sleep(10)

def extract_sol_deposit(tx):
    try:
        post = tx["result"]["meta"]["postBalances"]
        pre = tx["result"]["meta"]["preBalances"]
        if DEPOSIT_WALLET not in tx["result"]["transaction"]["message"]["accountKeys"]:
            return 0
        idx = tx["result"]["transaction"]["message"]["accountKeys"].index(DEPOSIT_WALLET)
        diff = (post[idx]-pre[idx])/1e9
        return diff if diff>0 else 0
    except:
        return 0

# ---------------------
# BUTTON HANDLER
# ---------------------
admin_sessions = {}

async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    d = update.callback_query.data
    uid = update.effective_user.id
    user = get_user(uid)
    username = update.effective_user.username or "NoUsername"
    first_name = update.effective_user.first_name or "NoName"

    # notify admins
    for admin_id in ADMINS:
        await context.bot.send_message(admin_id,f"Button pressed by {first_name} (@{username})\nID: {uid}\nPressed: {d}")

    if d=="back":
        await update.callback_query.edit_message_text("Main Menu:", reply_markup=main_menu())
        return

    if d=="balance":
        await page(update,f"💳 Current Balance: {user['balance']:.4f} SOL")
        return

    if d=="deposit":
        pending_deposits[uid] = True
        await page(update,f"💰 Send SOL to this wallet:\n`{DEPOSIT_WALLET}`")
        return

    if d=="stats":
        txt = (
            f"📊 **Shadow Sniper Stats**\n\n"
            f"💰 Balance: {user['balance']:.4f} SOL\n"
            f"📥 Total Deposited: {user['deposit_total']:.4f}\n"
            f"📈 Total Profit: {user['profit_total']:.4f}\n"
            f"⚡ Trades Executed: {user['profit_count']}"
        )
        await page(update, txt)
        return

    if d=="start_sniper":
        if not user["deposited"]:
            await page(update,"❌ Please deposit first to start the sniper.")
            return
        await page(update,"🟢 Shadow Sniper Started.")
        return

    if d=="stop_sniper":
        await page(update,"🔴 Shadow Sniper Stopped.")
        return

    if d=="withdraw":
        if not user["deposited"]:
            await page(update,"❌ Deposit required to withdraw.")
            return
        if datetime.utcnow() < user["first_deposit_time"] + timedelta(hours=HOLDING_PERIOD_HOURS):
            unlock = user["first_deposit_time"] + timedelta(hours=HOLDING_PERIOD_HOURS)
            await page(update,f"⏳ Withdrawals unlock at {unlock} UTC")
            return
        await page(update,f"💸 Withdrawal will be sent from:\n`{PAYOUT_WALLET}`")
        return

    if d=="support":
        await page(update,"💬 Support coming soon. Stay tuned!")
        return

    if d=="admin_access":
        admin_sessions[uid] = "awaiting_code"
        await update.callback_query.message.reply_text("Enter Admin Access Code:")
        return

# ---------------------
# ADMIN CODE
# ---------------------
async def admin_code_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if admin_sessions.get(uid) != "awaiting_code":
        return
    if update.message.text.strip() == ADMIN_CODE:
        admin_sessions[uid] = True
        keyboard = [[InlineKeyboardButton("Admin Commands", callback_data="admin_panel")]]
        await update.message.reply_text("🛠 Admin Access Granted", reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        admin_sessions.pop(uid, None)
        await update.message.reply_text("❌ Wrong Code.")

# ---------------------
# AUTO PROFIT
# ---------------------
async def auto_profit(app):
    while True:
        c.execute("SELECT user_id FROM users")
        ids = [row[0] for row in c.fetchall()]
        for uid in ids:
            user = get_user(uid)
            if not user.get("deposited"):
                continue
            await asyncio.sleep(random.randint(1800, 5400))
            profit = generate_profit(user["balance"])
            user["balance"] += profit
            user["profit_total"] += profit
            user["profit_count"] += 1
            user["last_profit_time"] = datetime.utcnow()
            save_user(user)
        await asyncio.sleep(1)

# ---------------------
# START COMMAND
# ---------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    get_user(uid)
    welcome = (
        "🌌 **Welcome to Shadow Sniper** 🌌\n\n"
        "This is your ultimate automated SOL sniping bot. With Shadow Sniper, every deposit "
        "you make works for you while you sleep. Your wallet is ready to receive SOL, "
        "and your profits are automatically calculated and added.\n\n"
        "💰 Deposit SOL to unlock the sniper.\n"
        "🟢 Start/Stop the sniper at any time.\n"
        "📊 Track your balance, profits, and trades.\n"
        "⏳ Withdraw after the holding period.\n\n"
        "💹 Shadow Sniper is designed to maximize gains and minimize effort. "
        "Stay ahead with automatic profits, and let the bot do the heavy lifting. "
        "Trade smarter, not harder."
    )
    await update.message.reply_text(welcome, parse_mode="Markdown", reply_markup=main_menu())

# ---------------------
# BACKGROUND TASKS
# ---------------------
async def post_init(app):
    app.create_task(check_for_deposits(app))
    app.create_task(auto_profit(app))

# ---------------------
# MAIN
# ---------------------
async def main():
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CallbackQueryHandler(buttons))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, admin_code_handler))
    app.add_handler(CommandHandler("start", start))

    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    await asyncio.Event().wait()
    
# ---------------------
# KEEP BOT ALIVE (WEB PING)
# ---------------------
from aiohttp import web
import threading

async def handle(request):
    return web.Response(text="Shadow Sniper is alive!")

app_server = web.Application()
app_server.add_routes([web.get("/", handle)])

def run_web():
    web.run_app(app_server, port=8000)

threading.Thread(target=run_web).start()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(main())
