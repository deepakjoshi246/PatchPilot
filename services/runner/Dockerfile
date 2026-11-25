FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.13.6 && uv sync --frozen --no-dev

COPY runner ./runner

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8001

CMD ["uvicorn", "runner.main:app", "--host", "0.0.0.0", "--port", "8001"]
