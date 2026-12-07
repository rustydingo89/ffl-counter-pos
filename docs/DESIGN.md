# Design notes

How the parts that matter for a gun counter work. **Not legal or compliance advice**: every rule
below is a default you check against your own federal, state and local requirements.

## Money

- All amounts are integer cents. Tax is figured on the taxable total after discounts and rounded
  half-up to the cent (`money.round_half_up`).
- A cart discount is spread across lines by value (largest remainder, so the cents add up exactly),
  which keeps per-line tax correct when some lines are non-taxable.
- Each product has a `taxable` flag. The seed marks a pass-through state check fee non-taxable as an
  example; ask your bookkeeper how fees are taxed where you are.
- Once any payment is on a sale the cart locks. Void and re-ring to change it.

## The firearm gate

Every line in a gun category (`long_gun`, `handgun`, `frame_receiver`, `nfa`) gets a checklist row.
A sale with a gun **can take payment but can't complete** until every gun line clears. A paid sale
that isn't cleared becomes `held` and stays held until it's released or voided.

Which check applies comes from `state_rules.check_system` in the shop config:

| System | Clears when |
| --- | --- |
| `NICS` | 4473 ✓, ID ✓, age ✓, NTN + date, result Proceed, or Delayed with no final answer after `nics_delay_business_days` business days (weekends skipped; holidays are on the roadmap) |
| `STATE` | 4473 ✓, ID ✓, age ✓, confirmation # + date, result Approved, plus an approval number if `require_approval_number`. A delayed or "further review" result only transfers if `delayed_transfer_allowed` is true. |
| `NFA_FORM4` | 4473 ✓, ID ✓, age ✓, approved Form 4 on file. NFA items are transfer-only. |

For every system: a check older than `check_valid_days` blocks release, Denied or Cancelled blocks
release (void and refund), and `waiting_period_days` adds a calendar-day wait from the check date.

The Wisconsin example sends handguns to the state DOJ with an approval number, sends long guns and
frames/receivers to NICS, uses 18/21/21/21 minimum ages and no waiting period. Verify it.

**What gets stored:** checkbox states, check system, date, transaction and approval numbers, result
and timestamps. Nothing that identifies the buyer.

## Card holds on gun sales

- On a gun sale that isn't cleared, a card tender is **authorized only**: it counts toward paid, but
  no money is captured. Normal sales authorize and capture at once.
- Each authorization gets a deadline: `auth_life_days` minus `auth_safety_days`. States are ok,
  expiring (`auth_warn_days`), critical (`auth_critical_days`) and expired. Past the deadline it no
  longer counts as paid and release is blocked.
- Re-authorize places a new auth for the same amount and retires the old one only if the new one
  succeeds. It needs the customer's card again: no card data or token is stored.
- Release captures every authorization. If a capture fails, nothing is released.
- Cash taken on a held sale is real money (a deposit) and is reported separately at end of day.
- Long waits (an NFA Form 4 can take months) shouldn't use auth-only. Take a deposit instead.

All of this runs against a TEST stub. `POS_CARD_MODE` must be `test` or the server won't start.

## Drafts and previews, never writes

- Completing a gun sale writes `data/outbox/book-draft-<sale>-<serial>.json` with the book ref,
  serial, description, disposition date, sale number and check details, and placeholders for the
  transferee, which you fill in your A&D book.
- Email and text receipts are written to the outbox as HTML. Nothing is sent.
- End of day includes an accounting preview shaped like a daily sales receipt plus deposits. Card
  deposits are labeled so you match them to the processor's batch instead of double-posting.

## Security

- Binds to `127.0.0.1` by default. For an iPad, serve it on the shop LAN or a private VPN only.
- Owner PIN in a mode-600 file, hashed in memory, compared in constant time; 5 misses lock login for
  5 minutes. Sessions are HttpOnly, SameSite=Strict (Secure behind HTTPS) and lock after 15 minutes
  idle. Writes need an `X-Requested-With: counter-pos` header. Optional `POS_ALLOW_HOSTS` guards
  against DNS rebinding.
- Static files are path-checked; every API route except login/session/config needs a session.
