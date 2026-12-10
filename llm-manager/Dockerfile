# Standard library only, so there is nothing to install. The registry's data is
# NOT baked in: it lives in the bind-mounted /data (state.json), seeded once from
# seed.json on first start.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data
WORKDIR /app
COPY manager.py admin.html seed.json ./
EXPOSE 8080
CMD ["python", "manager.py"]
