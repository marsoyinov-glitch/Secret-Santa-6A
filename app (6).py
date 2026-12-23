import asyncio
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from urllib.parse import quote

from dotenv import load_dotenv
from flask import Flask, abort, redirect, render_template, request, url_for
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton

load_dotenv()
BOT_TOKEN = os.getenv('BOT_TOKEN', '').strip()
ADMIN_ID = os.getenv('ADMIN_ID', '').strip()
BASE_URL = os.getenv('BASE_URL', 'http://127.0.0.1:5000').rstrip('/')

# Sinfdoshlar ro'yxati
CLASSMATES = [
    'Muhammad Ali', 'Muhammaddamin', 'Muhammad Yusuf', 'Sulaymon',
    'Shaxboz', 'Ahmad', 'Mirkomil', 'Sardor', 'Yoqub', 'Nozima',
    'Muhsina', 'Muslima', 'Farangiz', 'Shaxzoda', 'Sakina'
]

# SAYTDAGI 3 TA SAVOL-JAVOB VA ISHORANI SHU YERDAN O'ZGARTIRING.
# answer — to'g'ri javob; hint — javob to'g'ri bo'lganda ko'rinadigan ishora.
CLUES = [
    {
        'question': 'Oxirgi marta qaysi kitob boyicha saxna korinishi qildik?Kitob nomini yoz',
        'answer': 'Galaktikada bir kun',
        'hint': '💡 Bu bolani noutbuki bor.'
    },
    {
        'question': 'Faqat ikkingiz biladigan ikkinchi savolni shu yerga yozing.',
        'answer': 'demo2',
        'hint': '💡 Bu yerga ikkinchi ishorani yozing.'
    },
    {
        'question': 'Faqat ikkingiz biladigan uchinchi savolni shu yerga yozing.',
        'answer': 'demo3',
        'hint': '💡 Bu yerga uchinchi ishorani yozing.'
    }
]

app = Flask(__name__)
DB_FILE = 'secret_santa.db'
DB_LOCK = threading.Lock()
bot = None
dp = Dispatcher()


def connect_db():
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with DB_LOCK:
        conn = connect_db()
        conn.execute('''CREATE TABLE IF NOT EXISTS players (
            token TEXT PRIMARY KEY,
            telegram_id INTEGER UNIQUE,
            username TEXT,
            started_at TEXT,
            site_opened INTEGER DEFAULT 0,
            clue_level INTEGER DEFAULT 0,
            finished INTEGER DEFAULT 0
        )''')
        conn.commit()
        conn.close()


def normalize(value):
    return ' '.join((value or '').strip().lower().split())


def get_player_token(user_id, username=''):
    with DB_LOCK:
        conn = connect_db()
        row = conn.execute('SELECT token FROM players WHERE telegram_id=?', (user_id,)).fetchone()
        if row:
            token = row['token']
        else:
            token = secrets.token_urlsafe(24)
            conn.execute(
                'INSERT INTO players(token, telegram_id, username, started_at) VALUES(?,?,?,?)',
                (token, user_id, username or '', datetime.now(timezone.utc).isoformat())
            )
            conn.commit()
        conn.close()
    return token


def reset_player(user_id, username=''):
    # Har bir /start uchun o'yinni boshidan boshlaydi va yangi havola beradi.
    token = secrets.token_urlsafe(24)
    started_at = datetime.now(timezone.utc).isoformat()
    with DB_LOCK:
        conn = connect_db()
        row = conn.execute('SELECT token FROM players WHERE telegram_id=?', (user_id,)).fetchone()
        if row:
            conn.execute(
                "UPDATE players SET token=?, username=?, started_at=?, site_opened=0, clue_level=0, finished=0 WHERE telegram_id=?",
                (token, username or '', started_at, user_id)
            )
        else:
            conn.execute(
                'INSERT INTO players(token, telegram_id, username, started_at, site_opened, clue_level, finished) VALUES(?,?,?,?,0,0,0)',
                (token, user_id, username or '', started_at)
            )
        conn.commit()
        conn.close()
    return token


def get_player(token):
    with DB_LOCK:
        conn = connect_db()
        row = conn.execute('SELECT * FROM players WHERE token=?', (token,)).fetchone()
        conn.close()
    return row


def update_player(token, **values):
    allowed = {'site_opened', 'clue_level', 'finished'}
    values = {k: v for k, v in values.items() if k in allowed}
    if values:
        assignments = ', '.join(f'{k}=?' for k in values)
        with DB_LOCK:
            conn = connect_db()
            conn.execute(f'UPDATE players SET {assignments} WHERE token=?', (*values.values(), token))
            conn.commit()
            conn.close()


async def admin_notice(text):
    if bot and ADMIN_ID.isdigit():
        try:
            await bot.send_message(int(ADMIN_ID), text)
        except Exception as error:
            print('Admin xabari yuborilmadi:', error)


@app.get('/')
def home():
    return render_template('home.html')


@app.get('/play/<token>')
def play(token):
    player = get_player(token)
    if not player:
        abort(404)
    if not player['site_opened']:
        update_player(token, site_opened=1)
        if bot and ADMIN_ID.isdigit():
            asyncio.run_coroutine_threadsafe(admin_notice('🌐 Ishtirokchi saytga kirdi.'), bot_loop)
    return render_template(
        'play.html', token=token, level=player['clue_level'],
        clues=CLUES, finished=bool(player['finished'])
    )


@app.post('/answer/<token>/<int:clue_index>')
def answer(token, clue_index):
    player = get_player(token)
    if not player:
        abort(404)
    level = player['clue_level']
    if clue_index != level or clue_index >= len(CLUES):
        return redirect(url_for('play', token=token))
    if normalize(request.form.get('answer')) == normalize(CLUES[clue_index]['answer']):
        new_level = level + 1
        update_player(token, clue_level=new_level, finished=int(new_level == len(CLUES)))
        if bot and ADMIN_ID.isdigit():
            asyncio.run_coroutine_threadsafe(
                admin_notice(f'🔓 Ishtirokchi {new_level}-ishorani ochdi.'), bot_loop
            )
        return redirect(url_for('play', token=token))
    return render_template(
        'play.html', token=token, level=level, clues=CLUES,
        finished=False, wrong=True
    )


@dp.message(Command('start'))
async def start(message: Message):
    if ADMIN_ID.isdigit() and message.from_user.id == int(ADMIN_ID):
        await message.answer('Admin panel. /myid — ID raqamingiz. /status — o‘yin holati.')
        return
    reset_player(message.from_user.id, message.from_user.username)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🎅 MEN SECRET SANTADANMAN', callback_data='suspects')]
    ])
    await message.answer(
        'Salom! 🎄 Senga maxfiy sovg‘a tayyorlangan. Sovg‘a egasini topishga tayyormisan?',
        reply_markup=keyboard
    )
    await admin_notice('🤖 Kimdir Secret Santa botiga kirdi.')


@dp.message(Command('myid'))
async def myid(message: Message):
    await message.answer(f'Telegram ID: {message.from_user.id}')


@dp.message(Command('status'))
async def status(message: Message):
    if not ADMIN_ID.isdigit() or message.from_user.id != int(ADMIN_ID):
        return
    with DB_LOCK:
        conn = connect_db()
        rows = conn.execute('SELECT site_opened, clue_level, finished FROM players').fetchall()
        conn.close()
    await message.answer(
        f"Botga kirganlar: {len(rows)}\n"
        f"Saytga kirganlar: {sum(r['site_opened'] for r in rows)}\n"
        f"Yakunlaganlar: {sum(r['finished'] for r in rows)}"
    )


@dp.callback_query(F.data == 'suspects')
async def show_suspects(callback):
    rows, row = [], []
    for index, name in enumerate(CLASSMATES):
        row.append(InlineKeyboardButton(text=name, callback_data=f'suspect:{index}'))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text='😕 TOPOLMADIM', callback_data='website')])
    await callback.message.edit_text(
        '🕵️ Gumondorlardan birini tanla. Kim deb o‘ylaysan?',
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    await callback.answer()


@dp.callback_query(F.data.startswith('suspect:'))
async def wrong_guess(callback):
    await callback.answer('❌ Noto‘g‘ri javob!', show_alert=True)


@dp.callback_query(F.data == 'website')
async def website(callback):
    token = get_player_token(callback.from_user.id, callback.from_user.username)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text='🔎 SIRLI SAYTNI OCHISH',
            url=f'{BASE_URL}/play/{quote(token)}'
        )]
    ])
    await callback.message.answer(
        'Saytda 3 ta maxfiy ishora bor. Har birini savolga to‘g‘ri javob berib ochasan!',
        reply_markup=keyboard
    )
    await callback.answer()


bot_loop = None


async def run_bot():
    global bot, bot_loop
    bot_loop = asyncio.get_running_loop()
    if not BOT_TOKEN:
        print('BOT_TOKEN .env faylida yo‘q. Telegram bot ishga tushmadi.')
        return
    bot = Bot(BOT_TOKEN)
    await dp.start_polling(bot)


def run_site():
    app.run(host='0.0.0.0', port=5000, debug=False, use_reloader=False)


if __name__ == '__main__':
    init_db()
    threading.Thread(target=run_site, daemon=True).start()
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        print('Dastur to‘xtatildi.')
