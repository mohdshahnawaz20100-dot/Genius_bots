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
from pypdf import PdfReader
from ai_engine import generate_questions

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('genius-quiz')
TOKEN = os.getenv('BOT_TOKEN', '').strip()
OWNER_IDS = {int(x) for x in os.getenv('OWNER_IDS', '').replace(' ', '').split(',') if x.isdigit()}
BRAND = '𝑮𝑬𝑵𝑰𝑼𝑺_𝑸𝑼𝑰𝒁 ⚡'
GROUP_QUESTION_SECONDS = 300
TELEGRAM_BOT_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # Standard Bot API getFile limit
PDF_CHUNK_CHARS = int(os.getenv('PDF_CHUNK_CHARS', '9000'))
PDF_QUESTIONS_PER_CHUNK = int(os.getenv('PDF_QUESTIONS_PER_CHUNK', '40'))
PDF_CHUNK_PAUSE = float(os.getenv('PDF_CHUNK_PAUSE_SECONDS', '1.0'))

SUBJECTS = {
    'NEET': ['Physics', 'Chemistry', 'Botany', 'Zoology'],
    'JEE': ['Physics', 'Chemistry', 'Mathematics'],
}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    kb = [
        [InlineKeyboardButton('🧬 NEET Preparation', callback_data='exam:NEET'), InlineKeyboardButton('📐 JEE Preparation', callback_data='exam:JEE')],
        [InlineKeyboardButton('🏆 Start Quiz', callback_data='choose:ALL')],
        [InlineKeyboardButton('⚡ Live Quiz (Group/DM)', callback_data='live:menu')],
        [InlineKeyboardButton('📊 My Progress', callback_data='progress'), InlineKeyboardButton('📚 Book Library', callback_data='books')],
        [InlineKeyboardButton('ℹ️ Features & Guide', callback_data='guide')],
    ]
    await update.effective_message.reply_text(
        f'⚡ Welcome to {BRAND}!\n\nNEET aur JEE ki chapter-wise practice, PYQs, books se practice aur mock tests ek jagah.\n\nNeeche se apna exam choose karo:',
        reply_markup=InlineKeyboardMarkup(kb))

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = ('📌 Commands\n/start — Main menu\n/quiz — Private practice quiz\n/livequiz — 5-minute live question in this chat/group\n/progress — Your progress\n/leaderboard — Top learners\n\nAdmin: /addq, /importjson. Text PDF parts (each up to 20 MB) upload karke source ke existing MCQs extract kar sakte ho. GROQ_API_KEY required.')
    await update.effective_message.reply_text(msg)

async def quiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [[InlineKeyboardButton(x, callback_data=f'exam:{x}')] for x in ('NEET','JEE')]
    await update.effective_message.reply_text('Exam choose karo:', reply_markup=InlineKeyboardMarkup(kb))

async def livequiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [[InlineKeyboardButton('🧬 NEET', callback_data='live:exam:NEET'),
           InlineKeyboardButton('📐 JEE', callback_data='live:exam:JEE')],
          [InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]
    await update.effective_message.reply_text(
        '⚡ LIVE QUIZ\nIs chat/group ke liye exam choose karo. Har question 5 minutes baad automatically delete hoga.',
        reply_markup=InlineKeyboardMarkup(kb))


async def expire_group_question(application, chat_id, message_id, qid):
    await asyncio.sleep(GROUP_QUESTION_SECONDS)
    active = application.bot_data.setdefault('group_quizzes', {}).get(chat_id)
    if active and active.get('qid') == qid and active.get('message_id') == message_id:
        application.bot_data['group_quizzes'].pop(chat_id, None)
        try:
            await application.bot.delete_message(chat_id=chat_id, message_id=message_id)
            log.info('Expired live question %s in chat %s', qid, chat_id)
        except Exception as exc:
            log.info('Could not delete expired group question %s: %s', qid, exc)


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
    data = query.data
    if not data.startswith(('gans:', 'gclose:')):
        await query.answer()
    uid = query.from_user.id
    if data == 'home':
        await start_from_query(query)
    elif data == 'live:menu':
        kb = [[InlineKeyboardButton('🧬 NEET', callback_data='live:exam:NEET'),
               InlineKeyboardButton('📐 JEE', callback_data='live:exam:JEE')],
              [InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]
        await query.edit_message_text('⚡ Live quiz ke liye exam choose karo:', reply_markup=InlineKeyboardMarkup(kb))
    elif data.startswith('live:exam:'):
        exam = data.split(':', 2)[2]
        rows = [[InlineKeyboardButton(subject, callback_data=f'live:sub:{exam}:{subject}')]
                for subject in SUBJECTS.get(exam, [])]
        rows.append([InlineKeyboardButton('⬅️ Exams', callback_data='live:menu')])
        await query.edit_message_text(f'{exam}: live question ke liye subject choose karo.', reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith('live:sub:'):
        _, _, exam, subject = data.split(':', 3)
        qids = get_questions(exam=exam, subject=subject, limit=1)
        if not qids:
            await query.edit_message_text(f'{exam} {subject} ke questions abhi database mein nahi hain. Admin se PDF/JSON import karwao.',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Live Menu', callback_data='live:menu')]]))
            return
        q = get_question(qids[0])
        if not q:
            await query.edit_message_text('Question unavailable. Dobara try karo.')
            return
        chat_id = query.message.chat_id
        old = context.application.bot_data.setdefault('group_quizzes', {}).get(chat_id)
        if old:
            try:
                await context.bot.delete_message(chat_id=chat_id, message_id=old['message_id'])
            except Exception:
                pass
        opts = json.loads(q['options'])
        rows = [[InlineKeyboardButton(f'{letter}. {opts[letter]}', callback_data=f'gans:{q["id"]}:{letter}')]
                for letter in 'ABCD']
        rows.append([InlineKeyboardButton('⏹ Close now', callback_data=f'gclose:{q["id"]}')])
        body = (f'⚡ LIVE QUESTION • 5 MINUTES\n{exam} • {subject}\n\n{q["question"]}\n\n'
                f'📖 Source: {q["source"] or "Practice"}\n\nOne answer per member. Question auto-delete after 5 minutes.')
        await query.edit_message_text(body, reply_markup=InlineKeyboardMarkup(rows))
        context.application.bot_data['group_quizzes'][chat_id] = {
            'qid': q['id'], 'message_id': query.message.message_id, 'answers': set()
        }
        context.application.create_task(expire_group_question(
            context.application, chat_id, query.message.message_id, q['id']))
    elif data.startswith('gans:'):
        _, qid_text, chosen = data.split(':', 2)
        qid = int(qid_text)
        chat_id = query.message.chat_id
        active = context.application.bot_data.setdefault('group_quizzes', {}).get(chat_id)
        if not active or active.get('qid') != qid:
            await query.answer('Ye question expire ho chuka hai.', show_alert=True)
            return
        answered = active.setdefault('answers', set())
        if query.from_user.id in answered:
            await query.answer('Tum apna answer pehle hi de chuke ho.', show_alert=True)
            return
        q = get_question(qid)
        if not q:
            await query.answer('Question unavailable.', show_alert=True)
            return
        answered.add(query.from_user.id)
        correct = chosen == q['answer'].upper()
        record_answer(query.from_user.id, qid, correct)
        opts = json.loads(q['options'])
        if correct:
            await query.answer('✅ Correct answer!', show_alert=True)
        else:
            await query.answer(f'❌ Incorrect. Correct: {q["answer"]}. {opts[q["answer"].upper()]}', show_alert=True)
    elif data.startswith('gclose:'):
        qid = int(data.split(':', 1)[1])
        chat_id = query.message.chat_id
        active = context.application.bot_data.setdefault('group_quizzes', {}).get(chat_id)
        if not active or active.get('qid') != qid:
            await query.answer('Question already closed.')
            return
        if query.from_user.id not in OWNER_IDS and query.message.chat.type != 'private':
            member = await context.bot.get_chat_member(chat_id, query.from_user.id)
            if member.status not in ('administrator', 'creator'):
                await query.answer('Sirf group admin ya bot owner close kar sakta hai.', show_alert=True)
                return
        context.application.bot_data['group_quizzes'].pop(chat_id, None)
        try:
            await query.message.delete()
        except Exception:
            pass
        await query.answer('Live question closed.')
    elif data.startswith('exam:'):
        await show_subjects(query, data.split(':',1)[1])
    elif data.startswith('subject:'):
        _, exam, subject = data.split(':',2)
        qids = get_questions(exam=exam, subject=subject, limit=-1)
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
        await query.edit_message_text('📘 FEATURES\n• NEET/JEE subject-wise quiz\n• Chapter and PYQ tagging\n• Instant answer explanation\n• Personal progress and accuracy\n• Admin JSON question import\n• PDF se existing MCQ extraction using Groq AI\n\nQuestion bank grows as admin adds verified material.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'books':
        await query.edit_message_text('📚 BOOK LIBRARY\nAdmin ko PDF bhejo. Groq API configured hone par bot PDF ke andar maujood MCQs ko options ke saath extract karke question bank mein save karega. Generated questions ko review karke hi exam use ke liye rakho.\n\nCopyrighted books ki unauthorized copies share na karein.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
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

async def _import_pdf_in_chunks(path: Path, filename: str, status_message):
    """Extract page text in bounded chunks and generate original practice MCQs."""
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt('')
        except Exception:
            raise ValueError('PDF password-protected hai; unlocked PDF upload karo.')
    total_pages = len(reader.pages)
    buffer = []
    buffer_len = 0
    generated = 0
    processed_chunks = 0
    empty_pages = 0

    async def flush_chunk(text_block):
        nonlocal generated, processed_chunks
        if len(text_block.strip()) < 150:
            return
        questions = await generate_questions(text_block, count=PDF_QUESTIONS_PER_CHUNK)
        for item in questions:
            if not isinstance(item, dict):
                continue
            item.setdefault('source', filename)
            item.setdefault('chapter', Path(filename).stem)
            try:
                add_question(item)
                generated += 1
            except Exception as exc:
                log.warning('Skipping invalid generated question: %s', exc)
        processed_chunks += 1
        await asyncio.sleep(max(0, PDF_CHUNK_PAUSE))

    for page_no, page in enumerate(reader.pages, start=1):
        page_text = page.extract_text() or ''
        if not page_text.strip():
            empty_pages += 1
            continue
        if buffer_len + len(page_text) > PDF_CHUNK_CHARS and buffer:
            await flush_chunk('\n'.join(buffer))
            buffer, buffer_len = [], 0
            await status_message.edit_text(
                f'📚 {filename}\nPages: {page_no}/{total_pages}\n'
                f'AI chunks processed: {processed_chunks}\nQuestions saved: {generated}...')
        buffer.append(page_text)
        buffer_len += len(page_text)
    if buffer:
        await flush_chunk('\n'.join(buffer))
    return generated, processed_chunks, empty_pages, total_pages


async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text('⛔ Sirf bot admin books/question files upload kar sakta hai.')
        return
    doc = update.message.document
    name = (doc.file_name or '').lower()
    if doc.file_size and doc.file_size > TELEGRAM_BOT_DOWNLOAD_LIMIT:
        await update.message.reply_text(
            '⚠️ Telegram Bot API se bot ek file ko maximum lagbhag 20 MB tak download kar sakta hai. '
            '300–400 MB book ko 20 MB ya usse chhote PDF parts mein split karke ek-ek karke upload karo. '
            'Total book parts process ho sakte hain; har part alag upload hoga.')
        return
    if not (name.endswith('.pdf') or name.endswith('.json')):
        await update.message.reply_text('Supported files: text-based .pdf and .json')
        return

    status = await update.message.reply_text(f'⏳ {doc.file_name or "File"} download ho rahi hai...')
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / (doc.file_name or 'upload.bin')
            await tg_file.download_to_drive(custom_path=str(path))
            if name.endswith('.json'):
                data = json.loads(path.read_text(encoding='utf-8'))
                items = data if isinstance(data, list) else [data]
                count = 0
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    try:
                        add_question(item)
                        count += 1
                    except Exception as item_error:
                        log.warning('Skipping invalid JSON question: %s', item_error)
                await status.edit_text(f'✅ Imported {count} valid JSON questions.')
            else:
                await status.edit_text(f'📄 {doc.file_name}: PDF pages read ho rahe hain; AI question bank ban raha hai...')
                count, chunks, empty, pages = await _import_pdf_in_chunks(path, doc.file_name or 'Uploaded PDF', status)
                if count == 0:
                    await status.edit_text(
                        f'⚠️ {pages} pages check kiye, lekin complete 4-option MCQs extract nahi hue. '
                        'PDF mein MCQs na hon ya scanned/image-based ho to OCR/clear text PDF ki zaroorat hogi.')
                else:
                    await status.edit_text(
                        f'✅ PDF processing complete!\nFile: {doc.file_name}\nPages: {pages}\n'
                        f'AI chunks: {chunks}\nNew source questions saved: {count}\n'
                        'Source ke existing MCQs preserve kiye gaye hain; answer key missing ho to AI ne answer solve kiya hai. Verify before exam use.')
    except Exception as exc:
        log.exception('Document import failed')
        await status.edit_text(f'❌ File processing failed: {str(exc)[:700]}')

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
    app.add_handler(CommandHandler('livequiz', livequiz_cmd))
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
