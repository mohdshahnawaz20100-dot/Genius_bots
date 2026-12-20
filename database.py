import os, sqlite3, json
from pathlib import Path
DB_PATH=os.getenv('DB_PATH','data/genius_quiz.db')

def conn():
    Path(DB_PATH).parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB_PATH); c.row_factory=sqlite3.Row; return c

def init_db():
    with conn() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS questions (id INTEGER PRIMARY KEY AUTOINCREMENT, exam TEXT NOT NULL, subject TEXT NOT NULL, chapter TEXT DEFAULT '', question TEXT NOT NULL, options TEXT NOT NULL, answer TEXT NOT NULL, explanation TEXT DEFAULT '', source TEXT DEFAULT '', year TEXT DEFAULT '')''')
        c.execute('''CREATE TABLE IF NOT EXISTS attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id INTEGER NOT NULL, correct INTEGER NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        for col,typ,default in [('source_type','TEXT',"'manual'"),('needs_review','INTEGER','0')]:
            try: c.execute(f'ALTER TABLE questions ADD COLUMN {col} {typ} DEFAULT {default}')
            except sqlite3.OperationalError: pass
        try: c.execute('ALTER TABLE attempts ADD COLUMN display_name TEXT DEFAULT "Student"')
        except sqlite3.OperationalError: pass
        c.execute('CREATE INDEX IF NOT EXISTS idx_questions_exam_subject ON questions(exam,subject)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_questions_chapter ON questions(exam,subject,chapter,needs_review)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id)')

def add_question(q):
    for k in ('exam','subject','question','options','answer'):
        if k not in q: raise ValueError('Missing field: '+k)
    opts=q['options']
    if not isinstance(opts,dict) or set(opts)!={'A','B','C','D'}: raise ValueError('options must contain A, B, C, D')
    ans=str(q['answer']).upper()
    if ans not in 'ABCD' or len(ans)!=1: raise ValueError('answer must be A/B/C/D')
    with conn() as c:
        exists=c.execute('SELECT id FROM questions WHERE exam=? AND subject=? AND chapter=? AND question=?',(str(q['exam']).upper(),str(q['subject']).title(),str(q.get('chapter','')),q['question'])).fetchone()
        if exists: return False
        c.execute('INSERT INTO questions(exam,subject,chapter,question,options,answer,explanation,source,year,source_type,needs_review) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
          (str(q['exam']).upper(),str(q['subject']).title(),q.get('chapter',''),q['question'],json.dumps(opts,ensure_ascii=False),ans,q.get('explanation',''),q.get('source',''),str(q.get('year','')),q.get('source_type','manual'),int(q.get('needs_review',0))))
    return True

def get_questions(exam,subject,limit=10,chapter=None):
    with conn() as c:
        sql='SELECT id FROM questions WHERE exam=? AND subject=? AND needs_review=0'
        args=[exam.upper(),subject.title()]
        if chapter:
            sql += ' AND LOWER(TRIM(chapter))=LOWER(TRIM(?))'
            args.append(str(chapter))
        if limit==-1: rows=c.execute(sql+' ORDER BY RANDOM()',tuple(args)).fetchall()
        else: rows=c.execute(sql+' ORDER BY RANDOM() LIMIT ?',tuple(args+[max(1,int(limit))])).fetchall()
        return [r['id'] for r in rows]

def get_chapter_counts(exam, subject):
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT chapter, COUNT(*) AS count FROM questions WHERE exam=? AND subject=? AND needs_review=0 AND TRIM(chapter)<>'' GROUP BY chapter ORDER BY chapter COLLATE NOCASE",
            (exam.upper(), subject.title()))]

def get_question(qid):
    if not qid:return None
    with conn() as c:
        r=c.execute('SELECT * FROM questions WHERE id=?',(qid,)).fetchone(); return dict(r) if r else None

def record_answer(user_id,question_id,correct,display_name='Student'):
    with conn() as c:c.execute('INSERT INTO attempts(user_id,question_id,correct,display_name) VALUES(?,?,?,?)',(user_id,question_id,int(correct),display_name or 'Student'))

def get_progress(user_id):
    with conn() as c:r=c.execute('SELECT COUNT(*) attempted,COALESCE(SUM(correct),0) correct FROM attempts WHERE user_id=?',(user_id,)).fetchone()
    a,co=int(r['attempted']),int(r['correct']);return {'attempted':a,'correct':co,'accuracy':round(co*100/a,1) if a else 0}

def get_subject_counts():
    with conn() as c:return [dict(r) for r in c.execute('SELECT exam,subject,COUNT(*) count FROM questions GROUP BY exam,subject')]

def get_leaderboard(limit=10):
    with conn() as c:return [dict(r) for r in c.execute('SELECT user_id,MAX(display_name) display_name,COUNT(*) attempted,SUM(correct) correct,ROUND(100.0*SUM(correct)/COUNT(*),1) accuracy FROM attempts GROUP BY user_id ORDER BY correct DESC,accuracy DESC,attempted DESC LIMIT ?',(limit,))]

def get_wrong_questions(user_id,limit=10):
    with conn() as c:return [r['question_id'] for r in c.execute('SELECT question_id,MAX(id) last_id FROM attempts WHERE user_id=? AND correct=0 GROUP BY question_id ORDER BY last_id DESC LIMIT ?',(user_id,limit))]


def get_review_queue(limit=10):
    with conn() as c:return [dict(r) for r in c.execute('SELECT id,exam,subject,chapter,question FROM questions WHERE needs_review=1 ORDER BY id DESC LIMIT ?',(limit,))]

def review_question(qid, approve=True):
    with conn() as c:
        if approve: c.execute('UPDATE questions SET needs_review=0 WHERE id=?',(qid,))
        else: c.execute('DELETE FROM questions WHERE id=? AND needs_review=1',(qid,))


def reassign_source_chapter(source, exam, subject, chapter):
    """Move previously imported rows from this exact source into its canonical chapter."""
    with conn() as c:
        cur = c.execute(
            'UPDATE questions SET chapter=? WHERE source=? AND exam=? AND subject=?',
            (str(chapter).strip(), str(source), str(exam).upper(), str(subject).title())
        )
        return cur.rowcount
        
