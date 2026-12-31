FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends git openssh-client && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --create-home chronicle && install -d -o chronicle -g chronicle /data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY chronicle chronicle
USER chronicle
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "chronicle.server"]
