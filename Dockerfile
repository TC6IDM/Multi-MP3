# Both images: `docker build --target web .` is the web page, and the last stage,
# which a plain `docker build .` makes, is the command line. They were two files that
# repeated each other, so every change had to be made twice (#171).

FROM python:3.13-slim AS base

# Debian's ffmpeg can also play a video in a window, so it brings the drivers for a graphics
# card: 190 MB, a fifth of the whole image, for a screen that isn't there. They are only
# loaded when one opens, and nothing else misses them (#313). CI makes a song with it.
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools && \
    dpkg --purge --force-depends $(dpkg-query -Wf '${Package} ' 'libllvm*' 'libz3-*' mesa-libgallium libgl1-mesa-dri) && \
    rm -rf /var/lib/apt/lists/*

# Not root: on Linux everything it downloads would belong to root, and it reads files
# and pages from strangers (#168). On a computer where your own id isn't 1000 (`id -u`
# says it), build with --build-arg APP_UID=…, or it can't write in your folders.
ARG APP_UID=1000
RUN useradd --create-home --uid "$APP_UID" app && \
    install -d -o app -g app /app /opt/spotdl /home/app/.config /home/app/.config/spotdl

# uv installs exactly what uv.lock pins, in seconds rather than minutes.
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never

# Both environments are its own, or the System tab couldn't update yt-dlp in them.
USER app

# spotdl gets its own virtualenv: every release pins uvicorn<0.24 and
# rich<14, which would hold the whole web stack back. The app
# runs it as a subprocess, located through SPOTDL_BIN.
COPY requirements-spotdl.txt /tmp/requirements-spotdl.txt
RUN uv venv /opt/spotdl && \
    uv pip install --no-cache --python /opt/spotdl/bin/python -r /tmp/requirements-spotdl.txt
ENV SPOTDL_BIN=/opt/spotdl/bin/spotdl

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH"

# Dependencies straight from the lockfile, in their own layer so code edits
# don't reinstall them. (deno arrives as a pip wheel.)
COPY pyproject.toml uv.lock /app/


FROM base AS web

RUN uv sync --locked --no-install-project --no-dev --extra web --no-cache

COPY main.py web_app.py /app/
COPY src/ /app/src/
COPY templates/ /app/templates/
COPY static/ /app/static/

EXPOSE 8080
# One worker only (no --workers): the run, the queue and the event log live in this
# one process. An open Live tab never disconnects by itself, and until it does the
# server can't start stopping its run, so it gets 5 seconds (#167).
ENTRYPOINT ["uvicorn", "web_app:app", "--host", "0.0.0.0", "--port", "8080", "--timeout-graceful-shutdown", "5"]


FROM base AS cli

RUN uv sync --locked --no-install-project --no-dev --no-cache

COPY main.py /app/main.py
COPY src/ /app/src/

ENTRYPOINT ["python", "main.py"]
