FROM python:3.12.15-slim
WORKDIR /app
COPY requirements.txt ./
RUN --mount=type=bind,source=.wheelhouse,target=/wheels \
    if ls /wheels/*.whl >/dev/null 2>&1; then \
      pip install --no-cache-dir --no-index --find-links /wheels -r requirements.txt \
      || pip install --no-cache-dir --find-links /wheels -r requirements.txt; \
    else pip install --no-cache-dir -r requirements.txt; fi
COPY main.py validate.py README.md pytest.ini tickets.json kb_articles.json requirements.in compose.yaml Dockerfile .dockerignore .env.example results.json debug_report.json ./
COPY ticket_service/ ticket_service/
COPY templates/ templates/
COPY static/ static/
COPY tests/ tests/
COPY tools/ tools/
COPY docs/ docs/
COPY infra/ infra/
RUN useradd --uid 10001 --create-home support && mkdir -p /app/.runtime && chown -R support:support /app
USER support
EXPOSE 8000
CMD ["uvicorn", "ticket_service.web:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
