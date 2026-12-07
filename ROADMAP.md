# Roadmap

A short backlog for small FFLs using or adapting this at the counter. Work ships weekly (by
Thursday) with tests. Anything that touches real money or real records stays behind TEST mode until
a maintainer and a real dealer have reviewed it. Not legal or compliance advice.

## Now (next week)

- **Federal holiday table** for the NICS delayed business-day count (today it skips weekends only),
  with a config switch for state holidays.
- **Friendlier first run:** `./run.sh init` that copies the example config, asks for shop name,
  state and tax rate, and runs `check-config`.
- **Load your own products:** CSV import for SKU, UPC, name, category, price, taxable, qty and
  serials, with a dry-run report.

## Next

- Returns and exchanges on completed sales (non-firearm first; guns need a book acquisition).
- Layaway / special-order deposits for long waits such as NFA Form 4, instead of auth-only.
- Receipt return-policy text from config; thermal printer layout.
- A processor adapter interface (authorize, capture, void) with the TEST stub as the only
  implementation, so a shop can write its own against its processor's SDK.

## Later

- Offline PWA mode for cash-only, non-firearm sales.
- Camera barcode scanning on the iPad.
- Tax-exempt sales with a certificate reference.
- Export A&D drafts as CSV for bulk entry.

## Done this week (Dec 6–10, 2026)

- v0.1.0: generalized from a one-shop prototype. Config-driven tax and state rules (WI default),
  disclaimer everywhere it matters, fake seed data, 72 unit tests plus browser tests in CI.
