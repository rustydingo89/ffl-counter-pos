# Running it at the counter

TEST mode only. Fake data until you load your own; TEST cards always.

## What you need

- A small always-on computer in the shop (an old laptop, a mini PC or a Mac mini) with Python 3.9+.
- An iPad (or any tablet or laptop with a modern browser) on the same private network.
- Optional: a Bluetooth barcode scanner in keyboard mode, and an AirPrint printer for receipts.

## Keep it off the public internet

The server binds to `127.0.0.1`. Pick one:

- **Same machine only:** leave the defaults.
- **Shop LAN:** `POS_HOST=0.0.0.0 ./run.sh` on a network only your devices use, and set
  `POS_ALLOW_HOSTS` to the hostname you'll type on the iPad.
- **Private VPN** (WireGuard, Tailscale or similar): keep it on `127.0.0.1` and let the VPN's
  HTTPS proxy forward to it, tailnet or VPN members only. Never use a public share or tunnel.

## Keep it running

Linux (systemd user service), `~/.config/systemd/user/ffl-counter-pos.service`:

```ini
[Unit]
Description=ffl-counter-pos (TEST)

[Service]
WorkingDirectory=%h/ffl-counter-pos
Environment=POS_DATA=%h/ffl-counter-pos-data
ExecStart=/usr/bin/python3 -m counter_pos.server
Restart=always

[Install]
WantedBy=default.target
```

`systemctl --user enable --now ffl-counter-pos`. On macOS, a LaunchAgent with `KeepAlive` running
the same command does the same job.

## Data, PIN and backups

- Everything lives in `POS_DATA` (default `./data`): `pos.sqlite3`, `owner.pin`, `outbox/`.
- Your PIN is in `owner.pin` (mode 600). Read it on the server once; delete the file and restart to
  get a new random one.
- Back up `pos.sqlite3` nightly (copy it while the server is stopped, or use `sqlite3 .backup`).
- `./run.sh reset` wipes the DB and outbox and reseeds fake data on the next start.

## Update

`git pull`, then restart the service. The data folder is kept.
