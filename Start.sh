#!/bin/sh
cd "$(dirname "$0")" || exit 1
echo "ParcelDesk · http://127.0.0.1:8765 · Ctrl+C to stop"
exec python3 server.py
