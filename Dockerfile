FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLATE_DATA=/data PLATE_HOST=0.0.0.0
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt && useradd --system --uid 10001 --create-home relay && install -d -o relay -g relay /data
COPY plate_relay/ plate_relay/
USER relay
EXPOSE 8000
CMD ["python", "-m", "plate_relay", "serve"]
