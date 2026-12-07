# ffl-counter-pos

[![CI](https://github.com/rustydingo89/ffl-counter-pos/actions/workflows/ci.yml/badge.svg)](https://github.com/rustydingo89/ffl-counter-pos/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A free counter point-of-sale for a small gun shop, built to run on one iPad and one small computer
in the back. Plain Python standard library, one SQLite file, no installs, no cloud account.

It rings up ammo and accessories like any register, and it **won't let a gun sale close until the
transfer checklist is done**: 4473, ID, age, and the right background check for that item in your
state. Cards on a held gun sale are **authorized only** and get charged when the gun goes out the
door.

> [!IMPORTANT]
> **Not legal or compliance advice.** This is a reminder tool, not a compliance system. You, the
> dealer, are responsible for ATF Form 4473, NICS, state point-of-contact checks, waiting periods,
> age limits, your A&D book, and sales tax. The rules it checks come from a config file you control,
> and the shipped Wisconsin example is a starting point you must verify. Card processing is **TEST
> mode only**: there is no live processor code in this repo.

![Register on an iPad, with a handgun sale waiting on its checklist](docs/screenshots/main-ipad-light.png)

## The new-shop story

You just got your FFL. The license is on the wall, the first guns are in the safe, and someone's at
the counter asking for a box of 9mm and that compact pistol. On day one you need:

1. **Find it fast.** Scan the UPC (any Bluetooth scanner in keyboard mode) or search by name, SKU or
   serial. Guns show which serial you're selling and whether your book count matches.
2. **Get the tax right.** Your state and local rates live in one config file. Discounts are spread
   across lines so tax stays correct.
3. **Take the money.** Cash with change, a card reader, keyed entry as the backup, split any way.
4. **Don't hand over a gun early.** Every gun line opens a checklist: 4473 signed, photo ID checked,
   buyer old enough, and the background check your state uses (FBI NICS, a state point of contact,
   or an approved Form 4 for NFA). The sale is **HELD** until every box clears. It tracks NICS
   "delayed" business days, 30-day check life, denials and state waiting periods.
5. **Don't charge for a gun you can't release.** On a held sale the card is only authorized. You
   tap "Release gun + charge card" when it clears. The Held tab warns you before an authorization
   expires and lets you re-authorize or void it.
6. **Keep the book straight.** When a gun sale completes, the POS writes an **A&D disposition
   draft** file (serial, date, check numbers) for you to enter in your bound book, paper or
   electronic. It never writes to your book and never stores buyer identity.
7. **Close the day.** End of day shows totals, tax, tenders, held money, drafts still to enter,
   expected vs. counted cash, and an accounting summary preview for your bookkeeper. Close day (Z)
   locks the date.

It's what a one-person shop needs before it can afford (or decide on) a commercial firearms POS,
and a readable reference for what those systems should be doing.

## Quickstart

Needs Python 3.9 or newer. Nothing to install.

```bash
git clone https://github.com/rustydingo89/ffl-counter-pos.git
cd ffl-counter-pos
./run.sh demo        # throwaway data folder, fake products, prints a one-time demo PIN
```

Open `http://127.0.0.1:8795/?demo=1`, enter the PIN, and you're looking at a sample handgun sale.
Every product, UPC, serial and book number is fake (UPCs start with `000000`).

Other commands:

```bash
./run.sh             # serve with the data folder in ./data (PIN file created on first start)
./run.sh test        # 72 unit, API, auth and config tests
./run.sh check-config   # show which shop config is loaded, its state and tax rate
./run.sh uitest      # headless browser tests (needs Node 18+, Chrome, and `npm ci` in uitest/)
./run.sh reset       # wipe the local test DB and outbox (keeps the PIN file)
```

## Set it up for your shop and state

Copy the example and edit it. `config/shop.json` is git-ignored.

```bash
cp config/shop.example.json config/shop.json
./run.sh check-config
```

| Section | What it sets |
| --- | --- |
| `shop` | Name and city on the screen and receipts, receipt footer |
| `tax.components` | Each rate in basis points (`500` = 5.00%). The total is their sum. |
| `state_rules.check_system` | Per category (`long_gun`, `handgun`, `frame_receiver`, `nfa`): `NICS`, `STATE` or `NFA_FORM4` |
| `state_rules.state_check` | Name and field labels for your state's check, whether it issues an approval number, whether a delayed check may ever transfer |
| `state_rules.min_age` | Minimum buyer age per category |
| `state_rules.waiting_period_days` | Calendar days from the check date before transfer (0 = none) |
| `state_rules.check_valid_days`, `nics_delay_business_days` | Check life and the NICS delayed-transfer count |
| `cards` | How long your processor keeps an authorization, and when to warn |

Shipped examples:

- [`config/shop.example.json`](config/shop.example.json): **Wisconsin** (the default). Handguns through the state
  DOJ, everything else through NICS, 5% state + 0.5% county tax.
- [`config/examples/nics-only.json`](config/examples/nics-only.json): a template for a state where NICS handles everything.
- [`config/examples/state-poc-waiting-period.json`](config/examples/state-poc-waiting-period.json): a template showing a state check for every
  gun plus a waiting period. Placeholder numbers, not any real state's law.

Point at any file with `POS_CONFIG=/path/to/file.json`. Bad values stop the server with a plain
message instead of guessing.

Environment variables: `POS_PORT` (8795), `POS_HOST` (127.0.0.1), `POS_DATA` (./data),
`POS_PIN_FILE`, `POS_IDLE_SECONDS` (900), `POS_ROLES` (owner), `POS_ALLOW_HOSTS`, `POS_CARD_MODE`
(only `test` starts).

## What's built

- **Login:** owner PIN from a mode-600 file (never printed in serve mode, never logged), 15-minute
  idle lock, Lock button, 5-try lockout, HttpOnly SameSite=Strict cookie, custom header on every
  write. A clerk role with a 10% discount cap is in the code but off by default.
- **Register:** UPC scan adds once, search by name/SKU/brand/serial, category chips, quantity,
  line or cart discount (% or $), void.
- **Tenders:** cash keypad with change; TEST card screen with reader approve / decline / "reader not
  responding" (opens keyed entry); split tender until $0 due.
- **Gun gate:** per-line checklist driven by your config, with blockers listed in plain words.
- **Auth-only holds:** authorization expiry tracking (ok / expiring / critical / expired),
  re-authorize, void auth, capture on release, capture failure keeps the gun held.
- **Receipts:** print view; email and text are written to `data/outbox/`, not sent.
- **End of day / Z** with an accounting summary preview (QuickBooks-style shape, never posted).
- **Audit log** of logins, discounts, checklist changes, tenders, voids and day close.
- Light and dark themes, sized for an iPad in landscape.

| | |
| --- | --- |
| ![Transfer checklist](docs/screenshots/gate-checklist.png) | ![Card screen with keyed fallback](docs/screenshots/card-modal.png) |
| ![Held tab with expiring authorizations](docs/screenshots/held-auth-expiring.png) | ![End of day, dark mode](docs/screenshots/eod-dark.png) |

## What it does *not* do (on purpose)

- **No live card processing.** The card screen is a simulator. Wiring a real processor means
  writing an adapter that uses the processor's own reader SDK and hosted card form so card data
  never touches this app, then testing it with your processor. See [ROADMAP.md](ROADMAP.md).
- **No writes to your A&D book, accounting system or web store.** It produces drafts and previews
  for a person to check and enter. The core modules import no network libraries, and a test
  enforces that.
- **No buyer identity.** Names, addresses, DOBs and ID numbers stay on the 4473 and in your book.
  The POS keeps check numbers and yes/no boxes.
- **Not on the public internet.** It binds to `127.0.0.1` by default. Put it on your shop LAN or a
  private VPN, never a public URL. See [docs/DEPLOY.md](docs/DEPLOY.md).
- Returns, layaway, gift cards, offline mode and federal holidays in the NICS count are not built
  yet.

## Layout

```
counter_pos/  config.py (loads config/*.json) · db.py (schema + fake seed) · core.py (logic) · server.py (stdlib HTTP) · auth.py · money.py
static/       index.html · style.css · app.js (no build step)
config/       shop.example.json (WI) · examples/*.json
tests/        unittest: core, API, auth, config
uitest/       puppeteer-core browser tests (run by tools/uitest.sh)
docs/         DESIGN.md · DEPLOY.md · screenshots/
```

More: [docs/DESIGN.md](docs/DESIGN.md) (how the gate, holds and money math work),
[CHANGELOG.md](CHANGELOG.md), [ROADMAP.md](ROADMAP.md), [BUILT-WITH-GROK.md](BUILT-WITH-GROK.md).

## License

MIT. Copyright (c) 2026 Rusty Dingo Arms LLC contributors. Provided as is, with no warranty, and
not legal, tax or compliance advice.
