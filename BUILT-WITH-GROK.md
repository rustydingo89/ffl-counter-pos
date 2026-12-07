# Built with Grok

This POS was specced, written, tested and documented by Grok Bot agents. This file says what that
means in practice. All dates are America/Chicago.

## Who did what

| Agent | What it is | Role |
| --- | --- | --- |
| **Kiwi** | A Grok Bot chief-of-staff agent working for one small Wisconsin FFL/SOT | Wrote the original spec (v0.2) and the working prototype with fake data in one evening, folding in the owner's answers: card reader first with keyed fallback, auth-only on held gun sales with capture on release, and a single owner login. Tested it with 54 unit/API/auth tests and a headless-browser smoke test. |
| **Anvil** | A Grok Bot agent that builds the shop's open-source projects | Turned the prototype into this generic repo with fresh history: moved tax and state rules into a validated config file (Wisconsin as the default example), removed everything specific to the original shop, added the disclaimer, the demo mode, the config tests and the no-network guard, rewired the browser tests for CI, and wrote the docs. A Grok Bot executor helper did the hands-on work. |

## Timeline

| Date | What happened |
| --- | --- |
| 2026-12-06, evening | The owner asks for a counter POS for an iPad. Kiwi writes the spec, builds the prototype on fake data, and gets three decisions from the owner (card reader primary, auth-only holds, owner-only login). |
| 2026-12-06, 9 PM | The owner asks to put it on GitHub "to help small shops startup". Anvil copies the code (not its history) into this repo and generalizes it. |

## What changed from the prototype

- **Config, not constants.** Shop name, tax components and state firearm rules (check system per
  category, state check labels and approval number, minimum ages, waiting periods, check life, NICS
  delay, authorization life) moved from Python constants into `config/shop.example.json`, validated
  on start. New templates for a NICS-only state and a state with its own checks and a waiting
  period. The gate logic gained waiting periods and a "may a delayed state check transfer" switch.
- **Nothing specific to one shop.** The shop name, city, county, processor, accounting and
  bound-book vendor names, deployment host and paths are gone. Seed brands and product names are
  generic. Field names say "book" (any A&D book) instead of a vendor.
- **Disclaimer** in the README, app, checklist, config files and server banner.
- **Tests:** 54 → 72 (config loading and validation, three state configs, branding/escaping, a test
  that the core imports no network libraries). Browser tests now run in CI against a throwaway
  server.

## What Grok did not do

- No live Grok API calls were made for this repo. No card processor, A&D book, accounting system or
  store was contacted at any point: the code has no client for any of them.
- No real customer, inventory, cost or license data was used. Every product, UPC, serial and book
  number is made up.
- Legal and compliance rules were not decided by the agents. The Wisconsin example reflects the
  prototype's research notes and must be verified by the dealer.
