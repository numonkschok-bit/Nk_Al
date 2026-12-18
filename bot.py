import asyncio
import logging
import os
import sqlite3
import json
import urllib.parse
import base64
import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from dotenv import load_dotenv
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
AGNES_API_KEY = os.getenv("AGNES_API_KEY", "")
MAGIC_HOUR_API_KEY = os.getenv("MAGIC_HOUR_API_KEY", "")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "123456789").split(",") if x.strip().isdigit()}

conn = sqlite3.connect("ai_bot.db", check_same_thread=False)
cursor = conn.cursor()
cursor.execute("""CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, banned INTEGER DEFAULT 0)""")
cursor.execute("""CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)""")
conn.commit()

def get_setting(key, default=""):
    cursor.execute("SELECT value FROM settings WHERE key=?", (key,))
    r = cursor.fetchone()
    return r[0] if r else default

def set_setting(key, value):
    cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))
    conn.commit()

if not get_setting("force_sub"):
    set_setting("force_sub", "1")
if not get_setting("channels"):
    set_setting("channels", "[]")

def get_channels():
    try:
        return json.loads(get_setting("channels", "[]"))
    except:
        return []

def set_channels(ch):
    set_setting("channels", json.dumps(ch))

def ensure_user(user_id, username, full_name):
    cursor.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
    if not cursor.fetchone():
        cursor.execute("INSERT INTO users (user_id, username, full_name) VALUES (?,?,?)", (user_id, username, full_name))
        conn.commit()

def is_banned(user_id):
    cursor.execute("SELECT banned FROM users WHERE user_id=?", (user_id,))
    r = cursor.fetchone()
    return r and r[0]==1

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)

class GenStates(StatesGroup):
    waiting_image_prompt = State()
    waiting_video_prompt = State()

class AdminStates(StatesGroup):
    broadcast_text = State()
    ban_id = State()
    unban_id = State()
    add_channel = State()

def main_menu(is_admin=False):
    rows = [
        [KeyboardButton(text="🖼️ Rasm Yasash"), KeyboardButton(text="🎬 Video Yasash")],
        [KeyboardButton(text="ℹ️ Yordam")]
    ]
    if is_admin:
        rows.append([KeyboardButton(text="🛠 Admin panel")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def admin_kb():
    channels = get_channels()
    force = "✅ Yoqilgan" if get_setting("force_sub")=="1" else "❌ O'chirilgan"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📢 Majburiy obuna: {force}", callback_data="toggle_force")],
        [InlineKeyboardButton(text=f"➕ Kanal qo'shish ({len(channels)}/10)", callback_data="add_channel")],
        [InlineKeyboardButton(text="❌ Kanal o'chirish", callback_data="del_channel")],
        [InlineKeyboardButton(text="📊 Statistika", callback_data="admin_stats")],
        [InlineKeyboardButton(text="📣 Hammaga xabar", callback_data="admin_broadcast")],
        [InlineKeyboardButton(text="⛔ Ban", callback_data="admin_ban")],
        [InlineKeyboardButton(text="✅ Unban", callback_data="admin_unban")],
    ])

def admin_text():
    channels = get_channels()
    force = "✅ Yoqilgan" if get_setting("force_sub")=="1" else "❌ O'chirilgan"
    text = f"🛠 <b>Admin Panel</b>\n\n📢 Obuna: {force}\n📢 Kanallar: {len(channels)}/10 ta\n\n"
    for i, ch in enumerate(channels, 1):
        text += f"{i}. {ch['username']}\n"
    cursor.execute("SELECT COUNT(*) FROM users")
    total = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM users WHERE banned=1")
    banned = cursor.fetchone()[0]
    text += f"\n👥 Userlar: {total}\n⛔ Ban: {banned}"
    return text

async def is_subscribed(user_id: int):
    if get_setting("force_sub") == "0":
        return True
    channels = get_channels()
    if not channels:
        return True
    for ch in channels:
        try:
            member = await bot.get_chat_member(ch["id"], user_id)
            if member.status not in ["member", "administrator", "creator"]:
                return False
        except:
            return False
    return True

async def get_not_subscribed(user_id: int):
    not_sub = []
    for ch in get_channels():
        try:
            member = await bot.get_chat_member(ch["id"], user_id)
            if member.status not in ["member", "administrator", "creator"]:
                not_sub.append(ch)
        except:
            not_sub.append(ch)
    return not_sub

async def check_sub_or_show(message: Message):
    if await is_subscribed(message.from_user.id):
        return True
    not_sub = await get_not_subscribed(message.from_user.id)
    buttons = []
    for ch in not_sub:
        buttons.append([InlineKeyboardButton(text=f"📢 {ch['username']}", url=f"https://t.me/{ch['username'].replace('@','')}")])
    buttons.append([InlineKeyboardButton(text="✅ Tekshirish", callback_data="check_sub")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    await message.answer(f"⛔ <b>Botdan foydalanish uchun {len(not_sub)} ta kanalga obuna bo'ling!</b>\n\n1. Hammasiga obuna bo'ling\n2. ✅ Tekshirish ni bosing", parse_mode="HTML", reply_markup=kb)
    return False

async def ask_gemini(question: str):
    if not GEMINI_API_KEY:
        return "❌ GEMINI_API_KEY qo'yilmagan!"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"
    payload = {"contents": [{"parts": [{"text": f"Sen foydali yordamchisan. O'zbek tilida, qisqa va tushunarli javob ber. Savol: {question}"}]}]}
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload) as resp:
            if resp.status != 200:
                if resp.status == 429:
                    return "⏳ Limit tugadi! Kuniga 500 ta savol. Ertaga soat 10:00 da yangilanadi!"
                return f"❌ Xato: {resp.status}. Keyinroq urunib ko'r!"
            data = await resp.json()
            try:
                return data["candidates"][0]["content"]["parts"][0]["text"]
            except:
                return "❌ Javob olinmadi, qayta urunib ko'r!"

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    if is_banned(user_id):
        await message.answer("⛔ Siz bloklangansiz.")
        return
    ensure_user(user_id, message.from_user.username, message.from_user.full_name)
    if not await check_sub_or_show(message):
        return
    await message.answer(f"<b>Salom, {message.from_user.full_name}! 👋</b>\n\n🖼️ <b>Rasm Yasash</b> - rasm yasayman\n🎬 <b>Video Yasash</b> - 5 sekundlik video\n💬 <b>Xoxlagan narsangni yoz</b> - men javob beraman!\n\nQaysisini tanlaysan?", parse_mode="HTML", reply_markup=main_menu(user_id in ADMIN_IDS))

@router.callback_query(F.data == "check_sub")
async def check_sub(call: CallbackQuery, state: FSMContext):
    if await is_subscribed(call.from_user.id):
        await call.message.edit_text("✅ Obuna tasdiqlandi! Endi /start ni bosing!")
    else:
        await call.answer("❌ Hali ham obuna bo'lmadingiz! Hammasiga obuna bo'ling!", show_alert=True)

@router.message(F.text == "ℹ️ Yordam")
async def help_cmd(message: Message):
    await message.answer("🖼️ <b>Rasm</b> -> Rasm Yasash ni bos -> <i>A cute cat astronaut in space</i>\n\n🎬 <b>Video</b> -> Video Yasash ni bos -> <i>A cat dancing</i>\n\n💬 <b>Savol</b> -> To'g'ridan-to'g'ri yoz! Masalan: <i>O'zbekiston poytaxti qayer?</i>", parse_mode="HTML")

# --- RASM ---
@router.message(F.text == "🖼️ Rasm Yasash")
async def ask_image(message: Message, state: FSMContext):
    if is_banned(message.from_user.id): return
    if not await check_sub_or_show(message): return
    await state.set_state(GenStates.waiting_image_prompt)
    await message.answer("🖼️ Qanaqa rasm yasay? Yozib yubor:\n\nMasalan: <i>A cute cat astronaut in space</i>", parse_mode="HTML")

@router.message(GenStates.waiting_image_prompt)
async def make_image(message: Message, state: FSMContext):
    prompt = message.text.strip()
    await state.clear()
    wait = await message.answer("🎨 Rasm yasyapman... ⏳")
    try:
        try:
            headers = {"Authorization": f"Bearer {AGNES_API_KEY}", "Content-Type": "application/json"}
            async with aiohttp.ClientSession() as session:
                async with session.post("https://apihub.agnes-ai.com/v1/images/generations", headers=headers, json={"model": "agnes-image-2.5-flash", "prompt": prompt, "size": "1K", "ratio": "1:1"}, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    print("AGNES IMG STATUS:", resp.status, flush=True)
                    data = await resp.json()
                    print("AGNES IMG:", data, flush=True)
                    img_url = None
                    img_b64 = None
                    if isinstance(data, dict):
                        d = data.get("data")
                        if isinstance(d, list) and len(d) > 0:
                            img_url = d[0].get("url")
                            img_b64 = d[0].get("b64_json")
                        elif isinstance(d, dict):
                            img_url = d.get("url")
                            img_b64 = d.get("b64_json")
                        if not img_url:
                            img_url = data.get("url")
                    if img_b64:
                        img_data = base64.b64decode(img_b64)
                        await message.answer_photo(BufferedInputFile(img_data, filename="image.jpg"), caption=f"🖼️ <b>Tayyor!</b>\n\nPrompt: <i>{prompt}</i>", parse_mode="HTML")
                        await wait.delete()
                        return
                    if img_url:
                        async with session.get(img_url, timeout=aiohttp.ClientTimeout(total=30)) as r2:
                            img_data = await r2.read()
                            await message.answer_photo(BufferedInputFile(img_data, filename="image.jpg"), caption=f"🖼️ <b>Tayyor!</b>\n\nPrompt: <i>{prompt}</i>", parse_mode="HTML")
                            await wait.delete()
                            return
        except Exception as e:
            print("AGNES IMG FAIL:", e, flush=True)
        encoded = urllib.parse.quote(prompt)
        url2 = f"https://image.pollinations.ai/prompt/{encoded}?width=1024&height=1024&seed=42&nologo=true"
        async with aiohttp.ClientSession() as session:
            async with session.get(url2, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 200:
                    data2 = await resp.read()
                    if len(data2) > 10000:
                        await message.answer_photo(BufferedInputFile(data2, filename="image.jpg"), caption=f"🖼️ <b>Tayyor! (Pollinations)</b>\n\nPrompt: <i>{prompt}</i>", parse_mode="HTML")
                        await wait.delete()
                        return
        await wait.edit_text("❌ Rasm kelmadi! 1 minutdan keyin yana urun!")
    except Exception as e:
        await wait.edit_text(f"❌ Xato: {e}")

# --- VIDEO - AGNES + MAGIC HOUR ---
@router.message(F.text == "🎬 Video Yasash")
async def ask_video(message: Message, state: FSMContext):
    if is_banned(message.from_user.id): return
    if not await check_sub_or_show(message): return
    await state.set_state(GenStates.waiting_video_prompt)
    await message.answer("🎬 Qanaqa video yasay? Yozib yubor:\n\nMasalan: <i>A cat dancing</i>", parse_mode="HTML")

@router.message(GenStates.waiting_video_prompt)
async def make_video(message: Message, state: FSMContext):
    prompt = message.text.strip()
    await state.clear()
    wait = await message.answer("🎬 Video yasyapman... 1-2 minut kut... ⏳")
    async def safe_edit(text):
        try:
            await wait.edit_text(text)
        except:
            pass
    try:
        video_url = None
        async with aiohttp.ClientSession() as session:
            # 1-URUNISH: AGNES
            headers = {"Authorization": f"Bearer {AGNES_API_KEY}", "Content-Type": "application/json"}
            video_id = None
            video_model = None
            for model in ["agnes-video-2.5-flash", "agnes-video-v2.0"]:
                async with session.post("https://apihub.agnes-ai.com/v1/videos", headers=headers, json={"model": model, "prompt": prompt, "mode": "text", "size": "720P", "seconds": "5", "aspect_ratio": "16:9", "n": 1}, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    data = await resp.json()
                    print(f"VIDEO {model}:", data, flush=True)
                    if isinstance(data, dict) and data.get("code") != "video_queue_full":
                        video_id = data.get("video_id") or data.get("id") or data.get("task_id")
                        d = data.get("data")
                        if not video_id and isinstance(d, dict):
                            video_id = d.get("video_id") or d.get("id")
                        if video_id:
                            video_model = model
                            break
                if video_id:
                    break
            if video_id:
                for i in range(30):
                    await asyncio.sleep(5)
                    async with session.get(f"https://apihub.agnes-ai.com/v1/agnesapi?video_id={video_id}&model_name={video_model}", headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as r2:
                        d2 = await r2.json()
                        status = d2.get("status")
                        vurl = d2.get("video_url") or d2.get("url")
                        dd = d2.get("data")
                        if isinstance(dd, dict):
                            if not status:
                                status = dd.get("status")
                            if not vurl:
                                vurl = dd.get("video_url") or dd.get("url")
                        if status in ("completed", "success", "succeeded") and vurl:
                            video_url = vurl
                            break
                        if status in ("failed", "error"):
                            break
            # 2-URUNISH: MAGIC HOUR
            if not video_url and MAGIC_HOUR_API_KEY:
                await safe_edit("⏳ Agnes to'la! Magic Hour dan urunaman... ⏳")
                mh_headers = {"Authorization": f"Bearer {MAGIC_HOUR_API_KEY}", "Content-Type": "application/json"}
                async with session.post("https://api.magichour.ai/v1/text-to-video", headers=mh_headers, json={"end_seconds": 5, "style": {"prompt": prompt}, "aspect_ratio": "16:9", "model": "ltx-2.5", "resolution": "480p", "name": "Telegram Video"}, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    mh_data = await resp.json()
                    print("MAGIC HOUR:", mh_data, flush=True)
                    proj_id = mh_data.get("id")
                    if proj_id:
                        for i in range(30):
                            await asyncio.sleep(10)
                            async with session.get(f"https://api.magichour.ai/v1/video-projects/{proj_id}", headers=mh_headers, timeout=aiohttp.ClientTimeout(total=30)) as r2:
                                d2 = await r2.json()
                                print("MH STATUS:", d2.get("status"), flush=True)
                                if d2.get("status") == "complete":
                                    dl = d2.get("downloads") or []
                                    if dl:
                                        video_url = dl[0].get("url") if isinstance(dl[0], dict) else dl[0]
                                        break
                                if d2.get("status") in ("error", "failed"):
                                    break
            if not video_url:
                await safe_edit("⏳ Hozir navbat to'la! 10 minutdan keyin yana urun!")
                return
            async with session.get(video_url, timeout=aiohttp.ClientTimeout(total=60)) as r3:
                vdata = await r3.read()
                await message.answer_video(BufferedInputFile(vdata, filename="video.mp4"), caption=f"🎬 <b>Tayyor!</b>\n\nPrompt: <i>{prompt}</i>", parse_mode="HTML")
                await wait.delete()
    except Exception as e:
        await safe_edit(f"❌ Xato: {e}")

# --- SAVOL - HAMMA YOZGAN NARSA SAVOL! ---
@router.message(F.text)
async def answer_any_text(message: Message, state: FSMContext):
    if message.text in ["🖼️ Rasm Yasash", "🎬 Video Yasash", "ℹ️ Yordam", "🛠 Admin panel"]:
        return
    current = await state.get_state()
    if current is not None:
        return
    if is_banned(message.from_user.id): return
    if not await check_sub_or_show(message): return
    ensure_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    question = message.text.strip()
    wait = await message.answer("🤔 O'ylayapman... ⏳")
    answer = await ask_gemini(question)
    await wait.edit_text(f"💬 <b>Savol:</b> {question}\n\n✅ <b>Javob:</b>\n{answer}", parse_mode="HTML")

# --- ADMIN ---
@router.message(F.text == "🛠 Admin panel")
async def admin_panel(message: Message):
    if message.from_user.id not in ADMIN_IDS: return
    await message.answer(admin_text(), parse_mode="HTML", reply_markup=admin_kb())

@router.callback_query(F.data == "toggle_force")
async def toggle_force(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS: return
    new = "0" if get_setting("force_sub")=="1" else "1"
    set_setting("force_sub", new)
    await call.answer("O'zgartirildi!")
    await call.message.edit_text(admin_text(), parse_mode="HTML", reply_markup=admin_kb())

@router.callback_query(F.data == "add_channel")
async def ask_add_channel(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS: return
    channels = get_channels()
    if len(channels) >= 10:
        await call.answer("❌ 10 ta kanal to'ldi!", show_alert=True)
        return
    await state.set_state(AdminStates.add_channel)
    await call.message.answer(f"➕ Yangi kanal username ni yozing ({len(channels)+1}/10):\n\nMasalan: @Kanalim\n\n⚠️ Bot kanalga admin bo'lishi shart!")
    await call.answer()

@router.message(AdminStates.add_channel)
async def save_new_channel(message: Message, state: FSMContext):
    ch_username = message.text.strip()
    if not ch_username.startswith("@"):
        ch_username = "@" + ch_username
    try:
        chat = await bot.get_chat(ch_username)
        channels = get_channels()
        for c in channels:
            if c["username"] == ch_username:
                await message.answer("❌ Bu kanal allaqachon bor!")
                await state.clear()
                return
        channels.append({"username": ch_username, "id": chat.id})
        set_channels(channels)
        await message.answer(f"✅ Qo'shildi: {ch_username}\n\nJami: {len(channels)}/10 ta", reply_markup=main_menu(True))
    except:
        await message.answer("❌ Kanal topilmadi! Bot kanalga adminmi? Username to'g'rimi?")
    await state.clear()

@router.callback_query(F.data == "del_channel")
async def ask_del_channel(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS: return
    channels = get_channels()
    if not channels:
        await call.answer("❌ Kanal yo'q!", show_alert=True)
        return
    buttons = []
    for i, ch in enumerate(channels):
        buttons.append([InlineKeyboardButton(text=f"❌ {ch['username']}", callback_data=f"del_ch_{i}")])
    buttons.append([InlineKeyboardButton(text="🔙 Orqaga", callback_data="back_admin")])
    await call.message.edit_text("❌ Qaysi kanalni o'chirasiz?", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

@router.callback_query(F.data.startswith("del_ch_"))
async def do_del_channel(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS: return
    idx = int(call.data.split("_")[-1])
    channels = get_channels()
    removed = channels.pop(idx)
    set_channels(channels)
    await call.answer(f"O'chirildi: {removed['username']}", show_alert=True)
    await call.message.edit_text(admin_text(), parse_mode="HTML", reply_markup=admin_kb())

@router.callback_query(F.data == "back_admin")
async def back_admin(call: CallbackQuery):
    await call.message.edit_text(admin_text(), parse_mode="HTML", reply_markup=admin_kb())

@router.callback_query(F.data == "admin_stats")
async def admin_stats(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS: return
    cursor.execute("SELECT COUNT(*) FROM users")
    total = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM users WHERE banned=1")
    banned = cursor.fetchone()[0]
    await call.message.edit_text(f"📊 <b>Statistika</b>\n\n👥 Jami userlar: {total}\n⛔ Ban qilingan: {banned}\n✅ Faol: {total-banned}\n\n📢 Kanallar: {len(get_channels())}/10", parse_mode="HTML", reply_markup=admin_kb())
    await call.answer()

@router.callback_query(F.data == "admin_broadcast")
async def ask_broadcast(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS: return
    await state.set_state(AdminStates.broadcast_text)
    await call.message.answer("📣 Hammaga yuboriladigan xabarni yozing:")
    await call.answer()

@router.message(AdminStates.broadcast_text)
async def do_broadcast(message: Message, state: FSMContext):
    text = message.text
    await state.clear()
    cursor.execute("SELECT user_id FROM users WHERE banned=0")
    users = cursor.fetchall()
    wait = await message.answer(f"📣 {len(users)} ta userga yuborilmoqda...")
    sent = 0
    failed = 0
    for (uid,) in users:
        try:
            await bot.send_message(uid, f"📣 <b>Xabar:</b>\n\n{text}", parse_mode="HTML")
            sent += 1
            await asyncio.sleep(0.05)
        except:
            failed += 1
    await wait.edit_text(f"✅ Yuborildi: {sent}\n❌ Xato: {failed}")

@router.callback_query(F.data == "admin_ban")
async def ask_ban(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS: return
    await state.set_state(AdminStates.ban_id)
    await call.message.answer("⛔ Ban qilinadigan user ID ni yozing:")
    await call.answer()

@router.message(AdminStates.ban_id)
async def do_ban(message: Message, state: FSMContext):
    try:
        uid = int(message.text.strip())
        cursor.execute("UPDATE users SET banned=1 WHERE user_id=?", (uid,))
        conn.commit()
        await message.answer(f"⛔ User {uid} ban qilindi!")
    except:
        await message.answer("❌ ID xato! Raqam yozing!")
    await state.clear()

@router.callback_query(F.data == "admin_unban")
async def ask_unban(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS: return
    await state.set_state(AdminStates.unban_id)
    await call.message.answer("✅ Unban qilinadigan user ID ni yozing:")
    await call.answer()

@router.message(AdminStates.unban_id)
async def do_unban(message: Message, state: FSMContext):
    try:
        uid = int(message.text.strip())
        cursor.execute("UPDATE users SET banned=0 WHERE user_id=?", (uid,))
        conn.commit()
        await message.answer(f"✅ User {uid} unban qilindi!")
    except:
        await message.answer("❌ ID xato!")
    await state.clear()

async def main():
    logging.basicConfig(level=logging.INFO)
    async def handle(request):
        return web.Response(text="Bot ishlayapti!")
    app = web.Application()
    app.router.add_get("/", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
