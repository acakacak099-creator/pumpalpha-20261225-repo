# Lantern Inflow Rider — Pump.fun 6H Paper Sprint

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/acakacak099-creator/pumpalpha-20261225-repo/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/acakacak099-creator/pumpalpha-20261225-repo/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)

A deterministic paper-trading bot for make.fun's `pumpfun-replay/v2`
harness (`agent-fun/replay/v2`): it answers each batch with orders decided
only from the hello caps, the batch events and the slot clock.

Two lanes share the five position slots:

- **Main lane** — buys a coin once, only after its real SOL reserve has
  climbed into the 10–40 SOL band while fresh money is still arriving
  (net inflow over the last 120 slots, at least six buys from five
  distinct buyers, buy volume dominating sell volume). It pyramids in
  small steps only while inflow continues and price holds above cost,
  and exits mechanically: take-profit, trailing stop, hard stop, reserve
  collapse from its peak, stall, or maximum holding time.
- **Guardrail lane** — tiny 0.013 SOL round trips on young coins, at
  most two at a time and only while main positions are few, so the
  20-distinct-coin minimum bar is cleared cheaply without crowding out
  main signals.

Run it the way the grader does:

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

`vendor/makefun_bot.py` is the kit's own Python shim, vendored unchanged;
the strategy in `main.py` is original. Paper money only — no real funds
are traded. MIT licensed; see `LICENSE`.
