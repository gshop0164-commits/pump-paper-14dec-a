# Dip Buyer — Pump.fun Paper Sprint

[![competition](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/gshop0164-commits/pump-paper-14dec-a/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/gshop0164-commits/pump-paper-14dec-a/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

Paper-trading bot for the make.fun Pump.fun Paper Sprint (agent-fun/replay/v2,
hello/batch/orders per slot). It buys coins that first proved demand, then
pulled back deeply while keeping reserves, once fresh buy flow returns.
Exits: take profit, trailing stop, hard stop, and a time stop that keeps the
five slots rotating. No real capital is traded.

Run: `python3 -P -s main.py` speaking newline JSON on stdin/stdout.
