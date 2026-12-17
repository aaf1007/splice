FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m -u 10001 splice
COPY server.py reasoning.py memory.py .
USER splice
ENV BIND=0.0.0.0 PYTHONDONTWRITEBYTECODE=1
CMD ["python","server.py","--http"]
