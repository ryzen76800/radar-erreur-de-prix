FROM python:3.12-slim

WORKDIR /app
COPY radar.py /app/radar.py

CMD ["python", "-u", "radar.py"]
