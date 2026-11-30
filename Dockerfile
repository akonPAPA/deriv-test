FROM python:3.12.15-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --uid 10001 --create-home support && mkdir -p /app/.runtime && chown -R support:support /app
USER support
EXPOSE 8000
CMD ["uvicorn", "ticket_service.web:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
