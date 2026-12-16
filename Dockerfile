FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PARCELDESK_CONTAINER=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/* && useradd -m parcel && mkdir /data && chown parcel:parcel /data && chmod -R a+rX /opt/browsers
COPY server.py index.html ./
USER parcel
CMD ["python","server.py"]
