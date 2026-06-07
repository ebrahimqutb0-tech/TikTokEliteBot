import requests
import time
import concurrent.futures
import threading
import json
import os
import re
import sqlite3
import logging
import shutil
import tempfile
from collections import OrderedDict
from queue import Queue
from datetime import datetime
from flask import Flask, jsonify
from telebot import TeleBot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ═══════════ Logging ═══════════
logging.basicConfig(
    filename="bot.log",
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# ═══════════ Flask ═══════════
app = Flask(__name__)

@app.route('/')
def home():
    return "✅ Bot Running!"

@app.route("/health")
def health():
    return jsonify({"status": "online", "uptime": int(time.time() - START_TIME)})

@app.route("/stats")
def stats_api():
    return jsonify(get_stats())

threading.Thread(target=lambda: app.run(host='0.0.0.0', port=8080), daemon=True).start()

# ═══════════ الإعدادات ═══════════
BOT_TOKEN = os.getenv("BOT_TOKEN") or ""
ADMIN_ID = os.getenv("ADMIN_ID") or "1925462907"
DEV = "𓆩H̴E̴M̴A̴𓆪"
DEV_USER = "@pq_bi7"
CHANNEL = "@Buyandsell04381"
VERSION = "15.0 ULTIMATE"
START_TIME = time.time()

bot = TeleBot(BOT_TOKEN, parse_mode='HTML')

# ═══════════ Session ═══════════
session = requests.Session()
retry_strategy = Retry(total=3, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
adapter = HTTPAdapter(pool_connections=100, pool_maxsize=100, max_retries=retry_strategy)
session.mount("https://", adapter)
session.mount("http://", adapter)
session.headers.update({
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Accept": "application/json"
})

# ═══════════ Regex للروابط ═══════════
TIKTOK_REGEX = re.compile(r'https?://(?:www\.)?(?:vm|vt|m)?\.?tiktok\.com/[^\s]+')

# ═══════════ Anti Spam ═══════════
USER_REQUESTS = {}

def anti_spam(uid):
    now = time.time()
    if uid not in USER_REQUESTS:
        USER_REQUESTS[uid] = []
    USER_REQUESTS[uid] = [t for t in USER_REQUESTS[uid] if now - t < 60]
    if len(USER_REQUESTS[uid]) >= 20:
        return False
    USER_REQUESTS[uid].append(now)
    return True

# ═══════════ SQLite ═══════════
def get_db():
    return sqlite3.connect("bot.db", check_same_thread=False)

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users
                 (uid TEXT PRIMARY KEY, name TEXT, uname TEXT, downloads INTEGER DEFAULT 0,
                  first_seen TEXT, last_seen TEXT, total_visits INTEGER DEFAULT 0)''')
    c.execute('''CREATE TABLE IF NOT EXISTS downloads
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT, url TEXT, time TEXT, date TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS logs
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT, name TEXT, action TEXT, time TEXT)''')
    conn.commit()
    conn.close()

init_db()

def db_execute(query, params=()):
    conn = get_db()
    try:
        conn.execute(query, params)
        conn.commit()
    finally:
        conn.close()

def db_fetchone(query, params=()):
    conn = get_db()
    try:
        return conn.execute(query, params).fetchone()
    finally:
        conn.close()

def db_fetchall(query, params=()):
    conn = get_db()
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()

def log_user(uid, name, uname, action):
    today = datetime.now().strftime('%Y-%m-%d')
    now = datetime.now().strftime('%H:%M:%S')
    uid = str(uid)
    existing = db_fetchone("SELECT uid FROM users WHERE uid=?", (uid,))
    if not existing:
        db_execute("INSERT INTO users (uid, name, uname, first_seen, last_seen, total_visits) VALUES (?,?,?,?,?,1)",
                   (uid, name, uname or 'بدون', today, today))
    else:
        db_execute("UPDATE users SET name=?, uname=?, last_seen=?, total_visits=total_visits+1 WHERE uid=?",
                   (name, uname or 'بدون', today, uid))
    db_execute("INSERT INTO logs (uid, name, action, time) VALUES (?,?,?,?)", (uid, name, action, now))

def log_download(uid, url):
    today = datetime.now().strftime('%Y-%m-%d')
    now = datetime.now().strftime('%H:%M:%S')
    uid = str(uid)
    db_execute("UPDATE users SET downloads=downloads+1 WHERE uid=?", (uid,))
    db_execute("INSERT INTO downloads (uid, url, time, date) VALUES (?,?,?,?)", (uid, url[:100], now, today))

def get_stats():
    total_users = db_fetchone("SELECT COUNT(*) FROM users")
    total_dl = db_fetchone("SELECT COALESCE(SUM(downloads),0) FROM users")
    today = datetime.now().strftime('%Y-%m-%d')
    today_dl = db_fetchone("SELECT COUNT(*) FROM downloads WHERE date=?", (today,))
    week_dl = db_fetchall("SELECT COUNT(*) FROM downloads WHERE date >= date('now','-7 days')")
    top_users = db_fetchall("SELECT name, uname, downloads FROM users ORDER BY downloads DESC LIMIT 10")
    active_today = db_fetchone("SELECT COUNT(*) FROM users WHERE last_seen=?", (today,))
    return {
        'total_users': total_users[0] if total_users else 0,
        'total_dl': total_dl[0] if total_dl else 0,
        'today_dl': today_dl[0] if today_dl else 0,
        'week_dl': week_dl[0][0] if week_dl and week_dl[0] else 0,
        'active_today': active_today[0] if active_today else 0,
        'top_users': top_users,
        'uptime': int(time.time() - START_TIME),
        'cache_size': len(video_cache),
        'queue_size': download_queue.qsize()
    }

# ═══════════ Cache مع تنظيف تلقائي ═══════════
video_cache = OrderedDict()
CACHE_TTL = 3600

def get_cached(url):
    if url in video_cache:
        entry = video_cache[url]
        if time.time() - entry['time'] < CACHE_TTL:
            video_cache.move_to_end(url)
            return entry['data']
        else:
            video_cache.pop(url, None)
    return None

def set_cache(url, data):
    video_cache[url] = {'data': data, 'time': time.time()}
    if len(video_cache) > 500:
        video_cache.popitem(last=False)

def cache_cleanup():
    while True:
        time.sleep(300)
        expired = [url for url, data in video_cache.items() if time.time() - data["time"] > CACHE_TTL]
        for url in expired:
            video_cache.pop(url, None)

threading.Thread(target=cache_cleanup, daemon=True).start()

# ═══════════ Backup تلقائي ═══════════
def auto_backup():
    while True:
        time.sleep(3600)
        try:
            shutil.copy("bot.db", f"backup_{int(time.time())}.db")
            backups = sorted([f for f in os.listdir() if f.startswith("backup_")])
            if len(backups) > 24:
                os.remove(backups[0])
        except:
            pass

threading.Thread(target=auto_backup, daemon=True).start()

# ═══════════ Queue للتحميلات ═══════════
download_queue = Queue(maxsize=1000)

def process_download(msg, url):
    try:
        result = download_tiktok(url)
        if result['ok']:
            caption = f"<b>✅ @{result['author_id']}</b> | 👁 {result['views']} | ❤️ {result['likes']} | ⏱ {result['duration']}s\n<b>👨‍💻 {DEV}</b>"
            try:
                video_bytes = session.get(result['video'], timeout=30).content
                with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
                    f.write(video_bytes)
                    path = f.name
                if os.path.getsize(path) < 48 * 1024 * 1024:
                    with open(path, "rb") as video:
                        bot.send_video(msg.chat.id, video, caption=caption, timeout=90, supports_streaming=True)
                else:
                    kb = InlineKeyboardMarkup(row_width=1)
                    kb.add(InlineKeyboardButton("🎥 تحميل HD", url=result['video']))
                    kb.add(InlineKeyboardButton("🎵 تحميل MP3", url=result['music']))
                    bot.send_message(msg.chat.id, caption + "\n<b>📥 اضغط للتحميل:</b>", reply_markup=kb)
                os.unlink(path)
            except:
                kb = InlineKeyboardMarkup(row_width=1)
                kb.add(InlineKeyboardButton("🎥 تحميل HD", url=result['video']))
                kb.add(InlineKeyboardButton("🎵 تحميل MP3", url=result['music']))
                bot.send_message(msg.chat.id, caption + "\n<b>📥 اضغط للتحميل:</b>", reply_markup=kb)
            try:
                music_bytes = session.get(result['music'], timeout=15).content
                bot.send_audio(msg.chat.id, music_bytes, title=f"♪ {result['author']}", performer=result['author'])
            except:
                pass
        else:
            bot.send_message(msg.chat.id, f"❌ <b>فشل التحميل</b>\n🔄 جرب فيديو آخر\n<b>👨‍💻 {DEV}</b>")
    except:
        pass

def queue_worker():
    while True:
        job = download_queue.get()
        try:
            process_download(job['msg'], job['url'])
        finally:
            download_queue.task_done()

for _ in range(10):
    threading.Thread(target=queue_worker, daemon=True).start()

# ═══════════ تحميل تيك توك ═══════════
SERVERS = [
    "https://tikwm.com/api/",
    "https://www.tikwm.com/api/",
    "https://api.tikmate.app/api/",
    "https://tikcdn.io/api/"
]

def download_tiktok(url):
    cached = get_cached(url)
    if cached:
        return cached
    
    def try_server(server):
        try:
            r = session.get(server, params={'url': url, 'hd': 1}, timeout=5)
            if r.status_code == 200:
                data = r.json()
                if data.get('code') == 0 and data.get('data'):
                    return data['data']
        except:
            pass
        return None
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(try_server, s) for s in SERVERS]
        for future in concurrent.futures.as_completed(futures):
            d = future.result()
            if d:
                def fmt(n):
                    n = int(n) if n else 0
                    if n >= 1000000: return f"{n/1000000:.1f}M"
                    if n >= 1000: return f"{n/1000:.1f}K"
                    return str(n)
                result = {
                    'ok': True,
                    'video': d.get('hdplay') or d.get('play', ''),
                    'music': d.get('music', ''),
                    'title': d.get('title', 'TikTok Video'),
                    'author': d.get('author', {}).get('nickname', 'Unknown'),
                    'author_id': d.get('author', {}).get('unique_id', 'user'),
                    'views': fmt(d.get('play_count', 0)),
                    'likes': fmt(d.get('digg_count', 0)),
                    'duration': d.get('duration', 0)
                }
                set_cache(url, result)
                return result
    return {'ok': False}

# ═══════════ لوحة المفاتيح ═══════════
def main_menu():
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("🎥 فيديو HD", callback_data="video"), InlineKeyboardButton("🎵 MP3", callback_data="music"))
    kb.add(InlineKeyboardButton("📊 إحصائياتي", callback_data="mystats"), InlineKeyboardButton("ℹ️ معلومات", callback_data="info"))
    kb.add(InlineKeyboardButton(f"👨‍💻 {DEV}", url=f"https://t.me/{DEV_USER.replace('@','')}"), InlineKeyboardButton("📢 القناة", url=f"https://t.me/{CHANNEL.replace('@','')}"))
    return kb

# ═══════════ رسالة الترحيب ═══════════
def welcome_msg(user):
    return f"""
<b>╔══════════════════════╗
║   🚀 TIKTOK ELITE   ║
╠══════════════════════╣
║ 👤 User: {user.first_name[:15]}
║ 🆔 ID: {user.id}
║
║ 🎥 HD Download
║ 🎵 MP3 Extract
║ ⚡ Ultra Fast
║ 🔥 Smart Cache
║ 💾 Backup System
║ 📊 Live Statistics
║
║ Version {VERSION}
╚══════════════════════╝</b>
👨‍💻 <b>{DEV}</b>
    """

# ═══════════ أوامر ═══════════
@bot.message_handler(commands=['start'])
def start(msg):
    user = msg.from_user
    log_user(user.id, user.first_name, user.username, 'start')
    bot.send_message(msg.chat.id, welcome_msg(user), reply_markup=main_menu())
    logger.info(f"New user: {user.first_name}")

@bot.message_handler(commands=['stats'])
def stats_cmd(msg):
    user = msg.from_user
    uid = str(user.id)
    user_data = db_fetchone("SELECT downloads, first_seen FROM users WHERE uid=?", (uid,))
    rank = db_fetchone("SELECT COUNT(*) FROM users WHERE downloads > (SELECT downloads FROM users WHERE uid=?)", (uid,))
    if user_data:
        dl, first = user_data
        bot.send_message(msg.chat.id, f"<b>📊 إحصائياتك</b>\n━━━━━━━━━━━━━━━━━━━━\n👤 <b>{user.first_name}</b>\n📥 <b>{dl}</b> تحميل\n📅 {first}\n🏆 <b>#{rank[0]+1 if rank else 1}</b>\n\n<b>👨‍💻 {DEV}</b>")

@bot.message_handler(commands=['top'])
def top_cmd(msg):
    top = db_fetchall("SELECT name, downloads FROM users ORDER BY downloads DESC LIMIT 10")
    text = "<b>🏆 الأكثر تحميلاً</b>\n━━━━━━━━━━━━━━━━━━━━\n"
    for i, (name, dl) in enumerate(top, 1):
        medal = "🥇" if i==1 else "🥈" if i==2 else "🥉" if i==3 else f"{i}."
        text += f"{medal} {name[:15]} - <b>{dl}</b>\n"
    text += f"\n<b>👨‍💻 {DEV}</b>"
    bot.send_message(msg.chat.id, text)

@bot.message_handler(commands=['help'])
def help_cmd(msg):
    bot.send_message(msg.chat.id, f"<b>📚 المساعدة</b>\n━━━━━━━━━━━━━━━━━━━━\n📥 أرسل رابط تيك توك\n📌 /start | /stats | /top | /help | /about | /ping\n\n<b>👨‍💻 {DEV}</b>")

@bot.message_handler(commands=['about'])
def about_cmd(msg):
    s = get_stats()
    h, m = divmod(s['uptime'], 3600)
    m //= 60
    bot.send_message(msg.chat.id, f"<b>ℹ️ عن البوت</b>\n━━━━━━━━━━━━━━━━━━━━\n👨‍💻 <b>{DEV}</b>\n📊 <b>{VERSION}</b>\n👥 <b>{s['total_users']}</b> مستخدم\n📥 <b>{s['total_dl']}</b> تحميل\n⏱ <b>{h}h {m}m</b>")

@bot.message_handler(commands=['ping'])
def ping_cmd(msg):
    start = time.time()
    sent = bot.reply_to(msg, "🏓")
    bot.edit_message_text(f"🏓 <b>Pong!</b> `{int((time.time()-start)*1000)}ms`", msg.chat.id, sent.message_id)

# ═══════════ التحميل ═══════════
@bot.message_handler(func=lambda m: m.text and TIKTOK_REGEX.search(m.text))
def download(msg):
    user = msg.from_user
    
    if not anti_spam(user.id):
        bot.reply_to(msg, "⚠️ <b>طلبات كثيرة! انتظر دقيقة</b>")
        return
    
    url = TIKTOK_REGEX.search(msg.text).group()
    log_user(user.id, user.first_name, user.username, 'download')
    log_download(user.id, url)
    
    wait_msg = bot.reply_to(msg, "<b>⚡ جاري التحميل...</b>\n<code>▰▰▰▱▱▱▱▱ 35%</code>")
    
    download_queue.put({'msg': msg, 'url': url})
    
    time.sleep(0.3)
    try:
        bot.edit_message_text("<b>⚡ جاري التحميل...</b>\n<code>▰▰▰▰▰▰▱▱ 80%</code>", msg.chat.id, wait_msg.message_id)
    except:
        pass
    
    time.sleep(0.3)
    try:
        bot.edit_message_text("<b>✅ تم بنجاح!</b>\n<code>▰▰▰▰▰▰▰▰ 100%</code>", msg.chat.id, wait_msg.message_id)
    except:
        pass
    try:
        bot.delete_message(msg.chat.id, wait_msg.message_id)
    except:
        pass

# ═══════════ لوحة الأدمن ═══════════
@bot.message_handler(commands=['admin'])
def admin_cmd(msg):
    if str(msg.from_user.id) != ADMIN_ID:
        return
    s = get_stats()
    d, h = divmod(s['uptime'], 86400)
    h, m = divmod(h, 3600)
    text = f"""
<b>🔐 لوحة التحكم | {VERSION}</b>
━━━━━━━━━━━━━━━━━━━━
👥 <b>المستخدمين:</b> {s['total_users']} (نشط: {s['active_today']})
📥 <b>تحميلات:</b> {s['total_dl']} (يوم: {s['today_dl']} | أسبوع: {s['week_dl']})
⏱ <b>Uptime:</b> {d}d {h}h {m}m
📦 <b>Cache:</b> {s['cache_size']} | <b>Queue:</b> {s['queue_size']}

<b>🏆 الأكثر:</b>
    """
    for i, (name, _, dl) in enumerate(s['top_users'][:5], 1):
        text += f"\n{i}. {name[:15]} - <b>{dl}</b>"
    text += f"\n\n<b>👨‍💻 {DEV}</b>"
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("🔄 تحديث", callback_data="admin_r"), InlineKeyboardButton("📋 المستخدمين", callback_data="admin_users"))
    bot.send_message(msg.chat.id, text, reply_markup=kb)

@bot.message_handler(commands=['broadcast'])
def broadcast_cmd(msg):
    if str(msg.from_user.id) != ADMIN_ID:
        return
    text = msg.text.replace('/broadcast', '').strip()
    if not text:
        bot.reply_to(msg, "❌ /broadcast <الرسالة>")
        return
    users = db_fetchall("SELECT uid FROM users")
    def send(uid):
        try:
            bot.send_message(uid[0], f"📢 <b>رسالة من المطور</b>\n\n{text}\n\n<b>👨‍💻 {DEV}</b>")
            return True
        except:
            return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
        sent = sum(executor.map(send, users))
    bot.reply_to(msg, f"✅ تم الإرسال إلى <b>{sent}</b> مستخدم")

# ═══════════ أزرار ═══════════
@bot.callback_query_handler(func=lambda call: True)
def handle_btns(call):
    chat, mid = call.message.chat.id, call.message.message_id
    bot.answer_callback_query(call.id)
    
    if call.data == "video":
        try:
            bot.edit_message_text(f"<b>📥 أرسل رابط تيك توك للتحميل HD</b>\n\n<b>👨‍💻 {DEV}</b>", chat, mid,
                reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 رجوع", callback_data="main")))
        except: pass
    elif call.data == "music":
        try:
            bot.edit_message_text(f"<b>📥 أرسل رابط تيك توك لاستخراج MP3</b>\n\n<b>👨‍💻 {DEV}</b>", chat, mid,
                reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 رجوع", callback_data="main")))
        except: pass
    elif call.data == "mystats":
        uid = str(call.from_user.id)
        d = db_fetchone("SELECT downloads, first_seen FROM users WHERE uid=?", (uid,))
        r = db_fetchone("SELECT COUNT(*) FROM users WHERE downloads > (SELECT downloads FROM users WHERE uid=?)", (uid,))
        if d:
            try:
                bot.edit_message_text(f"<b>📊 إحصائياتك</b>\n👤 {call.from_user.first_name}\n📥 <b>{d[0]}</b>\n📅 {d[1]}\n🏆 <b>#{r[0]+1 if r else 1}</b>\n\n<b>👨‍💻 {DEV}</b>", chat, mid,
                    reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 رجوع", callback_data="main")))
            except: pass
    elif call.data == "info":
        s = get_stats()
        try:
            bot.edit_message_text(f"<b>ℹ️ معلومات</b>\n👨‍💻 <b>{DEV}</b>\n📊 <b>{VERSION}</b>\n👥 <b>{s['total_users']}</b>\n📥 <b>{s['total_dl']}</b>\n\n<b>👨‍💻 {DEV}</b>", chat, mid,
                reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 رجوع", callback_data="main")))
        except: pass
    elif call.data == "main":
        try:
            bot.edit_message_text(f"<b>🚀 TIKTOK ELITE</b>\n\n<b>📥 أرسل رابط تيك توك</b>\n\n<b>👨‍💻 {DEV}</b>", chat, mid, reply_markup=main_menu())
        except: pass
    elif call.data.startswith("admin_") and str(call.from_user.id) == ADMIN_ID:
        s = get_stats()
        if call.data == "admin_r":
            d, h = divmod(s['uptime'], 86400)
            h, m = divmod(h, 3600)
            try:
                bot.edit_message_text(f"<b>🔐 لوحة التحكم</b>\n👥 <b>{s['total_users']}</b> | 📥 <b>{s['total_dl']}</b>\n📅 <b>{s['today_dl']}</b> | 📆 <b>{s['week_dl']}</b>\n⏱ <b>{d}d {h}h {m}m</b>\n📦 <b>{s['cache_size']}</b> | ⏳ <b>{s['queue_size']}</b>\n\n<b>👨‍💻 {DEV}</b>", chat, mid,
                    reply_markup=InlineKeyboardMarkup(row_width=2).add(InlineKeyboardButton("🔄 تحديث", callback_data="admin_r"), InlineKeyboardButton("📋 مستخدمين", callback_data="admin_users")))
            except: pass
        elif call.data == "admin_users":
            users = db_fetchall("SELECT name, uname, downloads FROM users ORDER BY downloads DESC LIMIT 20")
            text = "<b>📋 المستخدمين</b>\n\n" + "\n".join([f"• {n[:15]} | @{u} | {d}" for n, u, d in users])
            try:
                bot.edit_message_text(text, chat, mid, reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("🔙 لوحة التحكم", callback_data="admin_r")))
            except: pass

# ═══════════ التشغيل ═══════════
print(f"""
╔══════════════════════════════════════╗
║   🚀 TIKTOK ELITE {VERSION}        ║
║   👨‍💻 {DEV:<28} ║
║   🤖 @MasrSaveBot                  ║
║   ⚡ Queue + Cache + Regex         ║
║   ✅ ONLINE                        ║
╚══════════════════════════════════════╝
""")

logger.info(f"Bot started - {VERSION}")
print(f"🚀 البوت شغال | 👨‍💻 {DEV}")

while True:
    try:
        bot.infinity_polling(timeout=30)
    except Exception as e:
        if "message is not modified" not in str(e):
            logger.error(f"Polling: {e}")
        time.sleep(2)
        continue