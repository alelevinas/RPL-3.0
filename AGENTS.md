# RPL-3.0 Backend

## What This Is

Two FastAPI microservices in one repo:
- **rpl_users**: Authentication, user management, course enrollment (port 8000)
- **rpl_activities**: Activities, submissions, test execution, file management (port 8001)

## Project Structure

```
RPL-3.0/
├── base_requirements.txt          # Shared Python deps
├── pytest.ini                     # Test configuration
├── rpl_users/
│   ├── src/
│   │   ├── main.py                # FastAPI app entry point
│   │   ├── routers/               # API endpoints
│   │   ├── services/              # Business logic
│   │   ├── repositories/          # DB access (SQLAlchemy)
│   │   ├── dtos/                  # Pydantic request/response models
│   │   ├── deps/                  # Dependencies (auth, db)
│   │   └── config/                # Environment config
│   └── tests/
│       ├── conftest.py            # Fixtures (in-memory SQLite)
│       └── controller/            # API endpoint tests
├── shared/                        # Code also used by the runner; src/shared in each API links here
├── rpl_activities/
│   ├── src/                       # Same structure as rpl_users
│   └── tests/
│       ├── conftest.py
│       ├── controller/
│       └── services/
└── migrations/                    # SQL scripts, run by hand (see Database changes)
```

## Code Patterns

- **Service layer**: Business logic in `src/services/`, called by routers.
- **Repository layer**: SQLAlchemy queries in `src/repositories/`.
- **Models**: SQLAlchemy ORM models in `src/repositories/models/`.
- **DTOs**: Pydantic models in `src/dtos/` for request validation and response serialization.
- **Auth**: JWT-based auth in `src/deps/auth.py`. Course-level RBAC with roles (admin, teacher, student).
- **DB sessions**: Injected via FastAPI dependency `get_db_session`.
- **Message queue**: Activities API publishes submission jobs to RabbitMQ via `src/deps/mq_sender.py`.

## Running

```bash
fastapi run rpl_users/src/main.py --port 8000
fastapi run rpl_activities/src/main.py --port 8001
```

They need MySQL, RabbitMQ and environment variables. If you have the workspace repo, its `e2e/` folder
starts everything in Docker; rebuild the image after each change, because it doesn't see your edits.

## Testing

```bash
pip install -r base_requirements.txt -r rpl_activities/extra_requirements.txt -r rpl_users/extra_requirements.txt
python -m pytest rpl_activities     # 136 tests in December 2026
python -m pytest rpl_users          # 104; can run at the same time as the other
python -m pytest rpl_activities -k unit_tests
```

- Tests use FastAPI's `TestClient` and a fresh in-memory SQLite database each. They only need `rpl_users/.env` and
  `rpl_activities/.env`: copy each `.env.example`.
- Fixtures are in `conftest.py`. The Activities tests reuse the ones in `rpl_users/tests/conftest.py`, so
  they go through real users and permissions.
- For a bug, first write a test that fails because of it.
- For anything with permissions, test each role: a student, a student not accepted yet, a teacher, and
  someone from another course. Hiding a button in the web app protects nothing.
- **SQLite hides transaction bugs.** In MySQL a session with an open transaction doesn't see what others
  commit. For streams, polling or locking, also run the suite on MySQL: see [TESTING.md](TESTING.md).
- **SQLite has no length limits.** A value that doesn't fit in its column fails only on MySQL. Both APIs
  answer 413 with a message in Spanish that the web app shows: `shared/db_errors.py`.
- No workflow runs these tests on a pull request, so run them yourself and write the result in the PR.

## Database changes

- Agree on the change with the maintainers before writing it.
- Add a plain SQL script, `migrations/YYYY-MM_what_it_does.sql`, that says when to run it relative to the
  deploy. Nothing runs it automatically. `migrations/alembic_context` is from an old, finished migration.
- The API must keep working with the previous version of the web app, so add response fields as optional.

## Things to know

- Many responses subtract 3 hours from the stored UTC time, to give Argentina time. Follow what the
  neighbouring fields do.
- A submission's status changes from several places at once (two workers, the sweep, the API). Read it with
  `lock_by_id()` before changing it, and save a result in a single commit.
- RabbitMQ's disk holds only `mnesia`. With the whole `/var/lib/rabbitmq` it doesn't start a second time.
- Inactive activities don't exist for students: use `verify_and_get_activity_visible_to`, not
  `verify_and_get_activity`, in anything a student can call.
- Creating an activity whose name already exists in that category answers 409, which also protects from
  double clicks. Tests and scripts that create activities need unique names.
- A user can have more than one `course_users` row in a course, in databases without the `uq_course_user`
  constraint. Go through `CourseUsersRepository`, which treats them as one enrolment.
- The result stream (`GET .../submissions/{id}/stream`) stays open while a submission runs. It must not
  hold a database connection while it waits, or a full classroom uses up the pool. It ends when the server
  is told to stop (`config/shutdown.py`), and the web app connects again.
- `POST /submissions/requeueStuck` runs every few minutes and sends lost jobs again. A result can
  arrive twice, and a graded submission must not go back to `PROCESSING`.
- Hints for failed submissions come from `shared/mistake_patterns.json`. An AI provider is used only if
  `OPENAI_API_KEY` or `OLLAMA_URL` is set, within `AI_HINTS_TIMEOUT_SECONDS`.

## Formatting and Linting

- **Formatter**: black (line-length 110, skip string normalization)
- **Linter**: flake8 (config in `.flake8`, max-line-length 88, many rules relaxed)

## Dependencies on Other Repos

- **RPL-3.0-web** calls both APIs via REST.
- **RPL-3.0-runner** receives jobs from Activities API via RabbitMQ and posts results back via HTTP.
- API key auth for runner callbacks: `RUNNER_API_KEY` env var.

## Merging

Merging into `main` of `reinvent-fiuba/RPL-3.0` deploys to production at once. Never merge without a
maintainer's explicit OK.
