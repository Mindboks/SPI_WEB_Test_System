FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Tokyo
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -r -u 1000 app && chown -R app /app
USER app
EXPOSE 8000
CMD ["gunicorn", "-w", "3", "--threads", "4", "-t", "120", "-b", "0.0.0.0:8000", "--access-logfile", "-", "app:app"]
