import os, json, logging, tempfile, asyncio, signal, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Choose a writable SQLite location before importing database.py.
# Render Free does not provide /var/data unless a persistent disk is attached.
_APP_DIR = Path(__file__).resolve().parent
_DEFAULT_DATA_DIR = _APP_DIR / "data"
_requested_db = os.getenv("DB_PATH", "").strip()
_db_path = Path(_requested_db).expanduser() if _requested_db else _DEFAULT_DATA_DIR / "genius_quiz.db"
if not _db_path.is_absolute():
    _db_path = _APP_DIR / _db_path

try:
    _db_path.parent.mkdir(parents=True, exist_ok=True)
    _probe = _db_path.parent / ".genius_quiz_write_test"
    with _probe.open("a", encoding="utf-8"):
        pass
    _probe.unlink(missing_ok=True)
except OSError:
    _DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
    _db_path = _DEFAULT_DATA_DIR / "genius_quiz.db"

os.environ["DB_PATH"] = str(_db_path)

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, filters
from database import init_db, add_question, get_question, get_questions, record_answer, get_progress, get_subject_counts
from pdf_reader import extract_pdf_text
from ai_engine import generate_questions

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('genius-quiz')
TOKEN = os.getenv('BOT_TOKEN', '').strip()
OWNER_IDS = {int(x) for x in os.getenv('OWNER_IDS', '').replace(' ', '').split(',') if x.isdigit()}
BRAND = '𝑮𝑬𝑵𝑰𝑼𝑺_𝑸𝑼𝑰𝒁 ⚡'

SUBJECTS = {
    'NEET': ['Physics', 'Chemistry', 'Botany', 'Zoology'],
    'JEE': ['Physics', 'Chemistry', 'Mathematics'],
}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    kb = [
        [InlineKeyboardButton('🧬 NEET Preparation', callback_data='exam:NEET'), InlineKeyboardButton('📐 JEE Preparation', callback_data='exam:JEE')],
        [InlineKeyboardButton('🏆 Start Quiz', callback_data='choose:ALL')],
        [InlineKeyboardButton('📊 My Progress', callback_data='progress'), InlineKeyboardButton('📚 Book Library', callback_data='books')],
        [InlineKeyboardButton('ℹ️ Features & Guide', callback_data='guide')],
    ]
    await update.effective_message.reply_text(
        f'⚡ Welcome to {BRAND}!\n\nNEET aur JEE ki chapter-wise practice, PYQs, books se practice aur mock tests ek jagah.\n\nNeeche se apna exam choose karo:',
        reply_markup=InlineKeyboardMarkup(kb))

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = ('📌 Commands\n/start — Main menu\n/quiz — Quiz start\n/progress — Your progress\n/leaderboard — Top learners\n\nAdmin: /addq, /importjson. PDF upload karke AI question generation bhi kar sakte ho (Groq API key required).')
    await update.effective_message.reply_text(msg)

async def quiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [[InlineKeyboardButton(x, callback_data=f'exam:{x}')] for x in ('NEET','JEE')]
    await update.effective_message.reply_text('Exam choose karo:', reply_markup=InlineKeyboardMarkup(kb))

async def show_subjects(query, exam):
    subjects = SUBJECTS[exam]
    rows = [[InlineKeyboardButton(s, callback_data=f'subject:{exam}:{s}')] for s in subjects]
    rows.append([InlineKeyboardButton('⬅️ Main Menu', callback_data='home')])
    await query.edit_message_text(f'📚 {exam}: subject choose karo.', reply_markup=InlineKeyboardMarkup(rows))

async def show_question(query, context, user_id, index=0):
    qids = context.user_data.get('qids', [])
    if index >= len(qids):
        score = context.user_data.get('score', 0)
        total = len(qids)
        await query.edit_message_text(f'🏁 Quiz complete!\n\nScore: {score}/{total}\n\n/progress se apni overall progress dekho.')
        context.user_data.pop('qids', None)
        return
    q = get_question(qids[index])
    if not q:
        await query.edit_message_text('Question unavailable. /quiz se dobara try karo.')
        return
    context.user_data['current_index'] = index
    context.user_data['current_qid'] = q['id']
    context.user_data['answered'] = False
    opts = json.loads(q['options'])
    rows = [[InlineKeyboardButton(f'{letter}. {opts[letter]}', callback_data=f'ans:{letter}')] for letter in 'ABCD']
    rows.append([InlineKeyboardButton('⏹ End Quiz', callback_data='endquiz')])
    text = (f"📝 Question {index+1}/{len(qids)}\n{q['exam']} • {q['subject']}\n\n{q['question']}\n\n" +
            f"📖 Source: {q['source'] or 'Practice'}")
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(rows))

async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    uid = query.from_user.id
    if data == 'home':
        await start_from_query(query)
    elif data.startswith('exam:'):
        await show_subjects(query, data.split(':',1)[1])
    elif data.startswith('subject:'):
        _, exam, subject = data.split(':',2)
        qids = get_questions(exam=exam, subject=subject, limit=10)
        if not qids:
            await query.edit_message_text(f'Abhi {exam} {subject} ke questions database mein nahi hain. Admin se questions import karwao.\n\nPDF upload ya JSON import karke question bank add kiya ja sakta hai.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
            return
        context.user_data.update({'qids': qids, 'score': 0, 'exam': exam, 'subject': subject})
        await show_question(query, context, uid, 0)
    elif data == 'choose:ALL':
        await quiz_cmd_from_query(query)
    elif data == 'progress':
        p = get_progress(uid)
        await query.edit_message_text(f"📊 YOUR PROGRESS\n\nAttempted: {p['attempted']}\nCorrect: {p['correct']}\nAccuracy: {p['accuracy']}%", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'guide':
        await query.edit_message_text('📘 FEATURES\n• NEET/JEE subject-wise quiz\n• Chapter and PYQ tagging\n• Instant answer explanation\n• Personal progress and accuracy\n• Admin JSON question import\n• PDF-to-practice using optional Groq AI\n\nQuestion bank grows as admin adds verified material.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'books':
        await query.edit_message_text('📚 BOOK LIBRARY\nAdmin ko PDF bhejo. Groq API configured hone par bot PDF text se practice MCQs banane ki koshish karega. Generated questions ko review karke hi exam use ke liye rakho.\n\nCopyrighted books ki unauthorized copies share na karein.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'endquiz':
        await query.edit_message_text('Quiz ended. /quiz se naya quiz start kar sakte ho.')
    elif data.startswith('ans:'):
        if context.user_data.get('answered'):
            return
        q = get_question(context.user_data.get('current_qid'))
        if not q: return
        chosen = data.split(':',1)[1]
        correct = chosen == q['answer'].upper()
        context.user_data['answered'] = True
        if correct: context.user_data['score'] = context.user_data.get('score',0) + 1
        record_answer(uid, q['id'], correct)
        opts = json.loads(q['options'])
        explanation = q['explanation'] or 'Is question ke liye explanation abhi add nahi ki gayi.'
        verdict = '✅ Correct!' if correct else f"❌ Incorrect. Correct answer: {q['answer'].upper()}. {opts[q['answer'].upper()]}"
        idx = context.user_data.get('current_index',0)
        kb = [[InlineKeyboardButton('➡️ Next Question', callback_data=f'next:{idx+1}')]]
        await query.edit_message_text(f'{verdict}\n\n💡 Explanation: {explanation}', reply_markup=InlineKeyboardMarkup(kb))
    elif data.startswith('next:'):
        await show_question(query, context, uid, int(data.split(':',1)[1]))

async def start_from_query(query):
    kb = [[InlineKeyboardButton('🧬 NEET', callback_data='exam:NEET'), InlineKeyboardButton('📐 JEE', callback_data='exam:JEE')], [InlineKeyboardButton('🏆 Start Quiz', callback_data='choose:ALL')], [InlineKeyboardButton('📊 My Progress', callback_data='progress'), InlineKeyboardButton('📚 Book Library', callback_data='books')]]
    await query.edit_message_text(f'⚡ {BRAND}\n\nApna exam choose karo:', reply_markup=InlineKeyboardMarkup(kb))

async def quiz_cmd_from_query(query):
    await query.edit_message_text('Exam choose karo:', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('NEET', callback_data='exam:NEET'), InlineKeyboardButton('JEE', callback_data='exam:JEE')]]))

async def addq_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text('⛔ Admin only.')
        return
    raw = update.effective_message.text.partition(' ')[2]
    try:
        obj = json.loads(raw)
        add_question(obj)
        await update.effective_message.reply_text('✅ Question added.')
    except Exception as e:
        await update.effective_message.reply_text('Format: /addq {JSON}\nRequired: exam, subject, question, options (A-D), answer, explanation.\nError: ' + str(e)[:250])

async def import_json_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text('⛔ Admin only.')
        return
    await update.effective_message.reply_text('Admin: .json file upload karo. Format: ek question object ya question objects ki list.')

async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text('⛔ Sirf bot admin books/question files upload kar sakta hai.')
        return
    doc = update.message.document
    name = (doc.file_name or '').lower()
    if doc.file_size and doc.file_size > 20 * 1024 * 1024:
        await update.message.reply_text('File 20 MB se chhoti rakho.')
        return
    file = await context.bot.get_file(doc.file_id)
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / (doc.file_name or 'upload.bin')
        await file.download_to_drive(custom_path=str(path))
        if name.endswith('.json'):
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                items = data if isinstance(data, list) else [data]
                count = 0
                for item in items:
                    add_question(item); count += 1
                await update.message.reply_text(f'✅ Imported {count} questions.')
            except Exception as e:
                await update.message.reply_text(f'JSON import failed: {e}')
        elif name.endswith('.pdf'):
            try:
                text = extract_pdf_text(path)
                if len(text.strip()) < 100:
                    await update.message.reply_text('PDF se readable text nahi mila. Scanned PDF ke liye OCR support alag se add karna hoga.')
                    return
                await update.message.reply_text(f'📄 PDF read ho gayi ({len(text)} characters). AI questions bana raha hai...')
                questions = await generate_questions(text[:24000])
                count = 0
                for item in questions:
                    add_question(item); count += 1
                await update.message.reply_text(f'✅ {count} draft practice questions database mein add hue. Inhe exam use se pehle verify karna zaroori hai.')
            except Exception as e:
                await update.message.reply_text(f'PDF processing failed: {e}')
        else:
            await update.message.reply_text('Supported files: .json and text-based .pdf')

async def progress_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p = get_progress(update.effective_user.id)
    await update.effective_message.reply_text(f"📊 Your progress\nAttempted: {p['attempted']}\nCorrect: {p['correct']}\nAccuracy: {p['accuracy']}%")

async def leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text('🏆 Leaderboard feature is planned for the next build. Your personal progress is available with /progress.')

async def run_bot():
    if not TOKEN:
        raise RuntimeError('BOT_TOKEN environment variable is missing. Add it in Render Environment.')

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler('start', start))
    app.add_handler(CommandHandler('help', help_cmd))
    app.add_handler(CommandHandler('quiz', quiz_cmd))
    app.add_handler(CommandHandler('progress', progress_cmd))
    app.add_handler(CommandHandler('leaderboard', leaderboard))
    app.add_handler(CommandHandler('addq', addq_cmd))
    app.add_handler(CommandHandler('importjson', import_json_cmd))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.Document.ALL, document_handler))

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass

    initialized = started = polling = False
    try:
        log.info('Initializing %s', BRAND)
        await app.initialize()
        initialized = True
        init_db()
        if app.post_init:
            await app.post_init(app)
        if app.updater is None:
            raise RuntimeError('Telegram updater is unavailable. Check python-telegram-bot installation.')

        # Polling and application startup both run on this active asyncio loop.
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        polling = True
        await app.start()
        started = True
        log.info('%s is running and polling Telegram updates.', BRAND)
        await stop_event.wait()
    finally:
        log.info('Stopping %s...', BRAND)
        if polling and app.updater:
            await app.updater.stop()
        if started:
            await app.stop()
            if app.post_stop:
                await app.post_stop(app)
        if initialized:
            await app.shutdown()
            if app.post_shutdown:
                await app.post_shutdown(app)


class HealthHandler(BaseHTTPRequestHandler):
    # Minimal HTTP endpoint so Render Web Service detects an open port.
    def do_GET(self):
        if self.path not in ('/', '/health'):
            self.send_response(404)
            self.end_headers()
            return
        body = b'GENIUS_QUIZ is running'
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Keep routine health checks out of the application logs.
        return


def main():
    # Render Web Services require the process to listen on the PORT they provide.
    port = int(os.getenv('PORT', '10000'))
    health_server = ThreadingHTTPServer(('0.0.0.0', port), HealthHandler)
    health_thread = threading.Thread(
        target=health_server.serve_forever,
        name='render-health-server',
        daemon=True,
    )
    health_thread.start()
    log.info('Render health server listening on port %s', port)

    try:
        # Create and own the event loop explicitly.
        asyncio.run(run_bot())
    finally:
        health_server.shutdown()
        health_server.server_close()


if __name__ == '__main__':
    main()
    
