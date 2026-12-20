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
from database import init_db, add_question, get_question, get_questions, record_answer, get_progress, get_subject_counts, get_leaderboard, get_wrong_questions, get_review_queue, review_question, get_chapter_counts
from pdf_reader import extract_pdf_pages_with_ocr, extract_image_ocr
from ai_engine import generate_questions, ask_ai
from openai import AsyncOpenAI

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('genius-quiz')
TOKEN = os.getenv('BOT_TOKEN', '').strip()
OWNER_IDS = {int(x) for x in os.getenv('OWNER_IDS', '').replace(' ', '').split(',') if x.isdigit()}
BRAND = '𝑮𝑬𝑵𝑰𝑼𝑺_𝑸𝑼𝑰𝒁 ⚡'
GROUP_QUESTION_SECONDS = 60  # manual live question answer window
TELEGRAM_BOT_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # Standard Bot API getFile limit
PDF_CHUNK_CHARS = int(os.getenv('PDF_CHUNK_CHARS', '3000'))
PDF_QUESTIONS_PER_CHUNK = int(os.getenv('PDF_QUESTIONS_PER_CHUNK', '15'))
PDF_CHUNK_PAUSE = float(os.getenv('PDF_CHUNK_PAUSE_SECONDS', '1'))

SUBJECTS = {
    'NEET': ['Physics', 'Chemistry', 'Botany', 'Zoology'],
    'JEE': ['Physics', 'Chemistry', 'Mathematics'],
}


# NCERT Class 11 + 12 chapter catalogue. Questions are stored against the exact chapter name.
CHAPTERS = {
 'NEET': {
  'Physics': [
   'Units and Measurements','Motion in a Straight Line','Motion in a Plane','Laws of Motion','Work, Energy and Power','System of Particles and Rotational Motion','Gravitation','Mechanical Properties of Solids','Mechanical Properties of Fluids','Thermal Properties of Matter','Thermodynamics','Kinetic Theory','Oscillations','Waves','Electric Charges and Fields','Electrostatic Potential and Capacitance','Current Electricity','Moving Charges and Magnetism','Magnetism and Matter','Electromagnetic Induction','Alternating Current','Electromagnetic Waves','Ray Optics and Optical Instruments','Wave Optics','Dual Nature of Radiation and Matter','Atoms','Nuclei','Semiconductor Electronics'],
  'Chemistry': [
   'Some Basic Concepts of Chemistry','Structure of Atom','Classification of Elements and Periodicity','Chemical Bonding and Molecular Structure','States of Matter','Thermodynamics','Equilibrium','Redox Reactions','Hydrogen','The s-Block Elements','The p-Block Elements','Organic Chemistry: Basic Principles and Techniques','Hydrocarbons','Environmental Chemistry','The Solid State','Solutions','Electrochemistry','Chemical Kinetics','Surface Chemistry','General Principles and Processes of Isolation of Elements','The p-Block Elements (Class 12)','The d- and f-Block Elements','Coordination Compounds','Haloalkanes and Haloarenes','Alcohols, Phenols and Ethers','Aldehydes, Ketones and Carboxylic Acids','Amines','Biomolecules','Polymers','Chemistry in Everyday Life'],
  'Botany': [
   'The Living World','Biological Classification','Plant Kingdom','Morphology of Flowering Plants','Anatomy of Flowering Plants','Cell: The Unit of Life','Biomolecules','Cell Cycle and Cell Division','Transport in Plants','Mineral Nutrition','Photosynthesis in Higher Plants','Respiration in Plants','Plant Growth and Development','Sexual Reproduction in Flowering Plants','Principles of Inheritance and Variation','Molecular Basis of Inheritance','Microbes in Human Welfare','Biotechnology: Principles and Processes','Biotechnology and its Applications','Organisms and Populations','Ecosystem','Biodiversity and Conservation'],
  'Zoology': [
   'Animal Kingdom','Structural Organisation in Animals','Digestion and Absorption','Breathing and Exchange of Gases','Body Fluids and Circulation','Excretory Products and their Elimination','Locomotion and Movement','Neural Control and Coordination','Chemical Coordination and Integration','Human Reproduction','Reproductive Health','Evolution','Human Health and Disease']
 },
 'JEE': {
  'Physics': ['Units and Measurements','Motion in a Straight Line','Motion in a Plane','Laws of Motion','Work, Energy and Power','Rotational Motion','Gravitation','Properties of Solids and Liquids','Thermodynamics','Kinetic Theory','Oscillations','Waves','Electrostatics','Current Electricity','Magnetic Effects of Current','Magnetism','Electromagnetic Induction','Alternating Current','Electromagnetic Waves','Optics','Dual Nature','Atoms and Nuclei','Semiconductor Electronics'],
  'Chemistry': ['Some Basic Concepts of Chemistry','Atomic Structure','Periodicity','Chemical Bonding','States of Matter','Thermodynamics','Equilibrium','Redox Reactions','Hydrogen','s-Block Elements','p-Block Elements','Organic Chemistry Basics','Hydrocarbons','Solutions','Electrochemistry','Chemical Kinetics','Surface Chemistry','Metallurgy','d- and f-Block Elements','Coordination Compounds','Haloalkanes and Haloarenes','Alcohols Phenols and Ethers','Aldehydes Ketones and Carboxylic Acids','Amines','Biomolecules'],
  'Mathematics': ['Sets','Relations and Functions','Trigonometric Functions','Complex Numbers','Quadratic Equations','Linear Inequalities','Permutations and Combinations','Binomial Theorem','Sequences and Series','Straight Lines','Conic Sections','Introduction to 3D Geometry','Limits and Derivatives','Statistics','Probability','Matrices','Determinants','Continuity and Differentiability','Applications of Derivatives','Integrals','Applications of Integrals','Differential Equations','Vector Algebra','Three Dimensional Geometry']
 }
}

async def begin_chapter_flow(message, mode):
    kb=[[InlineKeyboardButton('NEET',callback_data=f'chmode:{mode}:NEET'),InlineKeyboardButton('JEE',callback_data=f'chmode:{mode}:JEE')]]
    await message.reply_text('Exam choose karo:',reply_markup=InlineKeyboardMarkup(kb))

async def chapter_picker(query, mode, exam, subject):
    names=CHAPTERS.get(exam,{}).get(subject,[])
    rows=[]
    for i in range(0,len(names),2):
        row=[]
        for j in range(i,min(i+2,len(names))):
            row.append(InlineKeyboardButton(names[j][:32],callback_data=f'chpick:{mode}:{exam}:{subject}:{j}'))
        rows.append(row)
    rows.append([InlineKeyboardButton('⬅️ Subjects',callback_data=f'chmode:{mode}:{exam}')])
    await query.edit_message_text(f'{exam} • {subject}\nClass 11 + 12 chapter choose karo:',reply_markup=InlineKeyboardMarkup(rows))

async def manual_live_runner(application, chat_id, exam, subject, chapter, count):
    ids=get_questions(exam,subject,limit=-1,chapter=chapter)
    import random
    random.shuffle(ids)
    ids=ids[:count]
    try:
        for n,qid in enumerate(ids,1):
            q=get_question(qid)
            if not q: continue
            opts=json.loads(q['options'])
            rows=[[InlineKeyboardButton(f'{k}. {opts[k]}',callback_data=f'gans:{qid}:{k}')] for k in 'ABCD']
            msg=await application.bot.send_message(chat_id, f'⚡ MANUAL LIVE QUIZ • {n}/{len(ids)}\n{exam} • {subject}\n📖 {chapter}\n⏱ Answer time: 1 minute\n\n{q["question"]}',reply_markup=InlineKeyboardMarkup(rows))
            application.bot_data.setdefault('group_quizzes',{})[chat_id]={'qid':qid,'message_id':msg.message_id,'answers':set()}
            await asyncio.sleep(60)
            active=application.bot_data.setdefault('group_quizzes',{}).get(chat_id,{})
            if active.get('qid')==qid:
                await application.bot.edit_message_text(chat_id=chat_id,message_id=msg.message_id,text=f'⏰ TIME UP • {n}/{len(ids)}\n{q["question"]}\n\n✅ Correct answer: {q["answer"]}. {opts[q["answer"]]}\n💡 {q["explanation"] or "Explanation not added."}')
                application.bot_data['group_quizzes'].pop(chat_id,None)
        await application.bot.send_message(chat_id,'🏁 Manual live quiz finished.')
    except asyncio.CancelledError:
        application.bot_data.setdefault('group_quizzes',{}).pop(chat_id,None)
        await application.bot.send_message(chat_id,'⏹ Live quiz stopped.')
        raise

async def automatic_live_runner(application, chat_id, exam, subject, chapter):
    import random
    seen=set()
    try:
        while True:
            ids=get_questions(exam,subject,limit=-1,chapter=chapter)
            if not ids:
                await application.bot.send_message(chat_id,f'📭 {chapter} mein abhi questions nahi hain. Auto quiz stopped.')
                return
            available=[qid for qid in ids if qid not in seen]
            if not available:
                seen.clear()
                available=ids
            q=get_question(random.choice(available))
            seen.add(q['id'])
            opts=json.loads(q['options'])
            rows=[[InlineKeyboardButton(f'{k}. {opts[k]}',callback_data=f'gans:{q["id"]}:{k}')] for k in 'ABCD']
            msg=await application.bot.send_message(chat_id,f'⏰ AUTO QUIZ • Every 5 minutes\n{exam} • {subject}\n📖 {chapter}\n⏱ Answer time: 1 minute\n\n{q["question"]}',reply_markup=InlineKeyboardMarkup(rows))
            application.bot_data.setdefault('group_quizzes',{})[chat_id]={'qid':q['id'],'message_id':msg.message_id,'answers':set()}
            await asyncio.sleep(60)
            active=application.bot_data.setdefault('group_quizzes',{}).get(chat_id,{})
            if active.get('qid')==q['id']:
                await application.bot.edit_message_text(chat_id=chat_id,message_id=msg.message_id,text=f'⏰ TIME UP\n{q["question"]}\n\n✅ Correct answer: {q["answer"]}. {opts[q["answer"]]}\n💡 {q["explanation"] or "Explanation not added."}')
                application.bot_data['group_quizzes'].pop(chat_id,None)
            await asyncio.sleep(240)
    except asyncio.CancelledError:
        application.bot_data.setdefault('group_quizzes',{}).pop(chat_id,None)
        await application.bot.send_message(chat_id,'⏹ Automatic quiz stopped.')
        raise

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    kb = [
        [InlineKeyboardButton('🧬 NEET Preparation', callback_data='exam:NEET'), InlineKeyboardButton('📐 JEE Preparation', callback_data='exam:JEE')],
        [InlineKeyboardButton('🏆 Practice Quiz', callback_data='choose:ALL'), InlineKeyboardButton('📚 Chapter Practice', callback_data='chmode:practice')],
        [InlineKeyboardButton('📝 Mock Test', callback_data='mock:menu')],
        [InlineKeyboardButton('⚡ Manual Live Quiz', callback_data='chmode:manual'), InlineKeyboardButton('⏰ Auto Quiz', callback_data='chmode:auto')],
        [InlineKeyboardButton('🤖 AI Teacher', callback_data='ai:teacher'), InlineKeyboardButton('🧠 Flashcards', callback_data='ai:flashcards')],
        [InlineKeyboardButton('🗺 Mind Map',callback_data='ai:mindmap'),InlineKeyboardButton('📅 Daily Quiz',callback_data='daily')],
        [InlineKeyboardButton('📊 My Progress', callback_data='progress'), InlineKeyboardButton('📚 PDF Library', callback_data='books')],
        [InlineKeyboardButton('🏅 Leaderboard', callback_data='leaderboard'), InlineKeyboardButton('🛠 Admin Panel', callback_data='admin:menu')],
        [InlineKeyboardButton('ℹ️ Features & Guide', callback_data='guide')],
    ]
    await update.effective_message.reply_text(
        f'⚡ Welcome to {BRAND}!\n\nNEET aur JEE ki chapter-wise practice, PYQs, books se practice aur mock tests ek jagah.\n\nNeeche se apna exam choose karo:',
        reply_markup=InlineKeyboardMarkup(kb))

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = ('📌 Commands\n/start — Main menu\n/quiz — Private practice quiz\n/livequiz — chapter-wise manual live quiz (1 min/question)\n/chapterquiz — chapter-wise practice\n/autquiz — every 5 minutes one chapter question\n/stopquiz — stop automatic/manual live quiz\n/progress — Your progress\n/leaderboard — Top learners\n/wrong — Wrong-answer revision\n/review — Admin review queue\n\nAdmin: /addq, /importjson. PDF/notes upload karke original MCQs generate kar sakte ho. GROQ_API_KEY required.')
    await update.effective_message.reply_text(msg)

async def quiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [[InlineKeyboardButton(x, callback_data=f'exam:{x}')] for x in ('NEET','JEE')]
    await update.effective_message.reply_text('Exam choose karo:', reply_markup=InlineKeyboardMarkup(kb))

async def livequiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await begin_chapter_flow(update.effective_message, 'manual')

async def chapterquiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await begin_chapter_flow(update.effective_message, 'practice')

async def autquiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await begin_chapter_flow(update.effective_message, 'auto')

async def stopquiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id=update.effective_chat.id
    jobs=context.application.bot_data.setdefault('live_jobs',{})
    job=jobs.pop(chat_id,None)
    if job and not job.done(): job.cancel()
    else: await update.effective_message.reply_text('Is chat mein koi scheduled quiz active nahi hai.'); return
    await update.effective_message.reply_text('⏹ Quiz stop request sent.')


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
        await query.edit_message_text(f"🏁 {'MOCK TEST' if context.user_data.get('mock') else 'QUIZ'} COMPLETE!\n\nScore: {score}/{total}\nAccuracy: {round(score*100/total,1) if total else 0}%\n\n/progress se apni overall progress dekho.")
        context.user_data.pop('qids', None)
        context.user_data.pop('mock', None)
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
    if data.startswith('chmode:'):
        parts=data.split(':')
        mode=parts[1]
        if len(parts)==3:
            exam=parts[2]
            rows=[[InlineKeyboardButton(s,callback_data=f'chsubject:{mode}:{exam}:{s}')] for s in SUBJECTS.get(exam,[])]
            await query.edit_message_text(f'{exam}: subject choose karo.',reply_markup=InlineKeyboardMarkup(rows))
        else:
            rows=[[InlineKeyboardButton('NEET',callback_data=f'chmode:{mode}:NEET'),InlineKeyboardButton('JEE',callback_data=f'chmode:{mode}:JEE')]]
            await query.edit_message_text('Exam choose karo:',reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith('chsubject:'):
        _,mode,exam,subject=data.split(':',3)
        await chapter_picker(query,mode,exam,subject)
    elif data.startswith('chpick:'):
        _,mode,exam,subject,index=data.split(':',4)
        chapter=CHAPTERS[exam][subject][int(index)]
        ids=get_questions(exam,subject,limit=-1,chapter=chapter)
        if not ids:
            await query.edit_message_text(f'📭 {chapter} mein abhi questions save nahi hain. Admin /addq ya PDF/JSON import se is chapter ke questions add kare.')
            return
        if mode=='practice':
            context.user_data.update({'qids':ids,'score':0,'mock':False,'exam':exam,'subject':subject,'chapter':chapter})
            await show_question(query,context,uid,0)
        elif mode=='manual':
            kb=[[InlineKeyboardButton(str(n),callback_data=f'chcount:{exam}:{subject}:{index}:{n}')] for n in (5,10,20,30)]
            await query.edit_message_text(f'📚 {chapter}\nKitne questions ka manual live quiz?',reply_markup=InlineKeyboardMarkup(kb))
        else:
            chat_id=query.message.chat_id
            jobs=context.application.bot_data.setdefault('live_jobs',{})
            old=jobs.pop(chat_id,None)
            if old and not old.done(): old.cancel()
            jobs[chat_id]=context.application.create_task(automatic_live_runner(context.application,chat_id,exam,subject,chapter))
            await query.edit_message_text(f'✅ Automatic quiz started!\n{exam} • {subject}\n{chapter}\nHar 5 minute mein 1 question; answer timer 1 minute.\n/stopquiz se band karo.')
    elif data.startswith('chcount:'):
        _,exam,subject,index,count=data.split(':',4)
        chapter=CHAPTERS[exam][subject][int(index)]
        chat_id=query.message.chat_id
        jobs=context.application.bot_data.setdefault('live_jobs',{})
        old=jobs.pop(chat_id,None)
        if old and not old.done(): old.cancel()
        jobs[chat_id]=context.application.create_task(manual_live_runner(context.application,chat_id,exam,subject,chapter,int(count)))
        await query.edit_message_text(f'✅ Manual live quiz started!\n{exam} • {subject}\n{chapter}\n{count} questions • 1 minute each.')
    elif data == 'home':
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
        rows.append([InlineKeyboardButton('⬅️ Exams', callback_data='chmode:manual')])
        await query.edit_message_text(f'{exam}: live question ke liye subject choose karo.', reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith('live:sub:'):
        _, _, exam, subject = data.split(':', 3)
        qids = get_questions(exam=exam, subject=subject, limit=1)
        if not qids:
            await query.edit_message_text(f'{exam} {subject} ke questions abhi database mein nahi hain. Admin se PDF/JSON import karwao.',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Live Menu', callback_data='chmode:manual')]]))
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
        record_answer(query.from_user.id, qid, correct, query.from_user.full_name)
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
    elif data == 'ai:teacher':
        context.user_data['awaiting_ai'] = 'teacher'
        await query.edit_message_text('🤖 AI TEACHER\nApna doubt, question ya topic text mein bhejo. Main Hinglish/English mein step-by-step samjhaunga.\n\nExample: Explain electric field with examples.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'ai:flashcards':
        context.user_data['awaiting_ai'] = 'flashcards'
        await query.edit_message_text('🧠 FLASHCARD MAKER\nTopic ya chapter ka naam bhejo.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'ai:mindmap':
        context.user_data['awaiting_ai']='mindmap'
        await query.edit_message_text('🗺 MIND MAP MAKER\nChapter/topic bhejo. AI text mind map banayega.',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu',callback_data='home')]]))
    elif data == 'daily':
        all_counts=get_subject_counts()
        if not all_counts: await query.edit_message_text('Daily quiz ke liye question bank empty hai. Admin se material import karwao.'); return
        import random
        picked=random.choice(all_counts); ids=get_questions(picked['exam'],picked['subject'],1)
        if not ids: await query.edit_message_text('Aaj ka question available nahi hai.'); return
        context.user_data.update({'qids':ids,'score':0,'mock':False,'daily':True})
        await show_question(query,context,uid,0)
    elif data == 'mock:menu':
        rows = [[InlineKeyboardButton('NEET Mock (20 Q)', callback_data='mock:NEET:20')], [InlineKeyboardButton('JEE Mock (20 Q)', callback_data='mock:JEE:20')], [InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]
        await query.edit_message_text('📝 MOCK TEST\nSubject-wise test choose karo. 20 questions available question bank se select honge.', reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith('mock:'):
        _, exam, count = data.split(':')
        subjects = SUBJECTS.get(exam, [])
        rows = [[InlineKeyboardButton(s, callback_data=f'mocksub:{exam}:{s}:{count}')] for s in subjects]
        rows.append([InlineKeyboardButton('⬅️ Back', callback_data='mock:menu')])
        await query.edit_message_text(f'{exam} mock test: subject choose karo.', reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith('mocksub:'):
        _, exam, subject, count = data.split(':')
        qids = get_questions(exam, subject, int(count))
        if not qids:
            await query.edit_message_text('Is subject ka question bank abhi khaali hai. Admin se questions import karwao.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
            return
        context.user_data.update({'qids': qids, 'score': 0, 'exam': exam, 'subject': subject, 'mock': True})
        await show_question(query, context, uid, 0)
    elif data == 'admin:menu':
        if uid not in OWNER_IDS:
            await query.edit_message_text('⛔ Admin panel sirf bot owner ke liye hai.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
        else:
            counts = get_subject_counts()
            total = sum(int(x.get('count', 0)) for x in counts)
            await query.edit_message_text(f'🛠 ADMIN PANEL\n\nQuestion bank: {total} questions\nSubjects: {len(counts)}\n\n/addq — chapter-tagged question add\n/chapterquiz — chapter practice\n/autquiz — 5-minute automatic chapter quiz\n/stopquiz — stop live quiz\n/importjson — JSON import help\nPDF/JSON document upload — question import', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('📚 Question Bank', callback_data='admin:bank')], [InlineKeyboardButton('🧐 Review AI Questions',callback_data='admin:review')], [InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'admin:review':
        if uid not in OWNER_IDS:
            await query.answer('Admin only',show_alert=True); return
        items=get_review_queue(8)
        if not items: await query.edit_message_text('Review queue empty hai.',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Admin',callback_data='admin:menu')]]))
        else:
            item=items[0]
            kb=[[InlineKeyboardButton('✅ Approve',callback_data=f"review:approve:{item['id']}"),InlineKeyboardButton('🗑 Reject',callback_data=f"review:reject:{item['id']}")],[InlineKeyboardButton('⬅️ Admin',callback_data='admin:menu')]]
            await query.edit_message_text(f"🧐 REVIEW #{item['id']}\n{item['exam']} • {item['subject']}\n{item['chapter']}\n\n{item['question']}\n\nReview remaining items with /review after each decision.",reply_markup=InlineKeyboardMarkup(kb))
    elif data == 'admin:bank':
        counts = get_subject_counts()
        lines = [f"{x['exam']} • {x['subject']}: {x['count']}" for x in counts] or ['No questions imported yet.']
        await query.edit_message_text('📚 QUESTION BANK\n' + '\n'.join(lines), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Admin', callback_data='admin:menu')]]))
    elif data == 'leaderboard':
        rows=get_leaderboard(10)
        body='🏅 LEADERBOARD\n\n'+'\n'.join(f"{i+1}. {r['display_name']} — {r['correct']} correct / {r['attempted']} attempts ({r['accuracy']}%)" for i,r in enumerate(rows)) if rows else 'Abhi leaderboard ke liye attempts nahi hain.'
        await query.edit_message_text(body, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'wrong':
        ids=get_wrong_questions(uid,10)
        if not ids: await query.edit_message_text('🎯 Wrong-answer list empty hai. Pehle quiz attempt karo.',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu',callback_data='home')]]))
        else:
            context.user_data.update({'qids':ids,'score':0,'mock':False})
            await show_question(query,context,uid,0)
    elif data.startswith('review:'):
        if uid not in OWNER_IDS: await query.answer('Admin only',show_alert=True); return
        _,action,qid=data.split(':')
        review_question(int(qid),action=='approve')
        await query.edit_message_text('✅ Review update saved. /review se next item dekho.')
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
        await query.edit_message_text('📘 FEATURES\n• NEET/JEE subject-wise quiz\n• Chapter and PYQ tagging\n• Instant answer explanation\n• Personal progress and accuracy\n• Admin JSON question import\n• PDF/books/theory se original AI MCQs with 4 options\n• AI Teacher / doubt explanation\n• AI-generated revision flashcards\n• 20-question subject mock mode\n• Wrong-answer revision\n• Admin review queue for uncertain AI answers\n• Admin question-bank summary\n\nQuestion bank grows as admin adds verified material.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
    elif data == 'books':
        await query.edit_message_text('📚 BOOK LIBRARY\nAdmin ko text-based PDF bhejo. Bot theory/notes se original practice MCQs banata hai; agar source question mein options nahi hon to AI 4 options banata hai. Uncertain answers admin review queue mein jaate hain. Scanned PDFs ke liye OCR runtime support chahiye.\n\nCopyrighted books ki unauthorized copies share na karein.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ Main Menu', callback_data='home')]]))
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
        record_answer(uid, q['id'], correct, query.from_user.full_name)
        opts = json.loads(q['options'])
        explanation = q['explanation'] or 'Is question ke liye explanation abhi add nahi ki gayi.'
        verdict = '✅ Correct!' if correct else f"❌ Incorrect. Correct answer: {q['answer'].upper()}. {opts[q['answer'].upper()]}"
        idx = context.user_data.get('current_index',0)
        kb = [[InlineKeyboardButton('➡️ Next Question', callback_data=f'next:{idx+1}')]]
        await query.edit_message_text(f'{verdict}\n\n💡 Explanation: {explanation}', reply_markup=InlineKeyboardMarkup(kb))
    elif data.startswith('next:'):
        await show_question(query, context, uid, int(data.split(':',1)[1]))

async def start_from_query(query):
    kb = [[InlineKeyboardButton('🧬 NEET', callback_data='exam:NEET'), InlineKeyboardButton('📐 JEE', callback_data='exam:JEE')], [InlineKeyboardButton('🏆 Practice Quiz', callback_data='choose:ALL'), InlineKeyboardButton('📚 Chapter Practice', callback_data='chmode:practice')],
        [InlineKeyboardButton('📝 Mock Test', callback_data='mock:menu')], [InlineKeyboardButton('⚡ Manual Live Quiz', callback_data='chmode:manual'), InlineKeyboardButton('⏰ Auto Quiz', callback_data='chmode:auto')], [InlineKeyboardButton('🤖 AI Teacher', callback_data='ai:teacher'), InlineKeyboardButton('🧠 Flashcards', callback_data='ai:flashcards')],
        [InlineKeyboardButton('🗺 Mind Map',callback_data='ai:mindmap'),InlineKeyboardButton('📅 Daily Quiz',callback_data='daily')], [InlineKeyboardButton('📊 My Progress', callback_data='progress'), InlineKeyboardButton('📚 PDF Library', callback_data='books')], [InlineKeyboardButton('🏅 Leaderboard', callback_data='leaderboard'), InlineKeyboardButton('🛠 Admin Panel', callback_data='admin:menu')]]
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
        await update.effective_message.reply_text('Format: /addq {JSON}\nRequired: exam, subject, chapter, question, options (A-D), answer, explanation.\nError: ' + str(e)[:250])

async def import_json_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text('⛔ Admin only.')
        return
    await update.effective_message.reply_text('Admin: .json file upload karo. Format: ek question object ya question objects ki list.')

def _pdf_question_count(text):
    import re
    # Count numbered source questions (the PDF has one duplicated printed number).
    return len(re.findall(r'(?m)^\s*\d{1,2}\s*[.)]\s+', text or ''))


def _pdf_classification(filename):
    import re
    name = re.sub(r'[_-]+', ' ', Path(filename).stem).lower()
    subject = 'Physics' if 'physics' in name or any(x in name for x in ('electric field', 'charge', 'current electricity', 'mechanics')) else 'Chemistry' if 'chemistry' in name else 'Botany' if 'botany' in name else 'Zoology' if 'zoology' in name else 'Physics'
    if 'electric' in name and ('charge' in name or 'field' in name):
        chapter = 'Electric Charges and Fields'
    else:
        chapter = ''
        for exam_data in CHAPTERS.values():
            for chapter_list in exam_data.values():
                for candidate in chapter_list:
                    normalized = candidate.lower()
                    if normalized in name or name in normalized:
                        chapter = candidate
                        break
                if chapter: break
            if chapter: break
    if not chapter:
        chapter = Path(filename).stem.replace('_', ' ').replace('-', ' ').strip()
    exam = 'JEE' if re.search(r'\bjee\b', name) else 'NEET'
    return exam, subject, chapter


async def _import_pdf_in_chunks(path: Path, filename: str, status_message):
    pages_data,total_pages=extract_pdf_pages_with_ocr(path)
    generated=0; chunks=0; failed=0; text_chars=0; empty=0
    exam, subject, chapter = _pdf_classification(filename)
    # Re-tag questions from an earlier import of this same PDF so chapter filtering
    # can find them instead of leaving them under the long filename.
    try:
        from database import reassign_source_chapter
        reassign_source_chapter(filename, exam, subject, chapter)
    except Exception as exc:
        log.warning('Could not re-tag earlier PDF questions: %s', exc)
    # Process each PDF page independently so a page containing many questions is not
    # merged into a tiny three-question AI request. Page-level numbering is counted.
    for page_no,page_text in pages_data:
        text_chars += len(page_text)
        if not page_text.strip():
            empty += 1
            continue
        source_count = _pdf_question_count(page_text)
        requested = min(20, source_count if source_count else PDF_QUESTIONS_PER_CHUNK)
        try:
            questions = await generate_questions(
                page_text, count=requested, filename=filename,
                exam_override=exam, subject_override=subject, chapter_override=chapter
            )
            page_saved = 0
            for item in questions:
                item['exam'] = exam
                item['subject'] = subject
                item['chapter'] = chapter
                item['source'] = filename
                try:
                    if add_question(item):
                        generated += 1
                        page_saved += 1
                except Exception as exc:
                    log.warning('Skipping invalid generated question: %s', exc)
            log.info('PDF page %s/%s: source numbered questions=%s, AI returned=%s, newly saved=%s', page_no, total_pages, source_count, len(questions), page_saved)
        except Exception as exc:
            failed += 1
            log.exception('PDF page %s generation failed: %s', page_no, exc)
        chunks += 1
        await status_message.edit_text(
            f'📚 {filename}\nPages processed: {page_no}/{total_pages}\n'
            f'AI page batches: {chunks}\nQuestions saved: {generated}\n'
            f'Chapter: {chapter}'
        )
        await asyncio.sleep(max(0, PDF_CHUNK_PAUSE))
    return generated,chunks,empty,total_pages,failed,text_chars

async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text('⛔ Sirf bot admin books/question files upload kar sakta hai.')
        return
    doc = update.message.document
    if doc and (doc.mime_type or '').startswith('image/'):
        status=await update.message.reply_text('🖼 Image OCR + question generation start...')
        try:
            tg_file=await context.bot.get_file(doc.file_id)
            with tempfile.TemporaryDirectory() as td:
                path=Path(td)/ (doc.file_name or 'upload.png'); await tg_file.download_to_drive(custom_path=str(path))
                extracted=extract_image_ocr(path)
                if len(extracted.strip())<80: await status.edit_text('Image se readable text nahi mila. Clear image try karo.')
                else:
                    qs=await generate_questions(extracted,count=PDF_QUESTIONS_PER_CHUNK,filename=doc.file_name or 'Image notes')
                    saved=sum(1 for q in qs if add_question(q))
                    await status.edit_text(f'✅ Image OCR complete. Generated questions: {saved}. Uncertain questions admin /review mein dekhe.')
        except Exception as exc: await status.edit_text('❌ Image OCR failed: '+str(exc)[:350])
        return
    name = (doc.file_name or '').lower()
    if doc.file_size and doc.file_size > TELEGRAM_BOT_DOWNLOAD_LIMIT:
        await update.message.reply_text(
            '⚠️ Telegram Bot API se bot ek file ko maximum lagbhag 20 MB tak download kar sakta hai. '
            '300–400 MB book ko 20 MB ya usse chhote PDF parts mein split karke ek-ek karke upload karo. '
            'Total book parts process ho sakte hain; har part alag upload hoga.')
        return
    if not (name.endswith('.pdf') or name.endswith('.json') or name.endswith(('.png','.jpg','.jpeg','.webp'))):
        await update.message.reply_text('Supported files: PDF, JSON, PNG, JPG, JPEG, WEBP')
        return

    status = await update.message.reply_text(f'⏳ {doc.file_name or "File"} download ho rahi hai...')
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / (doc.file_name or 'upload.bin')
            await tg_file.download_to_drive(custom_path=str(path))
            if name.endswith(('.png','.jpg','.jpeg','.webp')):
                extracted=extract_image_ocr(path)
                qs=await generate_questions(extracted,count=PDF_QUESTIONS_PER_CHUNK,filename=doc.file_name or 'Image notes')
                saved=sum(1 for q in qs if add_question(q))
                await status.edit_text(f'✅ Image OCR complete. Questions saved: {saved}. Uncertain items /review mein milenge.')
            elif name.endswith('.json'):
                data = json.loads(path.read_text(encoding='utf-8'))
                items = data if isinstance(data, list) else [data]
                count = 0
                for item in items:
                    add_question(item)
                    count += 1
                await status.edit_text(f'✅ Imported {count} JSON questions.')
            else:
                await status.edit_text(f'📄 {doc.file_name}: PDF pages read ho rahe hain; AI question bank ban raha hai...')
                count, chunks, empty, pages, failed, text_chars = await _import_pdf_in_chunks(path, doc.file_name or 'Uploaded PDF', status)
                if count == 0:
                    if text_chars < 200:
                        reason = 'PDF se readable text nahi mila. Scanned PDF ke liye Render par Tesseract OCR binary available hona chahiye; build log mein apt.txt check karo ya searchable PDF upload karo.'
                    elif failed:
                        reason = f'{failed} AI chunks process nahi ho paaye. Render logs mein Groq error check karo aur PDF ko chhote parts mein upload karo.'
                    else:
                        reason = 'Readable text mila, lekin AI ne valid questions return nahi kiye. Groq model/key aur Render logs check karo; book ke chapter-wise chhote parts upload karke try karo.'
                    await status.edit_text(f'⚠️ PDF check complete. Pages: {pages}; readable text: {text_chars} characters; AI chunks: {chunks}.\n{reason}')
                else:
                    await status.edit_text(
                        f'✅ PDF processing complete!\nFile: {doc.file_name}\nPages: {pages}\n'
                        f'AI chunks: {chunks}\nQuestions saved: {count}\nFailed chunks: {failed}\n'
                        'Imported questions ko exam mein use karne se pehle verify kar lena.')
    except Exception as exc:
        log.exception('Document import failed')
        await status.edit_text(f'❌ File processing failed: {str(exc)[:700]}')


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text('⛔ Sirf admin study images upload kar sakta hai.')
        return
    status=await update.effective_message.reply_text('🖼 Image OCR + question generation start...')
    try:
        photo=update.message.photo[-1]
        tg_file=await context.bot.get_file(photo.file_id)
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'study_image.jpg'
            await tg_file.download_to_drive(custom_path=str(path))
            extracted=extract_image_ocr(path)
            if len(extracted.strip())<80:
                await status.edit_text('Image se readable text kam mila. Clear, seedhi aur high-resolution image bhejo; OCR runtime bhi check karo.')
                return
            qs=await generate_questions(extracted,count=PDF_QUESTIONS_PER_CHUNK,filename='Telegram study image')
            saved=sum(1 for q in qs if add_question(q))
            await status.edit_text(f'✅ Image OCR complete. Questions saved: {saved}. Uncertain items /review mein milenge.')
    except Exception as exc:
        log.exception('Photo OCR failed')
        await status.edit_text('❌ Image OCR failed: '+str(exc)[:350])

async def ai_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    mode = context.user_data.get('awaiting_ai')
    if not mode or not update.effective_message or not update.effective_message.text:
        return
    prompt = update.effective_message.text.strip()
    if len(prompt) > 3500:
        await update.effective_message.reply_text('Prompt 3500 characters se chhota rakho.')
        return
    status = await update.effective_message.reply_text('⏳ AI prepare kar raha hai...')
    try:
        answer = await ask_ai(prompt, mode)
        prefix={'teacher':'🤖 AI TEACHER\n\n','flashcards':'🧠 FLASHCARDS\n\n','mindmap':'🗺 MIND MAP\n\n'}.get(mode,'🤖 AI\n\n')
        await status.edit_text(prefix + answer[:3900])
    except Exception as exc:
        log.exception('AI feature failed')
        await status.edit_text('❌ AI request failed: ' + str(exc)[:500])
    finally:
        context.user_data.pop('awaiting_ai', None)

async def daily_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import random
    counts=get_subject_counts()
    if not counts: await update.effective_message.reply_text('Daily quiz ke liye question bank empty hai.'); return
    picked=random.choice(counts); ids=get_questions(picked['exam'],picked['subject'],1)
    if not ids: await update.effective_message.reply_text('Aaj ka question available nahi.'); return
    context.user_data.update({'qids':ids,'score':0,'mock':False,'daily':True,'current_index':0,'current_qid':ids[0],'answered':False})
    q=get_question(ids[0]); opts=json.loads(q['options'])
    kb=[[InlineKeyboardButton(f'{k}. {opts[k]}',callback_data=f'ans:{k}')] for k in 'ABCD']
    await update.effective_message.reply_text(f"📅 DAILY QUIZ • {q['exam']} {q['subject']}\n\n{q['question']}",reply_markup=InlineKeyboardMarkup(kb))

async def wrong_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ids=get_wrong_questions(update.effective_user.id,10)
    if not ids: await update.effective_message.reply_text('🎯 Wrong-answer list empty hai. Pehle quiz attempt karo.'); return
    context.user_data.update({'qids':ids,'score':0,'mock':False,'current_index':0,'current_qid':ids[0],'answered':False})
    q=get_question(ids[0]); opts=json.loads(q['options'])
    kb=[[InlineKeyboardButton(f'{k}. {opts[k]}',callback_data=f'ans:{k}')] for k in 'ABCD']
    await update.effective_message.reply_text(f'🔁 WRONG ANSWER REVISION 1/{len(ids)}\n\n{q["question"]}',reply_markup=InlineKeyboardMarkup(kb))

async def review_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in OWNER_IDS: await update.effective_message.reply_text('⛔ Admin only.'); return
    items=get_review_queue(8)
    if not items: await update.effective_message.reply_text('Review queue empty hai.'); return
    item=items[0]
    kb=[[InlineKeyboardButton('✅ Approve',callback_data=f"review:approve:{item['id']}"),InlineKeyboardButton('🗑 Reject',callback_data=f"review:reject:{item['id']}")]]
    await update.effective_message.reply_text(f"🧐 REVIEW #{item['id']}\n{item['exam']} • {item['subject']}\n{item['chapter']}\n\n{item['question']}",reply_markup=InlineKeyboardMarkup(kb))

async def progress_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p = get_progress(update.effective_user.id)
    await update.effective_message.reply_text(f"📊 Your progress\nAttempted: {p['attempted']}\nCorrect: {p['correct']}\nAccuracy: {p['accuracy']}%")

async def leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows=get_leaderboard(10)
    body='🏅 LEADERBOARD\n\n'+'\n'.join(f"{i+1}. {r['display_name']} — {r['correct']} correct / {r['attempted']} ({r['accuracy']}%)" for i,r in enumerate(rows)) if rows else 'Abhi leaderboard ke liye attempts nahi hain.'
    await update.effective_message.reply_text(body)

async def run_bot():
    if not TOKEN:
        raise RuntimeError('BOT_TOKEN environment variable is missing. Add it in Render Environment.')

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler('start', start))
    app.add_handler(CommandHandler('help', help_cmd))
    app.add_handler(CommandHandler('quiz', quiz_cmd))
    app.add_handler(CommandHandler('livequiz', livequiz_cmd))
    app.add_handler(CommandHandler('chapterquiz', chapterquiz_cmd))
    app.add_handler(CommandHandler('autquiz', autquiz_cmd))
    app.add_handler(CommandHandler('stopquiz', stopquiz_cmd))
    app.add_handler(CommandHandler('progress', progress_cmd))
    app.add_handler(CommandHandler('leaderboard', leaderboard))
    app.add_handler(CommandHandler('wrong', wrong_cmd))
    app.add_handler(CommandHandler('daily', daily_cmd))
    app.add_handler(CommandHandler('review', review_cmd))
    app.add_handler(CommandHandler('addq', addq_cmd))
    app.add_handler(CommandHandler('importjson', import_json_cmd))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.Document.ALL, document_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, ai_text_handler))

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
