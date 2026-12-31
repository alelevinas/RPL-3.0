# Testing RPL-3.0

How to run and write the tests is in [AGENTS.md](AGENTS.md#testing).

Not covered yet: the SQL scripts in `migrations/` aren't tested automatically, and no workflow runs the
tests on pull requests.

## Running the tests against MySQL

The suites use in-memory SQLite by default. Production runs MySQL, whose default isolation level
(REPEATABLE READ) behaves differently: a session that keeps a transaction open does not see rows
committed by other connections. To catch that kind of bug, run them on MySQL:

```bash
docker run -d --rm --name rpl-test-mysql -e MYSQL_ROOT_PASSWORD=test -e MYSQL_DATABASE=test_rpl_activities \
  -p 127.0.0.1:33099:3306 mysql:8.4
RPL_ACTIVITIES_TEST_DB_URL="mysql+pymysql://root:test@127.0.0.1:33099/test_rpl_activities" \
  python -m pytest rpl_activities
docker exec rpl-test-mysql mysql -uroot -ptest -e "CREATE DATABASE test_rpl_users"
RPL_USERS_TEST_DB_URL="mysql+pymysql://root:test@127.0.0.1:33099/test_rpl_users" \
  python -m pytest rpl_users
docker stop rpl-test-mysql
```

`test_stream_sees_status_committed_by_another_connection` only exercises its bug on MySQL.
`test_simultaneous_enrolments_save_only_one` needs real row locks, so it is skipped on SQLite.
Most of `test_too_long_values.py` is skipped on SQLite too: it doesn't enforce the length of a column.
