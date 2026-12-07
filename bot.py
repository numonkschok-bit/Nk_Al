import os, json, threading 
import requests
import telebot
from flask import Flask
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

TOKEN = os.environ.get("TOKEN")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0"))
PORT = int(os.environ.get("PORT", 10000))

bot = telebot.TeleBot(TOKEN)
app = Flask(__name__)

# --- PORT UCHUN FLASK ---
@app.route('/')
def home():
    return "Bot ishlayapti! ✅"

def run_flask():
    app.run(host="0.0.0.0", port=PORT)

# --- BAZA ---
def load_data():
    try:
        with open("data.json", "r") as f:
            return json.load(f)
    except:
        return {"users": [], "channel": ""}

def save_data(d):
    with open("data.json", "w") as f:
        json.dump(d, f)

data = load_data()

# --- AI MIYA ---
 
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")


# --- HAQIQIY AI MIYA - GEMINI ---
    def ai_javob(savol):
    if not GEMINI_API_KEY:
        return "AI kalit topilmadi! Render'ga GEMINI_API_KEY qo'yilmagan!"
    for urinish in range(3):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"
            data_json = {"contents": [{"parts": [{"text": savol}]}]}
            r = requests.post(url, json=data_json, timeout=30)
            res = r.json()
            if "candidates" not in res:
                # Agar Google band bo'lsa, 5 sekund kutib yana urinadi
                if res.get("error", {}).get("code") == 503:
                    import time
                    time.sleep(5)
                    continue
                return f"Gemini blokladi: {res}"
            return res["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            print("AI xato:", e)
            import time
            time.sleep(5)
            continue
    return "Google hozir juda band, 1 daqiqadan keyin yana yozing!"

# --- MAJBURIY OBUNA ---
def check_sub(uid):
    if not data["channel"]:
        return True
    try:
        m = bot.get_chat_member(data["channel"], uid)
        return m.status in ["member", "administrator", "creator"]
    except:
        return False

# --- START ---
@bot.message_handler(commands=['start'])
def start(m):
    uid = m.from_user.id
    if uid not in data["users"]:
        data["users"].append(uid)
        save_data(data)

    if not check_sub(uid):
        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton("📢 Kanalga obuna bo'lish", url=f"https://t.me/{data['channel'].replace('@','')}"))
        kb.add(InlineKeyboardButton("✅ Tekshirish", callback_data="check"))
        bot.send_message(m.chat.id, "Botni ishlatish uchun avval kanalga obuna bo'l, Aka! 👇", reply_markup=kb)
        return
    bot.send_message(m.chat.id, "Salom! 👋 Menga luboy savol ber, men AI man 🤖")

@bot.callback_query_handler(func=lambda c: c.data == "check")
def check_btn(c):
    if check_sub(c.from_user.id):
        bot.send_message(c.message.chat.id, "Rahmat! Endi yozaver ✅")
    else:
        bot.answer_callback_query(c.id, "Hali obuna bo'lmading! ❌")

# --- ADMIN KOMANDALARI ---
@bot.message_handler(commands=['kanal'])
def set_channel(m):
    if m.from_user.id != ADMIN_ID:
        return
    arg = m.text.replace('/kanal', '').strip()
    data["channel"] = "" if arg == "off" else arg
    save_data(data)
    bot.reply_to(m, f"Bo'ldi ✅ Kanal: {arg if arg else 'O‘chirildi'}")

@bot.message_handler(commands=['xabar'])
def broadcast(m):
    if m.from_user.id != ADMIN_ID:
        return
    text = m.text.replace('/xabar', '').strip()
    if not text:
        return
    count = 0
    for uid in data["users"]:
        try:
            bot.send_message(uid, text)
            count += 1
        except:
            pass
    bot.reply_to(m, f"✅ {count} ta odamga yuborildi!")

# --- HAMMA XABARLAR ---
@bot.message_handler(func=lambda m: True)
def hamma(m):
    if m.text == "/admin":
        if m.from_user.id == ADMIN_ID:
            kb = InlineKeyboardMarkup()
            kb.add(InlineKeyboardButton("👥 Qancha odam bor", callback_data="stat"))
            kb.add(InlineKeyboardButton("📢 Hammaga xabar", callback_data="send"))
            kb.add(InlineKeyboardButton("🔒 Majburiy obuna", callback_data="channel"))
            bot.send_message(m.chat.id, "👑 ADMIN PANEL, BOSS!", reply_markup=kb)
        else:
            bot.reply_to(m, "Sen admin emassan 😅")
        return

    if m.text.startswith('/kanal') or m.text.startswith('/xabar') or m.text.startswith('/start'):
        return

    if not check_sub(m.from_user.id):
        bot.reply_to(m, "Avval kanalga obuna bo'l, keyin yoz! 👆")
        return

    bot.reply_to(m, ai_javob(m.text))

# --- ADMIN PANEL KNOPKALARI ---
@bot.callback_query_handler(func=lambda c: c.data in ["stat", "send", "channel"])
def admin_btn(c):
    if c.from_user.id != ADMIN_ID:
        return
    if c.data == "stat":
        bot.send_message(c.message.chat.id, f"📊 STATISTIKA:\n\n👥 Jami odamlar: {len(data['users'])}\n📢 Majburiy kanal: {data['channel'] or 'Yo‘q'}")
    elif c.data == "send":
        bot.send_message(c.message.chat.id, "Hammaga yuborish uchun yoz:\n/xabar Salom hammaga!")
    elif c.data == "channel":
        bot.send_message(c.message.chat.id, "Qo'shish: /kanal @kanal_nomi\nO'chirish: /kanal off")

# --- ISHGA TUSHIRISH: PORT + POLLING ---
if __name__ == "__main__":
    # Flask'ni alohida thread'da yurgizamiz - port ochiq turadi
    threading.Thread(target=run_flask, daemon=True).start()
    print(f"Port {PORT} da Flask ishlayapti...")
    print("Bot polling bilan ishga tushdi...")
    bot.remove_webhook()
    bot.infinity_polling(skip_pending=True)
