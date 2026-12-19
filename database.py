import os
import sqlite3
import json
from pathlib import Path

# Render Free has no persistent disk. If DB_PATH is set to an inaccessible
# mount (for example /var/data), use a writable app-local SQLite path instead.
_DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "genius_quiz.db"


def _writable_database_path():
    configured = os.getenv("DB_PATH", "").strip()
    candidate = Path(configured).expanduser() if configured else _DEFAULT_DB_PATH

    if not candidate.is_absolute():
        candidate = Path(__file__).resolve().parent / candidate

    try:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        probe = candidate.parent / ".genius_quiz_write_test"
        with probe.open("a", encoding="utf-8"):
            pass
        probe.unlink(missing_ok=True)
        return str(candidate)
    except OSError:
        _DEFAULT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        return str(_DEFAULT_DB_PATH)


DB_PATH = _writable_database_path()


def conn():
    global DB_PATH
    try:
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(DB_PATH, timeout=30)
    except (PermissionError, OSError, sqlite3.OperationalError):
        DB_PATH = str(_DEFAULT_DB_PATH)
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(DB_PATH, timeout=30)

    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exam TEXT NOT NULL,
            subject TEXT NOT NULL,
            chapter TEXT DEFAULT '',
            question TEXT NOT NULL,
            options TEXT NOT NULL,
            answer TEXT NOT NULL,
            explanation TEXT DEFAULT '',
            source TEXT DEFAULT '',
            year TEXT DEFAULT ''
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL,
            correct INTEGER NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_questions_exam_subject ON questions(exam, subject)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id)")


def add_question(q):
    required = ["exam", "subject", "question", "options", "answer"]
    missing = [key for key in required if key not in q]
    if missing:
        raise ValueError("Missing fields: " + ", ".join(missing))

    options = q["options"]
    if not isinstance(options, dict) or set(options) != {"A", "B", "C", "D"}:
        raise ValueError("options must contain exactly A, B, C, D")

    answer = str(q["answer"]).strip().upper()
    if answer not in {"A", "B", "C", "D"}:
        raise ValueError("answer must be A, B, C or D")

    with conn() as c:
        exam = str(q["exam"]).upper()
        subject = str(q["subject"]).title()
        question = str(q["question"]).strip()
        source = str(q.get("source", "")).strip()
        duplicate = c.execute(
            """SELECT id FROM questions
            WHERE exam=? AND subject=? AND question=? AND source=? LIMIT 1""",
            (exam, subject, question, source),
        ).fetchone()
        if duplicate:
            return False
        c.execute(
            """INSERT INTO questions
            (exam, subject, chapter, question, options, answer,
             explanation, source, year)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                exam, subject, q.get("chapter", ""), question,
                json.dumps(options, ensure_ascii=False), answer,
                q.get("explanation", ""), source,
                str(q.get("year", "")),
            ),
        )
        return True


def get_questions(exam, subject, limit=10):
    with conn() as c:
        rows = c.execute(
            """SELECT id FROM questions
            WHERE exam=? AND subject=?
            ORDER BY RANDOM() LIMIT ?""",
            (str(exam).upper(), str(subject).title(), int(limit)),
        ).fetchall()
        return [row["id"] for row in rows]


def get_question(qid):
    if not qid:
        return None
    with conn() as c:
        row = c.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
        return dict(row) if row else None


def record_answer(user_id, question_id, correct):
    with conn() as c:
        c.execute(
            "INSERT INTO attempts(user_id, question_id, correct) VALUES (?, ?, ?)",
            (user_id, question_id, int(bool(correct))),
        )


def get_progress(user_id):
    with conn() as c:
        row = c.execute(
            """SELECT COUNT(*) AS attempted, COALESCE(SUM(correct), 0) AS correct
            FROM attempts WHERE user_id=?""",
            (user_id,),
        ).fetchone()

    attempted, correct = int(row["attempted"]), int(row["correct"])
    return {
        "attempted": attempted,
        "correct": correct,
        "accuracy": round(correct * 100 / attempted, 1) if attempted else 0,
    }


def get_subject_counts():
    with conn() as c:
        rows = c.execute(
            "SELECT exam, subject, COUNT(*) AS count FROM questions GROUP BY exam, subject"
        ).fetchall()
        return [dict(row) for row in rows]
        
