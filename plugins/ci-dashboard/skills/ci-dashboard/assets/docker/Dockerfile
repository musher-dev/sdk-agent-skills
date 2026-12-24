# The CI collector's image: ci_collector.py, test_logs.py, schema.sql and the one library they need.
# Part of the ci-dashboard Agent Skill (https://github.com/musher-dev/sdk-agent-skills, MIT).
# It holds no secret: the token and the database's address are environment variables where it runs.
FROM python:3.14-slim

RUN pip install --no-cache-dir "psycopg[binary]==3.3.10"

WORKDIR /app
COPY ci_collector.py test_logs.py schema.sql ./

USER 10001:10001
# An entry point, so `docker run ... --check` and `--once` reach the collector.
ENTRYPOINT ["python", "-u", "ci_collector.py"]
