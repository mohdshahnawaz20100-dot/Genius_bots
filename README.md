# GENIUS_QUIZ

A separate Telegram quiz bot starter for NEET/JEE practice. It uses Telegram Bot API via python-telegram-bot, SQLite, JSON question import, text-based PDF extraction, and optional Groq-powered draft MCQ generation.

## Render setup
1. Create a new Telegram bot with `@BotFather` and copy its token.
2. Upload these files to a new GitHub repository.
3. Create a Render Background Worker (recommended for polling) connected to that repository.
4. Build command: `pip install -r requirements.txt`
5. Start command: `python bot.py`
6. Add environment variables: `BOT_TOKEN`, `OWNER_IDS`. Add `GROQ_API_KEY` only if using AI PDF generation.
7. For persistent progress, attach a Render persistent disk and set `DB_PATH` to a path on that disk, e.g. `/var/data/genius_quiz.db`.

## Add questions
Send `/addq` followed by one JSON object, or send a `.json` file to the bot as an admin. Example:

```json
{
  "exam": "NEET",
  "subject": "Physics",
  "chapter": "Units and Measurements",
  "question": "Which of the following is an SI base quantity?",
  "options": {"A":"Force", "B":"Pressure", "C":"Length", "D":"Energy"},
  "answer": "C",
  "explanation": "Length is an SI base quantity; the others are derived quantities.",
  "source": "Practice"
}
```

A JSON upload may contain one question object or a list of question objects. PDF uploads are text-extracted and sent to Groq to create draft questions. AI-generated questions must be reviewed against the source before being used for exam preparation. Scanned PDFs need OCR, which is not included in this first build.

## Important
- This project does not include a pirated or preloaded copy of commercial books/PYQ compilations. Upload material you have the right to use, or import independently prepared question data.
- The initial version provides subject-wise quizzes and progress. Chapter filters, timed tests, negative marking, leaderboards, and a full admin dashboard can be added in the next development phase.
- Keep bot tokens and API keys private. Never commit `.env` or tokens to GitHub.
