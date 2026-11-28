FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt && pip check
COPY main.py /app/main.py

ENTRYPOINT ["python", "/app/main.py"]
