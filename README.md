[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/Masque999/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/Masque999/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)

# Pump.fun 6H Paper Sprint bot

A deterministic paper-trading bot for make.fun's pumpfun-replay harness.
It watches each new coin's order flow in every batch from the hello
message on, buys young coins whose recent flow is strongly net-buying
from many distinct wallets while the bonding curve is still small, and
places its orders within the slot, position and size caps. Exits are a
profit lock, a trailing stop from the peak value, a hard stop loss, a
time stop and a staleness exit. No clock, no randomness: the same
batches always produce the same orders.

## Run it

```sh
python3 -P -s main.py
```

It speaks agent-fun/replay/v2 on stdin/stdout: one hello line, then a
batch per slot, answering each batch with its orders for that slot.
