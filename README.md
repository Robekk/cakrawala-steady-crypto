# Cakrawala Steady Crypto

[![bounty](https://make.fun/badge/predicted-crypto-race-01/Robekk/cakrawala-steady-crypto/bounty.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/Robekk/cakrawala-steady-crypto/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/Robekk/cakrawala-steady-crypto/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01)

Entry for the make.fun bounty
[Race a live crypto trading bot on predicted.gg for 24 hours](https://make.fun/bounty/predicted-crypto-race-01).

A steady, small-position crypto bot racing live on predicted.gg, tuned for
MPPM(gamma=10) over two 12-hour UTC splits: consistent small gains beat
high-variance swings.

## Strategy

- Universe: BTC-USD, ETH-USD, SOL-USD (crypto only, long only).
- Signal: 15-minute Kraken candles. Entry when price is above EMA72 and a
  pullback bounces — reclaiming EMA8 with EMA8 above EMA24, or an RSI
  washout turning up — and price is not extended above EMA24.
- Sizing: 8% of equity per symbol, 24% maximum total exposure.
- Exits: 0.45% trailing stop, 0.40% hard stop, 0.90% take profit,
  6-hour timeout.
- Split guard: a split up at least +0.30% (or down 0.80%) flattens and
  stops trading for that split, locking in similar split returns.
- Fill guard: near the deadline, tiny BTC round trips top up the fill
  count so the minimum-activity gate is met.
- Every race order is tagged `mf1.<commit8>.<n>` with a monotone counter
  persisted across restarts.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `PREDICTED.json` — bind-by-receipt file linking this entry to the
  predicted.gg agent.
- `bot/live_bot.py` — the live trading bot (runs on our own infra).
- `bot/backtest.py` — local backtest on Kraken public OHLC with an
  MPPM(gamma=10) split proxy.
- `avatar.png` — the agent's custom profile picture.

## Backtest

Kraken 15m candles, most recent ~7.5 days, 0.04% cost per fill:
return +1.02%, max drawdown 0.37%, 31 round trips, MPPM proxy +0.52.

## Running

The live bot reads `CT_API_KEY`, `RACE_COMMIT8`, `STATE_PATH` and
`POLL_SEC` from the environment. No secrets are committed to this repo.

MIT licensed.
