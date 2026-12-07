# Glamora AI Wardrobe

## Setup (Windows)

1. Unzip the file: right-click > Extract All. You get a folder with `manage.py` directly inside it. Use this new folder, not an old copy.
2. Open that folder in VS Code, then open the terminal (Ctrl + `) and run these one at a time:
   ```
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py runserver
   ```
   If activate says "running scripts is disabled", run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.
3. Open http://127.0.0.1:8000 and press Ctrl+F5.

Nothing new needs installing: the requirements are the same as before.

Admin login: http://127.0.0.1:8000/admin-panel/login/ (see point 8). Put your Hugging Face tokens and Groq key in `glamora_project/local_secrets.py` (copy `local_secrets.example.py`). That file is kept off GitHub.

## If you added things in your v6 folder

This zip has your database as it was in v5 and v6. If you added clothes or users in your Glamora-v6 (or v5) folder, copy `db.sqlite3` from that folder into this new folder (replace it). Nothing else is needed: there are no database changes in v7.

## What's new in v7

### AI clothing check removed
- Uploads are no longer checked for whether the photo shows clothing. The "is it clothing?" question to the AI and the 80% confidence rule are gone, and so is the message "Invalid image! Please upload an image of clothing only." Any photo is saved to the wardrobe.
- Everything else about uploading is the same as before:
  - the file check: only a real JPG, PNG or WEBP image of up to 5 MB is accepted (a renamed file is still refused);
  - the Groq AI still reads the category, colour, style and pattern of every photo;
  - the photo is stored in the `wardrobe_cloth` table as before.
- If the Groq AI can't be reached (for example when the daily limit is used up), the upload still shows "The AI couldn't read this photo right now", because the tags are needed. This was already the case before v5.
- The admin Back button from v6 and every other feature are unchanged.
- Tests: 97 automatic tests, run with `python manage.py test wardrobe`.

## What's new in v6

### 1. AI check on every clothing upload (removed again in v7)
- Every photo is checked on the server by an AI vision model before anything is saved. The model is Groq's `qwen/qwen3.8-27b`, a pretrained vision-language model that looks at the picture itself, not the file name or extension. Before that, the file is opened and checked as a real JPG, PNG or WEBP image, so a renamed file is refused before the AI is even asked.
- The AI answers two things: is the main subject a wearable garment (shirt, top, trousers, dress, skirt, saree, kurti and so on), and how sure it is, from 0 to 100. The photo is accepted only when the answer is "yes" **and** the confidence is at least 80 (`CLOTHING_MIN_CONFIDENCE` in `wardrobe/ai_utils.py`).
- Anything else is refused: a "no", a missing or unreadable answer, or a "yes" below 80 (a blurry or very dark photo, or a garment too small to make out).
- Refused images: landscapes, animals, food, documents, screenshots, other objects, and accessories (shoes, bags, jewellery, watches, belts, ties, caps, hats, sunglasses, scarves, socks and gloves).
- The message is now exactly **"Invalid image! Please upload an image of clothing only."**, followed by a short hint on what to upload. Nothing is saved and no database row is created.
- If the AI can't be reached (no internet, or Groq's daily limit is used up), the upload is refused as well, with "The AI couldn't read this photo right now", so an unchecked photo is never saved.
- The upload page, the tags and the `wardrobe_cloth` table are unchanged.

### 2. Back button on the admin user page
- A user's details page now has a clear **Back to users** button at the top, in place of the small "All users" link.
- If you searched the user list first, Back returns to the list with the same search still applied.
- The Back button only ever goes to an admin page that exists (the user list or a user's page). Changing the address in the browser can't send it to another site or to an error page.
- The browser's own Back button works too. Admin pages are no longer kept in the browser's cache, so:
  - after you delete a user, going back to their page takes you to the user list with "That user no longer exists." instead of an error page;
  - after you log out, going back takes you to the admin login instead of showing the old page.
- If your admin session ends while you are on a user's page, you land back on that same page after signing in again.
- The dashboard layout, statistics, user table, search, delete popup and admin-only checks are unchanged.

### Tests
- 100 automatic tests (8 new for v6): `python manage.py test wardrobe`.

## What's new in v5

### 1. Admin panel: no activity lists
- The **Recent activity** section is removed from the admin dashboard. The user table now uses the full width.
- A user's page no longer lists what they did (for example "Uploaded a clothing item: White shirt"). It shows their account details and usage counts only.
- Everything else is unchanged: the statistics, the user table, search, the user details, delete with the confirmation popup, and the admin-only checks.
- Activity is still recorded in the database (table `wardrobe_activitylog`, unchanged), because the try-on and deleted-item counts are worked out from it. It is just not shown.

### 2. Only clothing photos can be uploaded (removed in v7)
- Every upload is checked by the Groq vision AI before anything is saved: is the main subject of the photo a wearable garment (shirt, T-shirt, top, kurti, kurta, trousers, jeans, leggings, skirt, shorts, palazzo, dress, saree, suit, blazer, jacket)? Laid flat, on a hanger, on a mannequin or worn by someone is fine.
- Landscapes, animals, food, documents, screenshots, shoes, bags, jewellery and other objects are refused with **"Please upload a valid clothing image."** (in v6 this became "Invalid image! Please upload an image of clothing only.", see above). Nothing is saved, and you can choose another photo straight away (the message disappears as soon as you pick one).
- The check is part of the same AI request that already reads the category and colour, so uploads are not slower. Only a clear "yes, clothing" passes; if the AI's answer is missing or unclear, the photo is refused.
- Tested live: 7 of 7 real wardrobe photos (saree, kurti, top, shirt, pants, jeans, dress) passed, and 8 of 8 other images (2 landscapes, 2 animals, a document page, an app screenshot, a shoe and a plate of food) were refused.

### Also fixed
- **Uploads failing with "The AI couldn't read this photo":** Groq's free plan now refuses any request that does not set a maximum answer length (it assumes 2,048 tokens, more than its limit of 1,000 a minute). The AI requests now ask for at most 200, which is plenty for the short answers. This also fixes the tucked-top check during try-on.
- `python manage.py tag_styles` now waits between photos so it stays inside Groq's per-minute limit. 66 of your 69 items have their style and pattern; run it once more for the last 3.

Your own changes to the Register page and form (name, Gmail, password rules) are kept exactly as you made them.

## What's new in this version (v4)

### 1. Login and Register on separate pages
- Login and Register are now two separate pages. They are never shown together.
- **Get Started** on the home page opens the Login page. Under the login form: "Don't have an account? Register here", which opens the Register page. The Register page links back with "Login here".
- The top bar of the home page now has only the logo and the **Get Started** button (Home, Login and Register are gone). When you are signed in it shows **Dashboard** instead.
- Login itself works exactly as before (same accounts, same passwords, Remember me).

### 2. New home page image
- The picture beside "Everything your wardrobe needs" is now a clothing rail with sage, olive and cream dresses on a deep green wall, matching the Glamora colours. Two small cards float on it ("Sage dress, tagged by AI" and "Excellent match") to show what the app does. It resizes on phones.

### 3. Profile icon
- Every signed-in page shows a plain round profile icon at the top right. Your avatar or face photo is never used for it. Click it for the menu: your name and email, Dashboard, My avatar, Saved looks and Log out (and Admin panel for admins).

### 4. Outfit Suggestions
- The search bar and the occasion buttons (Casual, Work and the rest) are removed. The page now just shows your outfits, best match first.
- Each suggestion is scored with the same rating as Mix & Match (point 7) and shows a one-line reason, e.g. "White and navy is a classic pairing."

### 5. Upload page
- The Category and Description fields are removed. You only choose a photo and press Upload. The AI detects the category, colour, style (casual, smart, ethnic, party, sporty) and pattern (plain or printed) by itself.
- The page now has a phone on the right showing an outfit being tagged and tried on, small chips listing what the AI detects, and light line drawings of clothes in the background. On phones the drawing moves under the form.

### 6. Clothing photos stored in the `wardrobe_cloth` table
- Every clothing photo is now saved **inside the `wardrobe_cloth` table** (column `image_data`, a binary BLOB, with `content_type`), in the same row as its owner (`user_id`), category, colour, style and pattern. Nothing is written to `media/clothes` any more.
- The existing photos were moved into the table when the database was migrated: all 69 of them, none lost. The empty `media/clothes` folder was then removed.
- Photos are shown through a private address (`/clothes/<id>/photo/`) that checks who is signed in, so each user only ever sees their own clothes.
- My Wardrobe, Outfit Suggestions, Mix & Match, Virtual Try-On and Saved Looks all read the photo from the table.
- The Description column was removed (none of your 69 items had one).

### 7. Mix & Match rating (0 to 100)
- Tick two or more pieces and the rating appears straight away. It updates every time you tick or untick something, without reloading the page.
- The score is built from four checks, each shown with its own bar and a short reason:
  - **Colour harmony (35%)**: neutrals, matching tones, colours next to each other or opposite on the colour wheel, and a chart of classic pairs (navy and white, black and red...).
  - **Garment types (25%)**: whether the pieces are worn together (top + bottom, blazer over shirt, kurti with leggings). Two bottoms, or a saree with a top, are capped at 35.
  - **Style (25%)**: whether the styles agree (casual with casual, smart with smart), and two busy prints lose points.
  - **Completeness (15%)**: whether it is a full outfit or still needs a top or bottom.
- Labels: 85+ Excellent match, 72+ Good match, 58+ Fair match, below that Poor match. A short explanation and a "To improve" tip are shown.
- It uses the AI tags of your real items, so the same items always get the same score. Nothing is random.
- On phones a bar at the bottom shows the live score while you pick.

### 8. Admin login and dashboard
- Admin login: **http://127.0.0.1:8000/admin-panel/login/** (separate from the user login). Only admin (staff) accounts can sign in there; a normal user gets "Please enter a correct username and password".
- Use your existing `admin` account. If you don't remember its password, run `python manage.py changepassword admin`. To add another admin: `python manage.py createsuperuser`.
- The dashboard shows: number of users (and new this week), clothing items, virtual try-ons, saved looks, and a table of every user with email, registration date, last login, items, saved looks and try-ons. There is a search box. (In v5 the Recent activity list was removed.)
- Click the eye on a user to see their account details and usage counts. (In v5 the activity list was removed; in v6 a Back button was added.)
- The bin deletes a user after a popup: "Are you sure you want to delete...? Their account, clothes, avatar, saved looks and activity will be permanently deleted." Everything of theirs is removed with the account. Admin accounts cannot be deleted from here.
- Passwords and pictures are never shown in the admin panel. Every admin page checks on the server that you are an admin: a normal user who types the address gets "No access".
- There is one blank account in your database (no username, no email, probably added by hand). It shows as "(blank account)" and you can delete it from the dashboard.
- Activity before v4 was filled in from the dates already saved (sign-ups, uploads, saved looks). Try-ons are counted from v4 onwards.
- Django's own admin is still at `/admin/` as before.

### Also
- **Faster AI tagging:** photos are shrunk to 1024 pixels before they go to the Groq AI. Tagging now takes about a second instead of half a minute, and uses far less of the free daily allowance.
- **Style tags for older clothes:** 66 of your 69 items already have their style and pattern. Run `python manage.py tag_styles` once for the last 3. Until then they are rated from their category, so nothing breaks.
- Tests: 92 automatic tests, run with `python manage.py test wardrobe`.

## How it works (files)

| File | What it does |
|---|---|
| `wardrobe/models.py` | The database tables (Cloth with its photo, PrivateImage, Profile, SavedLook, TryOnQuota, ActivityLog) |
| `wardrobe/ai_utils.py` | The Groq vision AI: tags clothes (category, colour, style, pattern) and checks tucked tops |
| `wardrobe/outfit_rating.py` | The Mix & Match rating: colour, garment type, style and completeness |
| `wardrobe/outfits.py` | Outfit suggestions (ranked by the rating) and saving outfits |
| `wardrobe/admin_panel.py` | The admin login and dashboard, with the admin-only checks and the Back button's safe target |
| `wardrobe/tryon_ai.py` | The garment rules and the try-on: FASHN for every garment, FLUX.2 klein for sarees and for untucking tops |
| `wardrobe/garment_prep.py` | Removes busy backgrounds from garment photos before the try-on |
| `wardrobe/tryon_limit.py` | The 5-per-24-hours try-on limit |
| `wardrobe/private_media.py` | Stores and serves the private pictures |
| `wardrobe/avatar_ai.py`, `face_utils.py` | Builds the avatar from the base model and the user's face |
| `wardrobe/management/commands/tag_styles.py` | `python manage.py tag_styles`: adds style and pattern to older clothes |
| `wardrobe/templates/wardrobe/` | The pages; `login.html` and `register.html` are separate, `admin/` holds the admin pages |
| `wardrobe/static/wardrobe/css/glamora.css`, `js/glamora.js` | The whole design and all interactions, in one file each |
| `wardrobe/tests.py` | 97 tests: `python manage.py test wardrobe` |

## Things to know

- **Try-on limit for a demo:** in Django's admin (`/admin/`), open "Try-on allowances", tick a user and choose "Give back all try-on attempts". The limit is `TRYON_DAILY_LIMIT = 5` in `settings.py`.
- **Groq limits:** the clothes AI runs on Groq's free plan: 200,000 tokens a day and about 8,000 a minute for the vision model. That is roughly 75 to 130 uploads a day and about 5 a minute. If a limit is reached, an upload says the AI couldn't read the photo; wait a minute (or, for the daily limit, a few hours) and try again.
- **Hugging Face daily limit:** the try-on runs on free Hugging Face servers, and a free account only gets a few GPU minutes a day. A top plus a bottom uses two items' worth, and the quality setting uses a little more per item than before. When it runs out, the app says so, and it resets 24 hours after the first use. This is separate from Glamora's own 5-a-day limit, and all users share your one token. For a demo, keep some runs for the presentation. Hugging Face PRO (paid) gives far more.
- Each item takes about 20 to 40 seconds, plus about 10 seconds when a tucked-in top has to be untucked, so a top plus a bottom takes about 1 to 2 minutes. Untucking uses one extra short run of the daily Hugging Face allowance, only when it is needed.
- The saree drape comes from an image-editing AI, so it can vary between runs. If one comes out wrong, run it again.
- Hair comes from the base model, because only the face changes.
