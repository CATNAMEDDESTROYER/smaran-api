# smaran-api

Flask backend for Smaran, an Android app that helps caregivers manage reminders and memories for elders. I put this in front of Supabase instead of connecting the Android app directly so no database keys live on the client.

Android repo: https://github.com/CATNAMEDDESTROYER/SMARAN  
Live URL (Render): https://smaran-api-hwsc.onrender.com  
Health check:(Render's free tier sleeps when idle, so the first request can take 30-60 seconds to wake up.)*

## What it runs on
- Python, Flask, Flask-CORS, Gunicorn
- Supabase (PostgreSQL + Auth via `supabase-py`)
- Custom SMTP for 6-digit email verification codes (`{{ .Token }}` template)
- Hosted on Render

## Endpoints

Health
- `GET /health` - basic status check

Auth (no token needed)
- `POST /api/auth/signup` - creates an account and sends a 6-digit email code
- `POST /api/auth/verify` - checks the 6-digit code (`email`, `code`) and returns session tokens
- `POST /api/auth/resend` - sends a fresh verification code
- `POST /api/auth/login` - signs in with email and password
- `POST /api/auth/refresh` - swaps a `refresh_token` for a new session

Account and profiles (requires `Authorization: Bearer <access_token>`)
- `GET /api/me` - returns the signed-in user, caregiver profile, and linked elders
- `POST /api/me/setup` - first-time setup for the caregiver profile and first elder
- `POST /api/me/elders` - adds another elder linked to the caregiver
- `POST /api/profiles` - creates/updates a caregiver profile or adds an elder

Reminders (requires Bearer token)
- `GET /api/users/<user_id>/reminders` - lists reminders for an elder
- `POST /api/reminders` - creates a reminder (`user_id`, `title`, `scheduled_at`, optional `notes`)
- `PATCH /api/reminders/<reminder_id>` - updates `title`, `notes`, `scheduled_at`, or `is_completed`
- `DELETE /api/reminders/<reminder_id>` - deletes a reminder

Memories (requires Bearer token)
- `GET /api/users/<user_id>/memories` - lists memories for an elder
- `POST /api/memories` - creates a memory (`user_id`, `title`, optional `description`, `media_url`)

## Database tables
- `profiles` - holds both caregiver and elder rows; caregivers have `auth_user_id` pointing to `auth.users`
- `caregiver_links` - connects each `caregiver_id` to their elder `user_id` (unique pair)
- `reminders` - scheduled reminders tied to an elder's `user_id`
- `memories` - saved notes/memories and optional `media_url` per elder

## A few notes on how it's built
- Auth calls spin up a separate Supabase client per request so a user signing in never mutates the main `service_role` client used for database queries.
- Every reminder and memory route verifies the caller's JWT and checks `caregiver_links` first, so one caregiver can't pull or edit someone else's data.
- Blank phone numbers are converted to `None` (`null` in JSON) before inserting so multiple accounts leaving it empty don't hit the unique constraint on `phone`.
- Signups use a 6-digit email OTP code instead of confirmation links since it's smoother inside a mobile app.

## Run it locally

```bash
git clone [https://github.com/CATNAMEDDESTROYER/smaran-api.git](https://github.com/CATNAMEDDESTROYER/smaran-api.git)
cd smaran-api
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Add a `.env` file in the project root:

```env
SUPABASE_URL=your_supabase_project_url
SUPABASE_SECRET_KEY=your_supabase_service_role_key
```

Start the dev server (runs on port 5000):

```bash
python app.py
```

On Render it runs with:

```bash
gunicorn app:app
```

## Still left to build
- Forgot password flow using the same 6-digit email code
- Uploading memory photos straight to Supabase Storage instead of passing URLs
- Moving off personal Gmail SMTP to a proper transactional email service
- Enabling Row Level Security (RLS) policies in Supabase
