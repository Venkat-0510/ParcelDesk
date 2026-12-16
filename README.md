# ParcelDesk for a Hostinger VPS

This private single-user deployment needs a Linux VPS with Docker Engine and Compose v2. It starts with an empty database. See LOCAL.md for a separate laptop installation.

## 1. Start the app on the VPS

Upload the ZIP to a private folder outside the web root. Extract it, open a VPS terminal in the folder containing compose.yaml, then run

```sh
docker compose up -d --build
docker compose ps
docker compose logs --tail 40
```

The first build downloads Python dependencies and Chromium. The service restarts with Docker. Keep the same folder name for future deployments so Compose uses the same volume.

## 2. Open privately from your laptop

Stop the laptop copy first to free port 8765. In your laptop terminal replace USER and VPS_IP with your SSH login and server address. Add -p PORT if your SSH port differs from 22.

```sh
ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:8765:127.0.0.1:18765 USER@VPS_IP
```

Leave that terminal open and visit http://127.0.0.1:8765/ exactly. The app checks this address. Ctrl+C closes your tunnel and leaves the VPS running. Reconnect with the same command.

The app has no built-in login. Keep the port private. Do not publish it on a public IP or domain. A public-facing installation would need authentication, HTTPS and changes to the allowed host and origin.

## 3. Test and maintain

Add one real LR and verify its route and status against VRL before importing a batch. VRL access from your VPS needs testing. Lookups run on add and manual refresh. There is no scheduled refresh. Only the LR goes to VRL. Customer details and COD amounts stay in the SQLite volume.

Create a private backup on the VPS after pending checks finish.

```sh
umask 077
docker compose exec -T parceldesk python -c "import sqlite3; sqlite3.connect('/data/parcels.db').backup(sqlite3.connect('/tmp/copy.db'))" && docker compose cp parceldesk:/tmp/copy.db ./backup-$(date +%Y%m%d-%H%M%S).db
```

Keep backups private. Use docker compose stop to pause and docker compose start to resume. Never use down -v unless you intend to delete all records.
