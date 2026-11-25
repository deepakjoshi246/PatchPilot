FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.13.6 && uv sync --frozen --no-dev

COPY runner ./runner

RUN addgroup --system --gid 10001 patchpilot \
    && adduser --system --uid 10001 --ingroup patchpilot --no-create-home \
        --disabled-password --shell /usr/sbin/nologin patchpilot

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8001

USER 10001:10001

CMD ["uvicorn", "runner.main:app", "--host", "0.0.0.0", "--port", "8001"]
