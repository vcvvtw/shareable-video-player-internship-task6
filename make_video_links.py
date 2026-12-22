"""Generate, store, and print opaque HMAC-SHA256 /watch?id=<token> links."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor

from impressum import load_dotenv
from web_service import compute_link_token, ensure_schema, get_db_config


def select_companies_for_links(
    conn,
    *,
    company: str | None = None,
    force: bool = False,
) -> list[dict]:
    clauses = ["NULLIF(BTRIM(v.video_url), '') IS NOT NULL"]
    params: list = []

    if company:
        clauses.append("c.company_name = %s")
        params.append(company)
    if not force:
        clauses.append("NULLIF(BTRIM(c.link_token), '') IS NULL")

    sql = (
        "SELECT c.id, c.company_name, c.link_token, v.video_url "
        "FROM companies c "
        "JOIN videos v ON v.company_name = c.company_name "
        "WHERE " + " AND ".join(clauses) + " "
        "ORDER BY c.id ASC;"
    )

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(sql, tuple(params))
        return [dict(row) for row in cur.fetchall()]


def generate_video_links(
    conn,
    *,
    secret: str,
    base_url: str,
    company: str | None = None,
    force: bool = False,
) -> list[tuple[str, str]]:
    rows = select_companies_for_links(conn, company=company, force=force)
    base = base_url.rstrip("/")
    generated: list[tuple[str, str]] = []

    if not rows:
        return generated

    try:
        with conn.cursor() as cur:
            for row in rows:
                token = compute_link_token(row["id"], secret)
                cur.execute(
                    """
                    UPDATE companies
                    SET link_token = %s,
                        updated_at = NOW()
                    WHERE id = %s;
                    """,
                    (token, row["id"]),
                )
                generated.append((row["company_name"], f"{base}/watch?id={token}"))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return generated


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--env-file", default=".env")
    pre_args, _ = pre.parse_known_args(argv)

    env_path = Path(pre_args.env_file)
    if not env_path.is_file() and pre_args.env_file == ".env":
        fallback = Path(__file__).resolve().with_name(".env")
        if fallback.is_file():
            env_path = fallback
    if env_path.is_file():
        load_dotenv(str(env_path))

    parser = argparse.ArgumentParser(
        description="Generate HMAC-SHA256 shareable /watch?id=<token> links for companies with videos."
    )
    parser.add_argument("--env-file", default=pre_args.env_file, help="Path to .env file.")
    parser.add_argument("--company", default=None, help="Generate link only for this company_name.")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("VIDEO_BASE_URL", "http://localhost:8000"),
        help="Externally reachable base URL for printed links.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Regenerate link_token even for companies that already have one.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    secret = os.environ.get("VIDEO_LINK_SECRET", "").strip()
    if not secret:
        print("Error: VIDEO_LINK_SECRET environment variable is required.", file=sys.stderr)
        return 1

    conn = psycopg2.connect(**get_db_config())
    try:
        ensure_schema(conn)
        links = generate_video_links(
            conn,
            secret=secret,
            base_url=args.base_url,
            company=args.company,
            force=args.force,
        )
    finally:
        conn.close()

    if not links:
        print("No companies requiring link generation.")
        return 0

    for company_name, url in links:
        print(f"{company_name}: {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
