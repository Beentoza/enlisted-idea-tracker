# Forum Statistic

[Enlisted Forum Data](https://enlistedforumdata.ru/) tracks player suggestions on the Russian and English Enlisted forums and links them to changes in the game's release notes. The site lets readers browse player profiles, search updates and inspect the evidence behind a match.

## How a suggestion becomes a match

1. [Forum collection](get_data/forum/README.md) stores topics, posts and authors in PostgreSQL. The news collector reads articles and images from the game's website.
2. The [processing pipeline](format_data/architect/README.md) extracts individual requests from forum discussions and individual changes from release notes.
3. TF-IDF and embedding search retrieve candidate changes. Two reranking stages narrow the list before an AI judge evaluates the remaining pairs.
4. The FastAPI site displays the suggestion, its source and the matched change. A match indicates a similarity between the request and a later change.

The project uses Python, SQLAlchemy, PostgreSQL, Alembic, FastAPI, Jinja2 and JavaScript. The GPU dependencies for embedding and reranking jobs are listed separately in `requirements-gpu.txt`.

## Run the site locally

Use Python 3.13 and a local PostgreSQL database. The commands below use PowerShell and start in the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r site/requirements.txt numpy
Copy-Item .env.example .env
Copy-Item site/deploy/env.example site/.env
```

Set `DATABASE_URI` in both files to point to the same local database. Use the `postgresql+psycopg` driver in the root file and `postgresql+asyncpg` in `site/.env`. Replace the sample credentials. For the site, choose an admin username, generate a bcrypt password hash and set a random JWT signing key.

```powershell
python site/deploy/make_admin_hash.py
python -c "import secrets; print(secrets.token_hex(32))"
```

Copy the two outputs into `ADMIN_PASSWORD_HASH` and `JWT_SECRET_KEY` in `site/.env`. Keep both environment files local.

### Initialize a new local database

Use an empty development database. The migration `d4a7f1c9e2b6` expects two legacy objects and replaces them during the upgrade. The site also requires tables, a column and a settings row outside the migration chain. The following steps prepare those objects for a fresh installation. Stop if any command fails.

```powershell
$env:DATABASE_URI = python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URI'].replace('postgresql+psycopg:', 'postgresql+asyncpg:', 1))"
python -m alembic upgrade 9c3e5a7b1d42
@'
import os
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

url = make_url(os.environ["DATABASE_URI"]).set(drivername="postgresql+psycopg")
with create_engine(url).begin() as conn:
    conn.exec_driver_sql("CREATE MATERIALIZED VIEW user_month_stats AS SELECT 1 WHERE FALSE")
    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN username_lower text")
'@ | python -
python -m alembic upgrade head
@'
import os
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from database.base import Base
import database.models

url = make_url(os.environ["DATABASE_URI"]).set(drivername="postgresql+psycopg")
with create_engine(url).begin() as conn:
    Base.metadata.create_all(conn)
    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN site_hidden boolean NOT NULL DEFAULT false")
    conn.exec_driver_sql("INSERT INTO site_settings (id) VALUES (1)")
'@ | python -
Remove-Item Env:DATABASE_URI
```

### Start the site

```powershell
$env:PYTHONPATH = (Get-Location).Path
Set-Location site
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open [the local site](http://localhost:8000/). The schema starts without forum data. Collection and AI processing are separate jobs. See the [collector instructions](get_data/forum/README.md) and [matching pipeline](format_data/architect/README.md) for their inputs and dependencies.

## Tests

From the repository root with the virtual environment active, run the site tests, database checks and JavaScript tests. The last command requires Node.js.

```powershell
python -B -m unittest discover -s site/tests -v
python -B -m unittest discover -s database/checks -v
node --test site/tests/test_news_ui.mjs
```

The site tests use SQLite. The language checks mock model calls. For the PostgreSQL checks, set `FORUM_TEST_PG_URL` to a separate disposable database as described in [database checks](database/checks/README.md). These checks are skipped when the variable is unset.

## Deployment

The [GitHub Actions workflow](.github/workflows/deploy.yml) runs only on manual dispatch. For an independent deployment, configure the repository secrets `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_KEY` and `DEPLOY_KNOWN_HOSTS`. Use a DNS name or IPv4 address for the host and a private SSH key for the deployment account. The account needs access to the target directories and permission to restart the site service.

For `DEPLOY_KNOWN_HOSTS`, follow the [host key template](.github/deploy_known_hosts.example). Keep the `forum-nl` alias and replace the example key with a public host key verified through a trusted channel. The workflow enables strict host key checking.

Use [the Caddy configuration](site/deploy/Caddyfile) as a template for the local reverse proxy. Adapt the service paths and tunnel configuration to your own host and domain before enabling the deployment.
