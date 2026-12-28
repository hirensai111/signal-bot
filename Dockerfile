# syntax=docker/dockerfile:1
# The steps are ordered so an ordinary update (the bot's own code changed, its libraries
# did not) reuses every slow step from Docker's cache.  Installing the libraries (pandas,
# pyarrow, numpy, ...) takes many minutes on the server; it used to run on every update
# because it shared a step with the bot's code and came after the commit label.
FROM python:3.12-slim AS build
WORKDIR /src
RUN pip install --no-cache-dir build
COPY pyproject.toml README.md ./
# The library list alone, so the install below is redone only when the list changes
# (a version bump or any other edit to pyproject.toml leaves this file the same).
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > /requirements.txt
COPY signal_bot ./signal_bot
RUN python -m build --wheel --outdir /dist

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    LOG_FORMAT=json \
    OPS_HOST=0.0.0.0
RUN useradd --create-home --uid 10001 bot \
 && mkdir -p /home/bot/data && chown bot:bot /home/bot/data
# ^ the bot's named volume is initialised from this directory, so it is writable by the
#   unprivileged user (otherwise Docker creates it root-owned and the paper broker cannot
#   save its state).
COPY --from=build /requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt
# The bot itself: quick, because its libraries are already there.  It is installed
# without --no-deps on purpose, so a library the list above missed would still arrive.
COPY --from=build /dist/*.whl /tmp/
RUN pip install --no-cache-dir /tmp/*.whl && rm /tmp/*.whl
# Last, so a new commit label never throws away the steps above.
ARG SIGNAL_BOT_COMMIT=unknown
ENV SIGNAL_BOT_COMMIT=${SIGNAL_BOT_COMMIT}
USER bot
WORKDIR /home/bot
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=3)"
CMD ["signal-bot"]
