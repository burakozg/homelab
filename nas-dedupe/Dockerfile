# rmlint finds the identical files; scan.py decides which copy may go.
FROM debian:trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends rmlint python3 \
 && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LANG=C.UTF-8 LC_ALL=C.UTF-8
COPY scan.py /app/scan.py
ENTRYPOINT ["python3", "/app/scan.py"]
CMD ["scan", "/config/dedupe.toml", "/data", "/out"]
