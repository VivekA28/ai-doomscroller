FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /app
COPY backend/requirements.txt backend/beta-requirements.txt ./
RUN pip install --no-cache-dir -r beta-requirements.txt
COPY backend/hosted_beta.py ./
COPY backend/src ./src
COPY backend/player ./player
USER 10001
EXPOSE 8080
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 32 --no-control-socket 'hosted_beta:create_app()'"]
