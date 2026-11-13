# Commands

Every command guitarr has, grouped by where it runs. `make` alone lists the `make` ones; `guitarr <command> --help`
shows every option of a `guitarr` command.

- [Local app (no Docker)](#local-app-no-docker)
- [Web service in Docker](#web-service-in-docker)
- [Web service outside Docker](#web-service-outside-docker)
- [Tests](#tests)
- [Options for make](#options-for-make)
- [The guitarr command](#the-guitarr-command)
- [Plain docker compose](#plain-docker-compose)

## Local app (no Docker)

One person, your audio interface, files in `~/.guitarr`.

| Command | What it does |
|---|---|
| `make install` | Creates `.venv` with everything (dev tools and Chromium for the browser tests). `PYTHON=/path/to/python3.11` to choose the Python |
| `make run` | Starts the app in the background → http://127.0.0.1:8765 (log in `.venv/guitarr.log`). `PORT=9000`, `ARGS=--no-browser` |
| `make stop` | Stops it (or any `guitarr gui` listening on `PORT`) |

## Web service in Docker

Accounts, Postgres, the guitar captured by the browser. Settings in `.env` (copy `.env.example`).
Add `HTTPS=1` to any of these to use `compose.https.yaml` (Caddy with https in front).

| Command | What it does |
|---|---|
| `make up` | Builds and starts Postgres, the migrations, the app and the worker → http://localhost:8765 (with `HTTPS=1`: https://`GUITARR_DOMAIN`). `APPS=n` app containers (with `HTTPS=1`), `WORKERS=n` workers |
| `make login EMAIL=you@example.com` | Prints a sign-in link (no mail server needed); the account is made if it's new. The link works once, for 15 minutes |
| `make down` | Stops it; the data stays in the volumes |
| `make restart` | `make down`, then `make up` |
| `make logs` | Follows the logs of every service; `S=guitarr`, `S=worker`, `S=db`, `S=migrate` or `S=proxy` for one |
| `make ps` | What's running |
| `make migrate` | Applies the pending migrations now (`make up` also does it before the app starts) |
| `make db-status-docker` | Which migrations are applied and which are pending |
| `make psql` | A SQL prompt in the database |
| `make backup` | Dumps the database to `FILE` (`guitarr-<date>.sql`) and prints how to restore it |

## Web service outside Docker

To develop the service with your own Python: only Postgres runs in Docker, published on `127.0.0.1:5442`.
Users' files go to `~/.guitarr-service`.

| Command | What it does |
|---|---|
| `make db-start` | Starts only Postgres and prints its `DATABASE_URL` |
| `make db-stop` | Stops it |
| `make db-migrate` | Applies the pending migrations |
| `make db-status` | Which migrations are applied and which are pending |
| `make db-new NAME=add_something` | Creates the next migration file, `guitarr/db/migrations/NNNN_add_something.sql` (no database needed) |
| `make run-service` | The app as a web service on `PORT` (8765), in the foreground; it runs the jobs itself |
| `make worker` | An extra job worker, in the foreground |
| `make login-local EMAIL=you@example.com` | Prints a sign-in link for it (on `PORT`) |

`DATABASE_URL=postgresql://...` points any of these at another Postgres.

## Tests

| Command | What it does |
|---|---|
| `make test` | All the tests, the browser ones included (Playwright with Chromium) |
| `make test-fast` | Without the browser tests |

The web service's tests need Postgres: a throwaway one from the local `initdb` (`brew install postgresql`), or
`GUITARR_TEST_DATABASE_URL`; without either they're skipped.

## Options for make

Passed on the command line (`make up HTTPS=1 APPS=2`); the ones in `.env` are read too.

| Option | Default | Used by |
|---|---|---|
| `PORT` | 8765 | `run`, `stop`, `run-service`, `login-local` |
| `ARGS` | — | `run`, `run-service` (extra `guitarr gui` options) |
| `PYTHON` | python3.11 or python3.10 | `install` |
| `HTTPS` | — | the Docker commands: `1` adds `compose.https.yaml` |
| `APPS` | 1 | `up`: app containers (more than one needs `HTTPS=1`) |
| `WORKERS` | 1 | `up`: job workers |
| `S` | every service | `logs` |
| `FILE` | `guitarr-<date>.sql` | `backup` |
| `EMAIL` | — | `login`, `login-local` |
| `NAME` | — | `db-new` |
| `DATABASE_URL` | Postgres from Compose on 127.0.0.1:`GUITARR_DB_PORT` (5442) | the commands outside Docker |
| `SERVICE_HOME` | `~/.guitarr-service` | `run-service`, `worker`, `login-local` |

## The guitarr command

Inside `.venv` (`.venv/bin/guitarr`, or `guitarr` with it activated). In Docker:
`docker compose exec guitarr guitarr <command>`.

**Practice and analysis** (the local app)

| Command | What it does |
|---|---|
| `guitarr gui` | Opens the web UI (`--port`, `--host`, `--no-browser`) |
| `guitarr live REF` | Practice live against a song (`--mode wait\|tempo`, `--speed`, `--trainer`, `--loop`, `--start-bar/--end-bar`, …) |
| `guitarr live --chart ID` | Practice a chord chart |
| `guitarr file REF TAKE` | Analyze a recorded take |
| `guitarr tune` | Tuner |
| `guitarr calibrate` | Measure and save the input/output latency |
| `guitarr charts [ID]` | List the charts, or show one bar by bar (`--format` explains the text format) |
| `guitarr progress` | Level, XP, streak, lessons, mastered chords, latest events |
| `guitarr history [SONG]` | Score over time, weakest bars and a command to practice them |
| `guitarr tracks FILE` | The tracks of a MIDI / Guitar Pro file |
| `guitarr devices` | Audio devices; the likely interface is marked |
| `guitarr config` | Show or save the audio settings |
| `guitarr demo` | Test files with planted mistakes |
| `guitarr judge-check DIR` | Measure chord judging on your own recordings |

**Web service** (need `GUITARR_DATABASE_URL`)

| Command | What it does | make |
|---|---|---|
| `guitarr db migrate` | Apply the pending migrations | `make migrate` / `make db-migrate` |
| `guitarr db status` | Applied and pending migrations | `make db-status-docker` / `make db-status` |
| `guitarr db new NAME` | Create the next migration file (no database needed) | `make db-new NAME=…` |
| `guitarr user link EMAIL` | Print a sign-in link (the account is made if new) | `make login` / `make login-local` |
| `guitarr worker` | Run the slow jobs until stopped | `make worker` (Docker: the `worker` service) |

## Plain docker compose

What the `make` commands run, for when you need something else.

| make | docker compose |
|---|---|
| `make up` | `docker compose up --build -d --scale guitarr=1 --scale worker=1` |
| `make up HTTPS=1 APPS=2` | `docker compose -f compose.yaml -f compose.https.yaml up --build -d --scale guitarr=2 --scale worker=1` |
| `make down` | `docker compose down` (add `-v` to also **delete** the data volumes) |
| `make logs S=guitarr` | `docker compose logs -f --tail=100 guitarr` |
| `make migrate` | `docker compose run --rm migrate` |
| `make db-status-docker` | `docker compose run --rm migrate guitarr db status` |
| `make login EMAIL=…` | `docker compose exec guitarr guitarr user link …` |
| `make psql` | `docker compose exec db psql -U guitarr guitarr` |
| `make backup` | `docker compose exec -T db pg_dump -U guitarr guitarr > FILE` |
| `make db-start` | `docker compose up -d --wait db` |

Linux hosts, single user with the server's own audio input (no accounts, no database):
`docker compose -f compose.yaml -f compose.linux-audio.yaml up --build guitarr`.
