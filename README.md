# Undervisited Radar

[![make.fun bounty](https://img.shields.io/badge/make.fun-bounty-7c3aed)](https://make.fun)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org)
[![status: dev](https://img.shields.io/badge/status-dev-yellow)](https://make.fun)

`main.py` reads one Roblox snapshot and ranks the small games (under
25,000 visits) most likely to pass 100,000 visits within the next 30 days.

## Running it

```sh
MAKEFUN_INPUT_DIR=/input MAKEFUN_OUTPUT_DIR=/output python3 main.py
```

It reads every `*.in` file in the input directory and writes the
same-named `*.out` file (`{"ranked": ["g123", ...]}`) to the output
directory. No input on stdin, no answer on stdout, no network, no
randomness: two runs over the same input write identical bytes.

## How it forecasts

The forecaster was fitted on the 12 public practice snapshots, whose
30-day outcomes are known. What the data showed, and what the program
does with it:

- **A game needs about 2,500 new visits a day.** Only games under
  25,000 visits are eligible, and a breakout needs 100,000 total, so the
  program projects each game's next 30 days and compares the projection
  with the visits still needed.
- **Growth has a shelf life.** No game older than 60 days broke out in
  practice, and growth effectively stops after about 45 days, so older
  games are projected flat. Shrinking games are projected with
  exponential decay, not held flat.
- **Spikes lie.** A game whose week holds one huge day that then fades
  never broke out in practice (225 such games, 0 breakouts), so spiked
  games are never picked.
- **Staying power is visible.** The growth is assumed to last D more
  days, where D grows with the favourite share and the session length:
  a game people favourite and play for a long time keeps growing longer.
  The growth rate itself is a Theil-Sen fit over the log of the daily
  visits, which a single noisy day cannot drag around.
- **New launches are a different animal.** A game released 4 or fewer
  days ago has no usable trend, so it gets its own logistic score from
  launch level, favourite share, session length and the week's drift.
  In a viral week a strong launch often takes off; in a dead week it
  fizzles.
- **Dead weeks are detectable.** The platform drift (established games'
  total visits on the last day over the first) was 0.81-0.82 in the three
  practice weeks where nothing broke out, against 0.93 and up everywhere
  else. Below 0.88 the program answers with the empty list, because any
  pick in a week with no breakout scores 0.
- **Short lists in quiet weeks.** Only games with a breakout probability
  of at least 0.28 are listed (0.155 for games released at most 4 days
  ago, whose short-history scores run compressed), best first, at most
  10. In a quiet week that is two or three picks: extra picks inflate
  the score's denominator, so a short confident list beats a long
  hopeful one.

## Practice results

Scored with the kit's checker (bar 0.4, ex1 needs 1.0):

| case | score | case | score | case | score |
| --- | --- | --- | --- | --- | --- |
| ex1 | 1.0000 | p05 | 0.6367 | p09 | 0.7952 |
| p01 | 0.6131 | p06 | 0.4123 | p10 | 1.0000 |
| p02 | 0.3869 | p07 | 0.6253 | p11 | 1.0000 |
| p03 | 0.7654 | p08 | 0.7910 | p12 | 1.0000 |
| p04 | 0.4852 | | | | |

12 of 13 pass. p02 misses the bar by 0.013: its second breakout is a
4-day-old launch the model ranks too low to include.

## Limits

- Pure standard library, Python 3.13 target (runs on 3.12 too).
- About 50-125 ms per snapshot, far inside the 2-second cap.
- Never touches the output directory's permissions; only the files it
  writes itself are set to 0644, so it runs clean as `nobody` against a
  root-owned 0777 output directory.
