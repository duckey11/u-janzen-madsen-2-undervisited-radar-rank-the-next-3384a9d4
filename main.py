"""Undervisited Radar: rank the Roblox games most likely to break out.

Reads one snapshot JSON from a *.in file in MAKEFUN_INPUT_DIR (default
/input) and writes {"ranked": [...]} to the same-named *.out file in
MAKEFUN_OUTPUT_DIR (default /output).

Method (fitted on the 12 public practice snapshots, whose 30-day outcomes
are known):

* Only games with visits < 25000 are eligible. A game breaks out when its
  visits plus its next 30 days of visits reach 100000, so it needs roughly
  75000+ further visits, about 2500 a day.
* Games older than 60 days never broke out in practice, and games whose
  growth window has closed (age > 45) are projected flat.
* A one-day spike that fades (peak far above the week's median, then a
  sharp fall, or a last day more than 5x the prior median) never led to a
  breakout in practice, so spiked games are never picked.
* Otherwise each game is scored by a structural forecaster: the current
  level (median of the last up-to-7 active days) times a growth curve.
  The daily log-growth rate comes from a Theil-Sen fit over the active
  days; the growth is assumed to last D more days (D fitted from the
  favourite share, the session length and the week's platform drift) and
  then stay flat. Games already shrinking are projected with exponential
  decay instead. The forecast is turned into a breakout probability
  against the visits still needed.
* Games released 4 or fewer days ago have too little history for a trend,
  so they get a separate logistic score from launch level, favourite
  share, session length and the week's drift: in a viral week a strong
  launch often takes off, in a dead week it fizzles.
* The week's platform drift (day-14 over day-1 total visits of the
  established games) separates dead weeks cleanly: below 0.88 the answer
  is the empty list, because any pick in a week with no breakout scores 0.
* Otherwise the list holds the games whose breakout probability is at
  least 0.25, best first, at most 10. In a quiet week that is only a few
  picks, which matters: extra picks inflate the score's denominator.

Deterministic: no randomness, no network, no clock, no reads outside the
input file. Pure standard library.
"""

import json
import math
import os
import statistics

# --- fitted constants (least squares / logistic fit on the 12 practice
# snapshots; see README for the derivation) ---
# Growth duration: D = D_A + D_FAV * fav + D_SESS * sess + D_DRIFT * bdrift
D_A = -5.9306
D_FAV = 57.2001
D_SESS = 0.0802
D_DRIFT = 9.3575
# Breakout probability for growing games:
#   P = Phi(log(forecast / need) / SIGMA)
SIGMA = 1.1
# Young-game logistic weights for
#   [1, log1p(base), fav, sess, bdrift, log1p(base) * (bdrift - 1)]
YOUNG_W = (-2.2425, 0.0136, 0.2013, 0.0723, -2.2777, 0.8771)

R_CAP = 0.25        # fastest daily log-growth rate credited
AGE_CUT = 45        # growth window closes after this many days
DRIFT_EMPTY = 0.88  # platform drift below this: answer the empty list
P_MIN = 0.28        # minimum breakout probability for a pick
P_MIN_YOUNG = 0.155  # lower bar for games with at most 4 days of history
MAX_PICKS = 10
BREAKOUT_AT = 100000
ELIGIBLE_BELOW = 25000


def _phi(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _theil_sen_log_slope(values):
    """Median pairwise slope of log1p(daily visits) over active days."""
    logs = [math.log(v + 1.0) for v in values]
    n = len(logs)
    if n < 2:
        return 0.0
    slopes = []
    for i in range(n):
        li = logs[i]
        for j in range(i + 1, n):
            slopes.append((logs[j] - li) / (j - i))
    return statistics.median(slopes)


def _is_spike(daily, age):
    """True when the last week holds a one-day spike that is fading.

    A spike is a peak more than 3x the week's median whose last day has
    already fallen below 60% of the peak, or a last day more than 5x the
    median of the days before it. In the practice data 225 games spiked
    and none of them broke out.
    """
    active = daily[-min(age, 14):] if daily else []
    window = active[-min(7, len(active)):]
    if len(window) < 3:
        return False
    med = statistics.median(window)
    if med <= 0:
        return False
    peak = max(window)
    last = window[-1]
    if peak > 3.0 * med and last < 0.6 * peak:
        return True
    if len(window) >= 4:
        prior = statistics.median(window[:-1])
        if prior > 0 and last > 5.0 * prior:
            return True
    return False


def _growth_forecast(base, rate, age, fav, sess, bdrift):
    """Projected visits over the next 30 days for a growing game."""
    r = min(max(rate, -0.30), R_CAP)
    if r < 0.0:
        # Shrinking: exponential decay, no plateau.
        g = 1.0 + r
        return base * g * (1.0 - g ** 30) / (1.0 - g)
    if r < 1e-9:
        return 30.0 * base
    if age > AGE_CUT:
        return 30.0 * base
    duration = D_A + D_FAV * fav + D_SESS * sess + D_DRIFT * bdrift
    duration = min(max(duration, 0.0), 30.0)
    if duration <= 0.0:
        return 30.0 * base
    g = 1.0 + r
    growing = ((g ** duration - 1.0) / r) * g
    flat = (30.0 - duration) * g ** duration
    return base * (growing + flat)


def _young_probability(base, fav, sess, bdrift):
    """Breakout probability for a game released at most 4 days ago."""
    lb = math.log1p(base)
    feats = (1.0, lb, fav, sess, bdrift, lb * (bdrift - 1.0))
    z = sum(w * f for w, f in zip(YOUNG_W, feats))
    z = max(min(z, 30.0), -30.0)
    return 1.0 / (1.0 + math.exp(-z))


def _score_game(game, bdrift):
    """Breakout probability for one eligible game, or 0.0 if hopeless."""
    daily = game.get("daily_visits") or []
    age = int(game.get("days_since_release") or 1)
    if age < 1:
        age = 1
    visits = int(game.get("visits") or 0)
    if visits >= ELIGIBLE_BELOW:
        return 0.0
    if _is_spike(daily, age):
        return 0.0
    window = daily[-min(7, age):] if daily else []
    base = float(statistics.median(window)) if window else 0.0
    fav = float(game.get("favorites") or 0) / max(visits, 1)
    sess = float(game.get("avg_session_min") or 0.0)
    if age <= 4:
        return _young_probability(base, fav, sess, bdrift)
    active = daily[-min(age, 14):] if daily else []
    rate = _theil_sen_log_slope(active)
    forecast = _growth_forecast(max(base, 1.0), rate, age, fav, sess, bdrift)
    need = BREAKOUT_AT - visits
    if need <= 0:
        return 0.0
    return _phi(math.log(max(forecast, 1.0) / need) / SIGMA)


def rank_snapshot(snapshot):
    """Return the ranked list of game ids for one snapshot dict."""
    games = snapshot.get("games") or []
    eligible = [g for g in games
                if isinstance(g, dict)
                and int(g.get("visits") or 0) < ELIGIBLE_BELOW]
    if not eligible:
        return []
    # Platform drift from the established games (visits >= 25000): the
    # ratio of their total visits on the last day to the first day.
    big = [g for g in games
           if isinstance(g, dict)
           and int(g.get("visits") or 0) >= ELIGIBLE_BELOW]
    day1 = sum((g.get("daily_visits") or [0])[0] for g in big)
    day14 = sum((g.get("daily_visits") or [0])[-1] for g in big)
    bdrift = (day14 / day1) if day1 > 0 else 1.0
    if bdrift < DRIFT_EMPTY:
        return []
    scored = []
    for game in eligible:
        p = _score_game(game, bdrift)
        bar = P_MIN_YOUNG if int(game.get("days_since_release") or 1) <= 4 else P_MIN
        if p >= bar:
            scored.append((p, str(game.get("id"))))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [gid for _, gid in scored[:MAX_PICKS]]


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    try:
        names = sorted(os.listdir(in_dir))
    except OSError:
        names = []
    inputs = [n for n in names if n.endswith(".in")]
    if inputs:
        os.makedirs(out_dir, exist_ok=True)
    for name in inputs:
        stem = name[:-3]
        ranked = []
        try:
            with open(os.path.join(in_dir, name), "r", encoding="utf-8") as fh:
                snapshot = json.load(fh)
            ranked = rank_snapshot(snapshot)
        except Exception:
            ranked = []
        out_path = os.path.join(out_dir, stem + ".out")
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"ranked": ranked}, separators=(",", ":")))
            fh.write("\n")
        # Only chmod a file this program wrote itself, never the directory.
        os.chmod(out_path, 0o644)


if __name__ == "__main__":
    main()
