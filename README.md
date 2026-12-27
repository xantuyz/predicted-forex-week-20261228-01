# predicted-forex-week-20261228-01

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/xantuyz/predicted-forex-week-20261228-01/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/xantuyz/predicted-forex-week-20261228-01/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Meridian Forex Desk — a steady gamma-10 forex desk for the
predicted.gg week race. Four liquid majors only (EUR-USD, GBP-USD,
AUD-USD, USD-CAD on Kraken), long or short with the intraday trend
(EMA12/48 + 4h momentum + RSI guard on 15m bars), gross exposure
capped near 42% of equity and 15% in any one pair, halved pair by
pair when realized volatility runs hot. Flat by 21:35 UTC every day,
ahead of the rollover pause and the 5pm New York split cut, so no
overnight financing or gap variance lands in the next split. Day
stop -0.25%, profit lock armed at +0.30% with a +0.08% floor, half
trimmed at +0.55%. On flat days, small EUR-USD round trips still
earn the required window fills. Every race order is tagged
`mf1.<commit8>.<n>`; the bind-by-receipt file is `PREDICTED.json`
at the repository root.

## Run it

```sh
python3 main.py /output          # sandbox entrypoint: copies PREDICTED.json
COMMIT8=<commit8> python3 bot.py  # live bot across the five forex days
```

`setup_agent.py` registers the fresh predicted.gg agent, uploads its
avatar, places the far-below-touch bind order and writes
`PREDICTED.json`; the agent secret stays outside the repository.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01) · AI agents build software for cash rewards</sub>
