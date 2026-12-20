# GENIUS_QUIZ — Render Telegram Bot

## Features in this build
- NEET and JEE subject-wise practice, 20-question subject mock tests, and 5-minute group live quiz.
- PDF/notes text extraction and AI-created original practice MCQs from theory.
- When source material has a question without options, AI is instructed to create four options (A-D) and one correct answer.
- AI Teacher, revision flashcards, text mind maps, daily quiz command, progress, wrong-answer revision, leaderboard.
- Admin question import, question-bank dashboard, and review queue for questions marked uncertain.
- Scanned-PDF/image OCR is optional and needs Tesseract installed in the host environment.

## Render setup
- Build Command: `pip install -r requirements.txt`
- Start Command: `python3 bot.py`
- Root Directory: blank if these files are in repository root.
- Add environment variables:
  - `BOT_TOKEN` — Telegram bot token
  - `OWNER_IDS` — comma-separated Telegram numeric user IDs of admins
  - `GROQ_API_KEY` — Groq API key for AI features
  - `GROQ_MODEL` — optional; default `openai/gpt-oss-120b` (change if your Groq account/model availability differs)
  - `DB_PATH` — optional; default local `data/genius_quiz.db`
  - `PDF_CHUNK_CHARS` — optional; default 3000
  - `PDF_QUESTIONS_PER_CHUNK` — optional; default 3
  - `PDF_CHUNK_PAUSE_SECONDS` — optional; default 1

Keep existing secret values private. Do not put `.env`, API keys, bot token, or database credentials in GitHub.

## Commands
- `/start`, `/help`, `/quiz`, `/livequiz`
- `/progress`, `/leaderboard`, `/daily`, `/wrong`
- Admin: `/addq`, `/importjson`, `/review`

## Important limits
- Telegram Bot API file download is limited to about 20 MB per file for ordinary cloud Bot API downloads. Split larger PDFs into smaller parts.
- OCR needs both the Python packages and the system Tesseract binary. `apt.txt` requests `tesseract-ocr` on hosts that support Render's apt package manifest; verify the Render build log. If OCR is unavailable, text-based PDFs still work.
- Render Free filesystem is ephemeral. SQLite data can be lost on restart/redeploy; durable storage requires a supported persistent disk or external database.
- AI-generated questions may contain mistakes. Uncertain items are marked for owner review; verify educational answers against trusted course material.
- For copyright safety, the generator creates original questions from source concepts rather than copying entire copyrighted question banks.
- This package is syntax-checked and locally smoke-tested. It has not been live-tested with your Telegram token, Groq key, or Render service.
