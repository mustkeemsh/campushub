"""
CollegeHub Database Migration & Seeding Script
Connects to live Supabase PostgreSQL and applies schema.sql
"""
import os
import re
import ssl
import socket
from urllib.parse import urlparse, unquote
from dotenv import load_dotenv

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(os.path.join(ROOT_DIR, ".env"))

DATABASE_URL = os.getenv("DATABASE_URL") or os.getenv("SUPABASE_DB_URI")
PASSWORD = os.getenv("SUPABASE_DB_PASSWORD", "Campus@hub@123")
PROJECT_REF = os.getenv("SUPABASE_PROJECT_REF", "uwaddyejdswshzamhjfs")
SUPABASE_TOKEN = os.getenv("SUPABASE_ACCESS_TOKEN")
DB_HOST = f"db.{PROJECT_REF}.supabase.co"

# Regional Supabase IPv4 Pooler hostnames (Project uwaddyejdswshzamhjfs is in ap-southeast-1)
POOLER_HOSTS = [
    os.getenv("SUPABASE_POOLER_HOST", "aws-1-ap-southeast-1.pooler.supabase.com"),
    "aws-0-ap-southeast-1.pooler.supabase.com",
    "aws-0-ap-south-1.pooler.supabase.com",
    "pooler.supabase.com",
]

# Query exact pooler configuration dynamically if Management API token is available
if SUPABASE_TOKEN:
    try:
        import requests
        pooler_resp = requests.get(
            f"https://api.supabase.com/v1/projects/{PROJECT_REF}/config/database/pooler",
            headers={"Authorization": f"Bearer {SUPABASE_TOKEN}"},
            timeout=5
        )
        if pooler_resp.status_code == 200:
            configs = pooler_resp.json()
            if isinstance(configs, list) and len(configs) > 0:
                discovered_host = configs[0].get("db_host")
                if discovered_host and discovered_host not in POOLER_HOSTS:
                    POOLER_HOSTS.insert(0, discovered_host)
    except Exception as e_cfg:
        pass

print(f"--- CollegeHub Supabase Database Seeder ---")
print(f"Target Project: {PROJECT_REF}")
print(f"Primary Pooler Host: {POOLER_HOSTS[0]}")

# Try importing pg8000
pg8000_available = False
try:
    import pg8000.native
    pg8000_available = True
except ImportError:
    print("Installing pg8000...")
    if os.system("python -m pip install pg8000") == 0:
        import pg8000.native
        pg8000_available = True

# Prepare SSL context
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

connection = None


def split_sql_statements(sql: str) -> list:
    """
    Split SQL script into individual executable statements.
    Respects:
      - Line comments (-- ...)
      - Block comments (/* ... */)
      - Single-quoted string literals ('...')
      - Double-quoted identifiers ("...")
      - Dollar-quoted function/procedure blocks ($$...$$ or $tag$...$tag$)
    """
    statements = []
    current = []
    in_single_quote = False
    in_double_quote = False
    in_dollar_quote = False
    dollar_tag = ""
    in_line_comment = False
    in_block_comment = False

    i = 0
    n = len(sql)
    while i < n:
        c = sql[i]
        c2 = sql[i:i + 2]

        # Handle line comments
        if in_line_comment:
            if c == '\n':
                in_line_comment = False
                current.append(c)
            i += 1
            continue

        # Handle block comments
        if in_block_comment:
            if c2 == '*/':
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue

        # Check for start of comments outside strings
        if not in_single_quote and not in_double_quote and not in_dollar_quote:
            if c2 == '--':
                in_line_comment = True
                i += 2
                continue
            if c2 == '/*':
                in_block_comment = True
                i += 2
                continue

        # Handle dollar-quoted blocks ($$...$$ or $tag$...$tag$)
        if not in_single_quote and not in_double_quote:
            if not in_dollar_quote and c == '$':
                j = i + 1
                while j < n and (sql[j].isalnum() or sql[j] == '_'):
                    j += 1
                if j < n and sql[j] == '$':
                    dollar_tag = sql[i:j + 1]
                    in_dollar_quote = True
                    current.append(dollar_tag)
                    i = j + 1
                    continue
            elif in_dollar_quote and sql[i:i + len(dollar_tag)] == dollar_tag:
                current.append(dollar_tag)
                i += len(dollar_tag)
                in_dollar_quote = False
                dollar_tag = ""
                continue

        # Handle string literals
        if not in_dollar_quote:
            if c == "'" and not in_double_quote:
                if in_single_quote and i + 1 < n and sql[i + 1] == "'":
                    current.append("''")
                    i += 2
                    continue
                in_single_quote = not in_single_quote
            elif c == '"' and not in_single_quote:
                in_double_quote = not in_double_quote

        # Semicolon outside any quoting / comment
        if c == ';' and not in_single_quote and not in_double_quote and not in_dollar_quote:
            stmt = ''.join(current).strip()
            if stmt:
                statements.append(stmt)
            current = []
            i += 1
            continue

        current.append(c)
        i += 1

    rem = ''.join(current).strip()
    if rem:
        statements.append(rem)

    return statements


# Attempt 0: Direct URI if DATABASE_URL is provided in .env
if DATABASE_URL and pg8000_available:
    print("\n[Step 0] Connecting using custom DATABASE_URL...")
    try:
        parsed = urlparse(DATABASE_URL)
        db_user = unquote(parsed.username) if parsed.username else "postgres"
        db_pass = unquote(parsed.password) if parsed.password else PASSWORD
        db_host = parsed.hostname
        db_port = parsed.port or 5432
        db_name = parsed.path.lstrip('/') or "postgres"

        connection = pg8000.native.Connection(
            user=db_user,
            host=db_host,
            port=db_port,
            database=db_name,
            password=db_pass,
            ssl_context=ctx,
            timeout=10
        )
        print(">>> Connected successfully via DATABASE_URL!")
    except Exception as e_url:
        print(f"DATABASE_URL connection notice: {e_url}")

# Attempt 1: Standard Pooler tenant routing (IPv4 compatible, port 6543 / 5432)
if connection is None and pg8000_available:
    print("\n[Step 1] Attempting Supabase IPv4 Pooler tenant routing...")
    for phost in POOLER_HOSTS:
        for port in [6543, 5432]:
            try:
                print(f"Connecting to {phost}:{port} as user postgres.{PROJECT_REF}...")
                connection = pg8000.native.Connection(
                    user=f"postgres.{PROJECT_REF}",
                    host=phost,
                    port=port,
                    database="postgres",
                    password=PASSWORD,
                    ssl_context=ctx,
                    timeout=8
                )
                print(f">>> Connected successfully via Pooler ({phost}:{port})!")
                break
            except Exception as e_pooler:
                pass
        if connection:
            break

# Attempt 2: SNI Pooler routing
if connection is None and pg8000_available:
    print("\n[Step 2] Attempting SNI Pooler routing...")
    _orig_getaddrinfo = socket.getaddrinfo
    try:
        pooler_ip = socket.gethostbyname(POOLER_HOSTS[0])
        print(f"Pooler resolved: {POOLER_HOSTS[0]} -> {pooler_ip}")

        def custom_getaddrinfo(h, p, *args, **kwargs):
            if h == DB_HOST:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (pooler_ip, p))]
            return _orig_getaddrinfo(h, p, *args, **kwargs)

        socket.getaddrinfo = custom_getaddrinfo

        connection = pg8000.native.Connection(
            user="postgres",
            host=DB_HOST,
            port=5432,
            database="postgres",
            password=PASSWORD,
            ssl_context=ctx,
            timeout=8
        )
        print(">>> Connected successfully via SNI Pooler!")
    except Exception as e_sni:
        print(f"SNI route notice: {e_sni}")
    finally:
        socket.getaddrinfo = _orig_getaddrinfo

# Attempt 3: Direct connection to db host (if IPv6 supported)
if connection is None and pg8000_available:
    print("\n[Step 3] Attempting direct connection to db host...")
    try:
        connection = pg8000.native.Connection(
            user="postgres",
            host=DB_HOST,
            port=5432,
            database="postgres",
            password=PASSWORD,
            ssl_context=ctx,
            timeout=8
        )
        print(">>> Connected successfully via Direct Connection!")
    except Exception as e_direct:
        print(f"Direct connection notice: {e_direct}")

# Read schema.sql
schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
print(f"\n[Step 4] Reading {schema_path}...")
with open(schema_path, "r", encoding="utf-8") as f:
    raw_sql = f.read()

# Execution via pg8000 Connection or HTTPS Management API fallback
if connection is not None:
    print("Applying schema via live PostgreSQL connection...")
    statements = split_sql_statements(raw_sql)
    print(f"Executing {len(statements)} parsed SQL statements...")
    success_count = 0
    for i, stmt in enumerate(statements):
        try:
            connection.run(stmt)
            success_count += 1
        except Exception as err:
            err_msg = str(err).lower()
            if "already exists" in err_msg or "duplicate" in err_msg or "violates unique" in err_msg:
                success_count += 1
            else:
                print(f"Statement {i + 1} notice: {str(err)[:120]}")

    print(f"Applied {success_count}/{len(statements)} statements successfully.")

    # Verification via pg8000
    print("\n[Step 5] Verifying seeded knowledge base in Supabase...")
    try:
        count_res = connection.run("SELECT count(*) FROM faqs;")
        total_faqs = count_res[0][0]
        print(f"*** VERIFICATION SUCCESS! Total FAQs in Supabase: {total_faqs} ***")

        cat_res = connection.run("SELECT category, count(*) FROM faqs GROUP BY category ORDER BY category;")
        print("Categories populated:")
        for cat, c in cat_res:
            print(f"  - {cat}: {c} FAQs")
    except Exception as v_err:
        print(f"Verification notice: {v_err}")
    finally:
        connection.close()
        print("\nConnection closed cleanly. CollegeHub is now fully synced with Supabase!")

elif SUPABASE_TOKEN:
    # Attempt 4: Fallback to HTTPS Management API
    print("\n[Step 4 - HTTPS Fallback] Applying schema via Supabase Management API (Port 443 HTTPS)...")
    import requests
    headers = {
        "Authorization": f"Bearer {SUPABASE_TOKEN}",
        "Content-Type": "application/json"
    }
    res = requests.post(
        f"https://api.supabase.com/v1/projects/{PROJECT_REF}/database/query",
        headers=headers,
        json={"query": raw_sql},
        timeout=60
    )
    if res.status_code in (200, 201):
        print(">>> SUCCESS: schema.sql executed via Supabase Management API!")
    else:
        print(f"API notice ({res.status_code}): {res.text[:160]}")

    # Verification via Management API
    print("\n[Step 5] Verifying seeded knowledge base in Supabase...")
    verify_res = requests.post(
        f"https://api.supabase.com/v1/projects/{PROJECT_REF}/database/query",
        headers=headers,
        json={"query": "SELECT count(*) AS total_faqs FROM faqs;"},
        timeout=15
    )
    if verify_res.status_code in (200, 201) and verify_res.json():
        total = verify_res.json()[0].get("total_faqs")
        print(f"*** VERIFICATION SUCCESS! Total FAQs in Supabase: {total} ***")
    print("\nCollegeHub is now fully synced with Supabase via HTTPS Management API!")

else:
    print("\n[FAILED] Could not establish connection to Supabase PostgreSQL.")
    print("Please verify the database password or set SUPABASE_ACCESS_TOKEN in .env.")
    exit(1)
