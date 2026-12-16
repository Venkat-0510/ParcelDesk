# ParcelDesk

Local VRL shipment tracker with bulk LR entry, status refresh, customer notes, COD amounts and manual resolution.

## Run locally

Install Python 3.10+ and Google Chrome. From this folder on Linux run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
./Start.sh
```

Open http://127.0.0.1:8765/ and paste 10-digit LR numbers into Add LRs. Adding or refreshing sends LR numbers to VRL through Chrome. Lookups depend on the VRL website layout. Use Refresh open to retry failed checks.

Keep this single-user app on localhost. Customer information is stored in parcels.db in plain text. Keep private backups outside Git.
