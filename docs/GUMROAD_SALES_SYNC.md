# Gumroad sales sync

**Built** (`modules/gumroad_sales_sync.py`, table `gumroad_sales`, created on first use)
- Whole sales history imported from Gumroad's `/sales` API on the first reconcile (paged, 429/5xx retried with backoff, bad token not retried). The "history imported" flag is only set when every page was read.
- Per sale: sale id (primary key, so no duplicates), checkout reference, product, email, amount, currency, time, refunded / partially refunded / chargeback, test flag, verified flag, matched Discord user + method.
- Matching: exact checkout reference in `payment_logs`; else buyer email only if every earlier reference-matched sale with that email belongs to one user. Everything else stays unmatched.
- Webhook: every ping is recorded, then re-read from the API; only API-confirmed data is marked verified. A verified full refund/chargeback revokes the premium that sale paid for, once, unless another completed premium payment still covers the server. User plans and other products are flagged for manual review. Partial refunds are recorded only.
- Reconcile runs in the existing 30 min payment-watch loop: last 30 days each run, whole history every 24th run.
- Premium is never granted by the import. Activation stays with `process_gumroad_ping` / `payment_recover` (product, price and API checks, atomic claim).

**Next**
- Owner command/button to show `totals()` and run a full re-import on demand.
- Decide how user-scoped plans (level pass, etc.) should end on refund.
