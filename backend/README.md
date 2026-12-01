# Quizzz

Upload your syllabus and past questions as images, let an AI vision model extract the topics, then generate and take MCQ quizzes, see topic-wise strengths and weaknesses, and re-practise the questions you got wrong.

Stack: Flask, MySQL, vanilla JavaScript, Chart.js (bundled, no CDN). The AI key stays on the server and is never sent to the browser.

---

## 1. Prerequisites (Windows)

| Needed | Check with |
|---|---|
| Python 3.10+ | `python --version` |
| MySQL 8 (server running) | `mysql --version` |
| An API key for an OpenAI-compatible vision model (Gemini free tier works) | see section 4 |

## 2. Install

Open PowerShell **in the `backend` folder** (in File Explorer: open `backend`, click the address bar, type `powershell`, Enter).

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
notepad .env
```

If PowerShell refuses to run `Activate.ps1`: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then retry.

## 3. Create the database

In the MySQL command line (`mysql -u root -p`):

```sql
CREATE DATABASE quizforge CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'quizuser'@'localhost' IDENTIFIED BY 'your-password';
GRANT ALL PRIVILEGES ON quizforge.* TO 'quizuser'@'localhost';
FLUSH PRIVILEGES;
```

Then, back in PowerShell (do **not** use `mysql < schema.sql`; PowerShell does not support `<`):

```powershell
python init_db.py
```

`init_db.py` creates all 10 tables from the models. `schema.sql` is the same schema as plain SQL for reference.

## 4. Configure `.env`

| Variable | What to put |
|---|---|
| `SECRET_KEY` | `python -c "import secrets; print(secrets.token_hex(32))"` and paste the result. The app will not start without it. |
| `DB_URL` | `mysql+pymysql://quizuser:PASSWORD@localhost:3306/quizforge?charset=utf8mb4`. URL-encode special characters in the password (`@` -> `%40`, `:` -> `%3A`, `/` -> `%2F`, `#` -> `%23`). |
| `AI_API_KEY` | Your key, no quotes, no spaces. |
| `AI_API_BASE_URL`, `AI_MODEL` | Gemini: `https://generativelanguage.googleapis.com/v1beta/openai` and e.g. `gemini-2.5-flash-lite` (more free quota than Flash). OpenAI: `https://api.openai.com/v1` and `gpt-4o-mini`. |
| `HOST` | `127.0.0.1` = only this PC. `0.0.0.0` = other devices on your Wi-Fi (see section 7). |
| `PORT` | Default 5001. |
| `ALLOW_REGISTRATION` | Set to `0` after you have created your account(s). The first account can always be created. |
| `UPLOAD_DIR` | **Move it out of OneDrive**, e.g. `C:\quizforge-data\uploads`. OneDrive syncing/locking files while the app writes them causes random upload errors. The project folder itself is better outside OneDrive too. |

Check everything in one go:

```powershell
python check_setup.py
```

It tests the config, database connection, tables, upload folder, log folder, and prints what to fix. `python check_ai.py` tests only the AI key.

## 5. Run

```powershell
python serve.py
```

Open http://localhost:5001 (or your `PORT`). Create an account on the Register page. Or double-click `start_quizforge.bat`, which starts the same server and keeps the window open if it crashes.

`serve.py` uses **waitress** (a production server that works on Windows). `python run.py` is the Flask development server; use it only for debugging.

Health check: http://localhost:5001/healthz returns `{"status":"ok"}` when the app and database are reachable.

Logs: `logs\quizforge.log` (rotating). Errors the user sees are short; the full detail is in this file.

### Start automatically when Windows starts (optional)

Run PowerShell **as Administrator**, adjusting the path:

```powershell
schtasks /Create /TN "Quizzz" /SC ONLOGON /RL LIMITED /TR "\"D:\path\to\backend\start_quizforge.bat\""
```

Remove with `schtasks /Delete /TN "Quizzz" /F`.

## 6. Backups

```powershell
python backup.py
```

Creates `backups\quizforge-YYYYMMDD-HHMMSS\` containing a `mysqldump` of the database and a zip of the uploads, and keeps the newest `BACKUP_KEEP` (default 14). The DB password is passed to `mysqldump` through an environment variable, not on the command line. If `mysqldump.exe` is not found, set `MYSQLDUMP` in `.env`.

Daily at 02:00 (Administrator PowerShell):

```powershell
schtasks /Create /TN "Quizzz backup" /SC DAILY /ST 02:00 /TR "\"D:\path\to\backend\.venv\Scripts\python.exe\" \"D:\path\to\backend\backup.py\""
```

Restore: `mysql -u quizuser -p quizforge < dump.sql` in **cmd.exe** (not PowerShell), and unzip the uploads zip into `UPLOAD_DIR`. Set `BACKUP_DIR` to another drive; a backup on the same disk does not survive a disk failure.

## 7. Using it from your phone / other devices

1. Set `HOST=0.0.0.0` in `.env`, restart.
2. Find the PC's address with `ipconfig` (IPv4 Address, e.g. `192.168.1.20`).
3. Allow the port in Windows Firewall when prompted (Private networks only).
4. Open `http://192.168.1.20:5001` on the other device.

This is plain HTTP. Do not expose it to the internet this way. If you ever do, put a reverse proxy with HTTPS in front and set `SESSION_COOKIE_SECURE=1`. Set `ALLOW_REGISTRATION=0` first.

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `Access denied for user ... (1045)` | `DB_URL` user/password does not match MySQL, or the password has unencoded special characters. Run `python check_setup.py`. |
| `Address already in use` / port busy | Another copy is running (or another program uses the port). Close the old window or change `PORT`. |
| `.env` changes seem ignored | A Windows environment variable with the same name overrides nothing when empty, but a non-empty one wins. Check `echo $env:AI_API_KEY`; remove it or restart the terminal. Always restart `serve.py` after editing `.env`. |
| "AI key missing or invalid" | Re-copy the whole key into `AI_API_KEY`, restart, run `python check_ai.py`. |
| "rate limit or quota reached" (429) | Free-tier limit. Wait a few minutes, use a Flash-Lite model, or generate fewer questions. Questions already written are kept when a quiz stops partway. |
| "CSRF token missing/expired" | The page was open for a long time (the token expires with the session). Reload the page. |
| Quiz shows fewer questions than requested | The AI repeatedly returned invalid or duplicate questions. Try again, or pick more topics. |
| Uploads fail randomly | The upload folder is inside OneDrive. Move `UPLOAD_DIR` out of it. |

## 9. Tests

From `backend` with the venv active. They use a throwaway SQLite database and a fake AI provider, so they need no MySQL and no API key and never touch your data.

```powershell
python -m tests.test_stage1
python -m tests.test_stage2
python -m tests.test_stage3
python -m tests.test_stage4
python -m tests.test_stage5
python -m tests.test_stage6
python -m tests.test_stage7
```

Browser tests (need `pip install playwright` then `playwright install chromium`): `python -m tests.ui_stage4`, `ui_stage5`, `ui_stage6`. Accessibility audit with axe-core: download `axe.min.js` (npm package `axe-core`) and run `set AXE_JS=path\to\axe.min.js` then `python -m tests.a11y_stage7`.

## 10. Rules you can change

In `app/config.py` (one place): `STRONG_THRESHOLD = 75`, `AVERAGE_THRESHOLD = 50`. Strong >= 75%, Average 50-74%, Weak < 50%. Questions per AI call: `GEN_BATCH_SIZE`.

## 11. Security summary

- Passwords hashed (werkzeug); session cookies HttpOnly, SameSite=Lax; CSRF token on every state-changing request.
- Every record is owned by a user; accessing someone else's record returns 404, not 403.
- Uploads: type checked by actually decoding the image, size limit, random stored names, served only to the owner.
- Strict Content-Security-Policy (scripts only from the site itself), `X-Content-Type-Options`, `X-Frame-Options`, `no-store` on pages and API.
- AI output is untrusted: strictly validated (4 distinct options, integer `correct_index` 0-3, explanation), never rendered as HTML.
- Rate limits on login/register, analysis and generation.
- Secrets only in `.env` (never committed, never sent to the browser).

## 12. Endpoints

Pages (all need login except login/register):

| Method | Path | Purpose |
|---|---|---|
| GET | `/auth/register`, `/auth/login` | Account pages (POST submits) |
| POST | `/auth/logout` | Log out |
| GET | `/` | Dashboard |
| GET | `/upload` | Upload page (Syllabus / Questions zones) |
| GET | `/analysis/<id>` | Confirm/edit extracted topics |
| GET | `/quiz/new` | Choose topics, difficulty, count |
| GET | `/quiz/<id>` | Take a quiz |
| GET | `/attempts/<id>` | Result, topic table, chart, review |
| GET | `/revisit` | Wrong-answer revisit list and practice |
| GET | `/library` | Saved quizzes |
| GET | `/healthz` | Health check (no login) |

API (JSON; POST/PUT/DELETE need the `X-CSRFToken` header):

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/api/uploads` | List / upload images (`zone` = syllabus or questions) |
| GET | `/api/uploads/<id>/file` | Download own upload |
| DELETE | `/api/uploads/<id>`, `/api/uploads` | Delete one / all own uploads |
| POST | `/api/analyze` | Run AI analysis on uploads |
| GET | `/api/analyses/<id>` | Analysis result and topics |
| PUT | `/api/topics` | Save edited/selected topics |
| GET | `/api/topics?analysis_id=` | Topics available for quizzes |
| POST | `/api/quizzes/generate` | Generate a quiz (5-50 questions, difficulty) |
| GET | `/api/quizzes?q=&topic=` | Library list, search and filter |
| GET | `/api/quizzes/<id>` | Quiz questions (no answers) |
| DELETE | `/api/quizzes/<id>` | Delete quiz and its history |
| POST | `/api/quizzes/<id>/attempts` | Submit answers (optional `count_unanswered_as_wrong`, default false) |
| GET | `/api/quizzes/<id>/attempts` | Attempt history |
| GET | `/api/attempts/<id>` | Score, topic stats, review, focus list |
| GET | `/api/revisit?status=&topic=&difficulty=` | Revisit items with filter facets |
| POST | `/api/revisit/<id>/status` | Mark active / resolved |
| GET | `/api/revisit/session?limit=&topic_id=&difficulty=&question_id=` | Build a practice round (1-100) |
| POST | `/api/revisit/attempt` | Grade a practice round (server-side) |

## 13. Known limitations (honest list)

- **AI correctness is not verified.** Only the structure of generated questions is validated. The AI can choose a wrong "correct" answer or misread a blurry image. Skim important quizzes; the explanation shown after each answer helps you spot errors.
- **Topic extraction quality depends on image quality and the model.** Always check the confirm-topics screen.
- **Free-tier AI limits.** Gemini's free tier has small daily/per-minute quotas; 50-question quizzes use about 5 calls. Free-tier prompts may be used by the provider to improve their models, and your uploaded images are sent to the provider. Do not upload anything confidential.
- **Revisit practice rounds are not stored as attempts.** They update the revisit list (correct -> resolved), but do not appear in a quiz's attempt history.
- **Library search covers quiz title, unit and topic names, not question text.**
- **"Retake all wrong" is capped at 100 questions** per round.
- **Unanswered questions are not counted as wrong by default** (and so don't enter Revisit) unless you tick the option on the quiz submit/result screen.
- **Rate limiter is in memory, per process.** It resets when the server restarts; fine for one machine, not for multiple servers.
- **HTTP only.** HTTPS needs a reverse proxy.
- **Single machine.** Uploads live on local disk and are not shared between servers. Back up with `backup.py`.
- **Not tested against a real MySQL server in my build environment.** Tests ran on SQLite; `schema.sql` and models were cross-checked column by column, but run `check_setup.py` on your machine and report anything odd.
- Basic accounts only: no password reset or email verification.
