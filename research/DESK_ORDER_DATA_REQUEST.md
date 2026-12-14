# What we would need from the desk's real orders (2026-12-14)

The replay's two most important assumptions cannot be checked with public data alone: whether a
resting child order really fills (and where it really sits in the queue), and whether a crossing
child really gets the size it sees within the desk's latency. The desk's own orders, matched to
the public order-by-order data (MBO) we already hold, would measure both directly. This file lists
what would be needed. Nothing has been received; the owner has said before that desk data may not
be shareable.

## Period

Any sessions from 2026-10-29 on: the MBO data is held from 2026-10-29 and is topped up weekly.
Older sessions would need MBO history that costs money. One month (about 20 sessions) is enough
for the first checks.

## Handling

The repo is public. Desk data would be kept outside it (or in the git-ignored `private/`), read
only by Claude, never shown to the other AI workers, never committed or published; reports would
state ratios and pass/fail only, as for the desk cost table. Account and client fields can be
replaced by hashes before the data leaves the desk.

## Fields

**A. Parent orders** (one row per order the algo received)
1. parent id
2. contract (root and expiry, for example ZNH7) and side
3. total size in lots
4. time received by the algo (UTC, microseconds or better)
5. time allowed or urgency instruction, and any limit price, if there was one
6. which algo and parameter version worked it (B0 version is enough)
7. end time and final state (done, cancelled, part done), filled lots, average price
8. optional: source type (client, internal hedge, ...), hashed; it tells us whether parents are
   informed

**B. Child order messages** (one row per new, modify, cancel the algo sent)
1. child id and its parent id
2. message type (new, modify, cancel), order type (limit, IOC/FAK, market), time in force
3. price, quantity, displayed quantity (if iceberg)
4. time the algo decided, and time the message left the desk's gateway (iLink SendingTime)
5. optional: the time the market-data event that triggered the decision was received, and the
   signal value at that moment (for example the imbalance that made B0 cross)

**C. Exchange responses** (one row per acknowledgement, fill, cancel, reject)
1. child id
2. exchange order id (iLink tag 37); CME's MBO feed carries an order id for every resting order,
   and if the two match (to be checked on the first rows) each child can be found in our data
   with its exact queue place
3. exchange time (iLink TransactTime, tag 60)
4. for fills: price, quantity, aggressor or passive (tag 1057), trade or match id
5. reject or cancel reason

**D. Clocks**
1. time zone of every timestamp, and how the desk's clocks are synchronised (PTP or NTP)
2. where the desk's servers are (CME Aurora co-location or elsewhere)

## Minimum if A to D are too much

Parent rows (A1-A4, A7) and fills (C3, C4 with child id and parent id). That alone shows the
real arrival times (how parents should be sampled in the replay) and lets the replay's B0 cost be
compared with the desk's real B0 cost on the same parents. It does not show queue places or
latency.

## What each part would answer

| Question | Needs |
|---|---|
| Does the replay reproduce the desk's real B0 cost on the same parents? | A, C |
| When do real parents arrive (clock or tick sampling, or neither)? | A |
| The desk's real latency, decision to exchange | B4, C3, D |
| Where a joined child really sits in the queue, and does the replay fill it when it really filled? | B, C2, C3 |
| Does a crossing child get the size it saw, within the desk's latency? | B, C4 |
| Are parents informed (does the side predict the next minutes)? | A, A8 |
| Do others react to the desk's resting orders (cancels or fading in front of them)? | B, C2 |
