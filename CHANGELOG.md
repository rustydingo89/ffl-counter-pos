# Changelog

All notable changes. Dates are America/Chicago.

## [0.1.0] - 2026-12-06

First public cut, generalized from a working counter prototype built for one small Wisconsin FFL.

### Added
- iPad counter register: UPC scan, search by name/SKU/brand/serial, categories, quantity, line and
  cart discounts, void.
- Cash with change, TEST card reader with keyed fallback, split tender.
- Firearm transfer checklist per gun line (4473, ID, age, NICS / state check / Form 4), with held
  sales, NICS delayed business days, check expiry, denials and waiting periods.
- Auth-only card holds on held gun sales with expiry tracking, re-authorize, void and capture on
  release.
- A&D disposition draft files, outbox receipts, end of day / Z report with an accounting preview.
- Owner PIN login, idle lock, lockout, audit log; clerk role in code but disabled.
- **Shop config file** (`config/shop.json`, `POS_CONFIG`) for shop name, tax components and state
  rules, with validation and plain error messages. Wisconsin is the default example; NICS-only and
  state-check-with-waiting-period templates included.
- Not-legal-advice disclaimer in the README, the login screen, the app footer, the transfer
  checklist, the config files and the server banner.
- `./run.sh demo` (throwaway data folder and one-time PIN) and `./run.sh check-config`.
- 72 stdlib tests (core, API, auth, config, a no-network-imports guard) on Python 3.9–3.13, plus
  headless Chrome UI tests, in GitHub Actions.
