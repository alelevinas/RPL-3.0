# RPL-3.0

The two APIs behind RPL, where university students solve programming exercises and get them graded
automatically. Built with FastAPI, SQLAlchemy and MySQL.

- **Users API** (`rpl_users`): accounts, log-in, courses and their members.
- **Activities API** (`rpl_activities`): activities, tests, files, submissions and statistics. It sends the
  submissions to [the runner](https://github.com/reinvent-fiuba/RPL-3.0-runner) through RabbitMQ.

The web app is [RPL-3.0-web](https://github.com/reinvent-fiuba/RPL-3.0-web).

## Set up

You need Python 3.13. The tests don't need a database or a queue, only the example settings:

```bash
python -m venv venv && source venv/bin/activate
pip install -r base_requirements.txt -r rpl_activities/extra_requirements.txt -r rpl_users/extra_requirements.txt
cp rpl_users/.env.example rpl_users/.env
cp rpl_activities/.env.example rpl_activities/.env
python -m pytest
```

## Run

Both APIs need MySQL 8.4, with a database for each one. The Activities API also needs RabbitMQ 3.13.

1. Put your own values in `rpl_users/.env` and `rpl_activities/.env`.

2. Create the tables, in empty databases:

   ```bash
   python -m dotenv -f rpl_users/.env run -- python -c "from rpl_users.src.main import app; from rpl_users.src.deps.database import engine; from rpl_users.src.repositories.models.base_model import Base; Base.metadata.create_all(engine)"
   python -m dotenv -f rpl_activities/.env run -- python -c "from rpl_activities.src.main import app; from rpl_activities.src.deps.database import engine; from rpl_activities.src.repositories.models.base_model import Base; Base.metadata.create_all(engine)"
   ```

3. Start each one in its own terminal:

   ```bash
   uvicorn rpl_users.src.main:app --port 8000 --reload --reload-dir rpl_users/src
   uvicorn rpl_activities.src.main:app --port 8001 --reload --reload-dir rpl_activities/src
   ```

The new databases have no users, roles or courses. The team's workspace repo starts the whole system in
Docker with test data, which is easier.

The values in each `.env` win over the ones in your terminal, unless `FASTAPI_PRODUCTION_PROFILE` is set.

Each API describes its routes at `/docs`.

| Setting | API | What it is |
| --- | --- | --- |
| `DB_URL` | both | Its database, such as `mysql+pymysql://user:password@localhost:3306/rpl_users` |
| `JWT_SECRET`, `JWT_ALGORITHM`, `JWT_EXPIRE_MINUTES` | Users | How log-in tokens are signed, and how long they last |
| `FRONTEND_URL` | Users | The web app's address, for the links in emails |
| `SMTP_SERVER`, `SMTP_PORT`, `RPL_HELP_EMAIL_USER`, `RPL_HELP_EMAIL_PASSWORD` | Users | The account that sends the emails |
| `ACTIVITIES_API_URL`, `USERS_API_URL` | one each | The other API's address, without `/api/v3` |
| `QUEUE_URL` | Activities | RabbitMQ, such as `amqp://guest:guest@localhost:5672` |
| `RUNNER_API_KEY` | Activities | The key the runner's worker uses. It must match its `API_KEY` |
| `OPENAI_API_KEY` or `OLLAMA_URL` | Activities | Optional. See below |

## Database changes

Changes are SQL scripts in [`migrations/`](migrations/README.md), run by hand. Deploying doesn't run them.

## Hints

A failed submission gets a hint in Spanish when its error matches one of the patterns in
`shared/mistake_patterns.json`. With `OPENAI_API_KEY` or `OLLAMA_URL` set, an AI model writes hints as well.
That sends the error output and the activity's statement to the provider.

## More

[AGENTS.md](AGENTS.md) explains how the code is organized, how to test it and what to know before changing it.
