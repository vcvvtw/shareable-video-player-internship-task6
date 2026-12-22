# Shareable HTML5 Video Player with Obfuscated Links

Flask + Apache (`mod_wsgi`) + PostgreSQL 16 service extending the Task 1/3/5 stack with opaque HMAC-SHA256 shareable watch links, a native HTML5 `<video>` player, watched-duration tracking (`video_opened`), and a static end screen.

## Setup

1. Copy `.env.example` to `.env` and set a strong random `VIDEO_LINK_SECRET`:

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

2. Start PostgreSQL and the Apache + `mod_wsgi` web service:

```bash
docker compose up --build -d
```

3. Import companies and upload at least one video (reuses existing Task 1/3 endpoints):

```bash
curl -F "file=@companies.csv" http://127.0.0.1:8000/upload_companies
curl -F "file=@sample.webm" -F "company_name=demo.mage-os.org" http://127.0.0.1:8000/upload
```

## Generate Shareable Links

`make_video_links.py` computes `HMAC-SHA256(VIDEO_LINK_SECRET, str(company_id))`, stores `companies.link_token`, and prints `/watch?id=<token>` URLs:

```bash
python make_video_links.py
python make_video_links.py --company "demo.mage-os.org" --base-url http://localhost:8000
python make_video_links.py --force
```

When run inside Docker:

```bash
docker compose exec web python3 make_video_links.py
```

Re-running is idempotent: companies that already have a `link_token` are skipped unless `--force` is passed. After rotating `VIDEO_LINK_SECRET`, regenerate links with `--force`.

## Endpoints

- `GET /watch?id=<token>` — resolves the opaque token via `companies.link_token` joined with `videos` and renders the native HTML5 `<video controls>` page. Returns `400` if `id` is missing/blank and `404` for unknown tokens. Raw numeric company IDs are never exposed.
- `POST /watch_progress` — accepts JSON `{"token": "<link_token>", "seconds": <float>}`. Views of `5` seconds or less return `200` without updating the DB. Longer views update `companies.video_opened = GREATEST(video_opened, seconds)` (unknown tokens return `404`; invalid/negative/`NaN`/`Inf` seconds return `400`; values above 24 hours are clamped).
- `GET /media/<filename>` — served directly by Apache (`Alias /media /app/uploads`) with HTTP `Range` support for seeking.
- Existing endpoints (`/`, `/health`, `/upload`, `/get_video_url`, `/videos`, `/upload_companies`, `/companies`, `/companies/<company_name>`) remain available; `/companies` now includes `link_token` and `video_opened`.

## Tests

```bash
python -m unittest discover -s tests -v
# or
python -m pytest tests/ -v
```
