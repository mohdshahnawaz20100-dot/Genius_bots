# GENIUS_QUIZ

Files: bot.py, database.py, ai_engine.py, pdf_reader.py, requirements.txt.

Render Build Command: `pip install -r requirements.txt`
Render Start Command: `python3 bot.py`
Required Environment: BOT_TOKEN, OWNER_IDS. GROQ_API_KEY enables AI Teacher, Flashcards and PDF MCQ extraction.

Features: NEET/JEE practice quiz, live group question (5-minute expiry), subject mock mode (up to 20 questions), AI Teacher, AI flashcards, PDF/JSON import, personal progress and owner question-bank panel.

Limitations: AI answers require a valid Groq key and should be checked against trusted study material. Mock mode currently selects up to 20 questions but does not enforce a timed exam. Leaderboard, OMR, institute accounts, OCR for scanned PDFs, and scheduled revision are not implemented in this build. Telegram Bot API file download limit is typically around 20 MB. Render Free local storage can reset on redeploy/restart.
