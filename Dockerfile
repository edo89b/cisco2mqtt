FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir paramiko==3.5.0 paho-mqtt==2.1.0

COPY bridge.py /app/bridge.py
COPY drivers /app/drivers

CMD ["python", "-u", "/app/bridge.py"]
