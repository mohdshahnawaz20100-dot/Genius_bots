import os, sqlite3, json
from pathlib import Path
DB_PATH = os.getenv('DB_PATH', 'data/genius_quiz.db')

def conn():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with conn() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS questions (id INTEGER PRIMARY KEY AUTOINCREMENT, exam TEXT NOT NULL, subject TEXT NOT NULL, chapter TEXT DEFAULT '', question TEXT NOT NULL, options TEXT NOT NULL, answer TEXT NOT NULL, explanation TEXT DEFAULT '', source TEXT DEFAULT '', year TEXT DEFAULT '')''')
        c.execute('''CREATE TABLE IF NOT EXISTS attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id INTEGER NOT NULL, correct INTEGER NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('CREATE INDEX IF NOT EXISTS idx_questions_exam_subject ON questions(exam, subject)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id)')

def add_question(q):
    required = ['exam','subject','question','options','answer']
    missing = [k for k in required if k not in q]
    if missing: raise ValueError('Missing fields: ' + ', '.join(missing))
    options = q['options']
    if not isinstance(options, dict) or set(options.keys()) != {'A','B','C','D'}: raise ValueError('options must contain exactly A, B, C, D')
    answer = str(q['answer']).upper()
    if answer not in 'ABCD' or len(answer) != 1: raise ValueError('answer must be A, B, C or D')
    with conn() as c:
        c.execute('INSERT INTO questions(exam,subject,chapter,question,options,answer,explanation,source,year) VALUES(?,?,?,?,?,?,?,?,?)', (str(q['exam']).upper(), str(q['subject']).title(), q.get('chapter',''), q['question'], json.dumps(options, ensure_ascii=False), answer, q.get('explanation',''), q.get('source',''), str(q.get('year',''))))
    return True

def get_questions(exam, subject, limit=10):
    with conn() as c:
        rows = c.execute('SELECT id FROM questions WHERE exam=? AND subject=? ORDER BY RANDOM() LIMIT ?', (exam.upper(), subject.title(), limit)).fetchall()
        return [r['id'] for r in rows]

def get_question(qid):
    if not qid: return None
    with conn() as c:
        r = c.execute('SELECT * FROM questions WHERE id=?', (qid,)).fetchone()
        return dict(r) if r else None

def record_answer(user_id, question_id, correct):
    with conn() as c: c.execute('INSERT INTO attempts(user_id,question_id,correct) VALUES(?,?,?)', (user_id, question_id, int(correct)))

def get_progress(user_id):
    with conn() as c:
        r = c.execute('SELECT COUNT(*) attempted, COALESCE(SUM(correct),0) correct FROM attempts WHERE user_id=?', (user_id,)).fetchone()
    attempted, correct = int(r['attempted']), int(r['correct'])
    return {'attempted':attempted, 'correct':correct, 'accuracy':round(correct*100/attempted,1) if attempted else 0}

def get_subject_counts():
    with conn() as c: return [dict(r) for r in c.execute('SELECT exam,subject,COUNT(*) count FROM questions GROUP BY exam,subject')]
