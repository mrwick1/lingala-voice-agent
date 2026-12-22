FROM python:3.12-slim

# uv installs the locked dependencies quickly and reproducibly.
COPY --from=ghcr.io/astral-sh/uv:0.9.28 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
# Smart Turn's NumPy features otherwise spread over every core: about 12x more CPU per turn check.
ENV OPENBLAS_NUM_THREADS=1

# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

# Run the venv's Python directly, so a non-root user needs no uv cache.
# HOME=/tmp gives libraries a writable cache folder for any user.
ENV PATH=/app/.venv/bin:$PATH HOME=/tmp
EXPOSE 7860
CMD ["python", "-m", "agent.bot", "--host", "0.0.0.0", "--port", "7860"]
