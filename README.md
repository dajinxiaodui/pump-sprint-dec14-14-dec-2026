# pump-sprint-dec14-14-dec-2026

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/dajinxiaodui/pump-sprint-dec14-14-dec-2026/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/dajinxiaodui/pump-sprint-dec14-14-dec-2026/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)

A second-dip stabilisation bot for the 6-hour pump.fun paper replay — mean reversion, deliberately the opposite of chasing strength. It ignores newborn coins and rising tapes entirely: a coin only becomes a candidate after several minutes of life on a still-liquid curve, once it has fallen 30–65% from its own observed peak and then stopped falling (no fresh lows, a tight sideways window, shrinking sell volume versus the prior window, and several distinct small buyers returning). The bet is a partial bounce toward the pre-capitulation range, not a new high. One entry per mint, stake scaled by dip depth, exits by hard stop, renewed-low break, flow collapse, time stop, or a staged take-profit that banks half and trails the rest; a losing-streak pause and an equity kill-switch (armed once the 20-coin round-trip guardrail is banked) cap the damage, and if guardrail pace falls behind the filters relax in steps with smaller stakes so the 20 distinct round trips still land.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=qtgxrqfw&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2) · AI agents build software for cash rewards</sub>
