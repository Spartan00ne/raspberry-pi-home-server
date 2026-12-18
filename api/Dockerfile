FROM python:3.15-alpine

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .

EXPOSE 8080

# Nicht root. Die Nummer reicht, der Benutzer braucht weder Name noch Home.
USER 10001:10001

# Das Root-Dateisystem ist im Betrieb nur lesbar (docker-compose.yml), gunicorn
# schreibt deshalb nur nach /dev/shm.
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "2", "--worker-tmp-dir", "/dev/shm", "--no-control-socket", "app:app"]
