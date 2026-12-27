# Method

Short version for scouts: the [findings page](https://therhb.github.io/Meters-gained/).

## Study design

- **Premier League 2015/16 (`dev`) is exploratory.** Limits, bins, traits and corrections were chosen while looking at it.
- **La Liga 2015/16 (`holdout`) is the test.** The method was committed and tagged `method-v1`, then La Liga was run once. 
- method-v2: Q3 groups failed passes by where they ended, not as 0 m. Changed after the La Liga run; Q1, Q2 and Q4 are unchanged. The method-v1 results are in the git history.
- Decision rules, fixed beforehand. Q1, correlation between the two halves of the season: 0.5 or more is *repeatable*, 0.3 to 0.5 a *weak signal*, below 0.3 *not repeatable*. Q2 and Q3: if the 90% interval includes 0, the answer is *no detectable difference*.

## Definitions

Every action starts when a player receives the ball, and the clock starts there for quick and slow players alike. An action ends when the opponent takes possession; free kicks, throw-ins and corners won by the same team continue it. Metres are measured along the pitch only, on a 105 x 68 m pitch.

| Term | Meaning |
|---|---|
| Direct metres | how far the player's own pass or carry moved the ball towards goal; backwards is negative |
| Indirect (teammates') metres | what was added after the player's own action, up to 15 s after the reception; this includes his own later touches |
| Total metres | where the ball is 15 s after the reception, against where it was received; a loss stops the count and erases nothing |
| Sent forward (Q3 groups) | the player's carry plus his pass, as direct metres, except that a failed pass counts to where the ball ended, not as 0 m |
| Loss | the player's own failed pass (incomplete, out or offside), bad touch or dispossession; failed dribbles are not counted |
| xG after 15 / 30 s | xG of the team's shots in that time, penalties left out, per 100 actions in which the ball was kept; a shot before a loss counts as kept |
| Release time | seconds from reception to pass, capped at 10 |

Between two touches the ball is taken to move in a straight line. The SQL is in [`sql/views.sql`](sql/views.sql).

## Method

- **Input.** Receptions with x < 70 m, in the own team's possession, without goalkeepers. Only central midfielders (defensive and central, not attacking) are analysed; other outfield players serve only to measure team style.
- **Comparing like with like.** A value is compared with the mean of its cell: 12 zones (Q1, Q3, Q4) or 50 spots (Q2), each split by pressure.
- **Player values (Q1).** The player's mean difference from (position group, zone), then a regression weighted by receptions on the same difference of the team's outfield players outside central midfield. What is left over is added to the league mean. Minimum 500 receptions (400 passes for release time), 200 in each half for stability.
- **Intervals.** 90%, from 300 bootstrap resamples of whole matches with a fixed seed.
- Metres are shown per 10 receptions, losses and xG per 100. The findings page shows metres per reception.

## Results

### Q1: does a player repeat it?

| Trait | Premier League (dev) | La Liga (holdout) |
|---|---|---|
| Direct metres | 0.73 | 0.60, repeatable |
| By pass | 0.77 | 0.60, repeatable |
| By carry | 0.79 | 0.66, repeatable |
| Losses | 0.51 | 0.38, weak signal |
| Release time | 0.82 | 0.80, repeatable |
| Indirect metres (teammates) | 0.36 | 0.00 |
| Total metres | 0.54 | 0.28 |
| Midfielders with 500 receptions | 50 | 45 |

Indirect and total metres depend on teammates: they are reported, never used to rank players.

In La Liga, direct metres go mostly with metres by pass (correlation between traits 0.89), and metres by carry go with a longer release time (0.67). Counting backward metres as 0 keeps 9 of the top 10 players (8 in the Premier League).

![Metres by pass against metres by carry](results/players.png)

### Q2: quick (up to 1 s) against slow (over 2 s)

Difference inside each spot, averaged by spot size. La Liga, quick minus slow, with 90% interval:

| Outcome | Difference | Interval | Verdict |
|---|---|---|---|
| Total metres per 10 | -53.1 | -56.8 to -49.5 | lower |
| Direct metres per 10 | -88.3 | -90.6 to -85.4 | lower |
| Indirect metres per 10 | 35.2 | 31.6 to 38.4 | higher |
| Player's losses per 100 | 1.1 | 0.5 to 1.7 | higher |
| xG after 15 s per 100 kept | 0.04 | -0.05 to 0.13 | no detectable difference |
| xG after 30 s per 100 kept | -0.09 | -0.28 to 0.09 | no detectable difference |
| Actions with a loss within 15 s, per 100 | 8.6 | 7.8 to 9.4 | higher |
| Actions with a loss within 30 s, per 100 | 7.8 | 6.9 to 8.8 | higher |

The Premier League gave the same verdicts except for the player's own losses (no detectable difference there).

**This is not causal.** A player with more space can wait longer. Part of the gap in direct metres is also built in, because a carry takes time.

Check: among completed passes gaining 5 m or more, compared by where the pass ended and by pressure, teammates still added more after quick ones (10.2 m per 10 passes, 4.9 to 15.1).

### Q3: do the metres turn into chances?

Actions are grouped by how far forward the player sent the ball. La Liga, difference in xG per 100 actions, with 90% interval:

| Comparison | After 15 s | After 30 s |
|---|---|---|
| Forward minus not forward | 0.61 (0.55 to 0.67) | 0.73 (0.62 to 0.85) |
| Over 20 m minus 0 to 20 m | 0.85 (0.70 to 0.99) | 0.99 (0.77 to 1.20) |
| Forward, actions with a loss counted as 0 | 0.44 (0.39 to 0.49) | 0.40 (0.34 to 0.47) |
| Over 20 m, actions with a loss counted as 0 | 0.57 (0.47 to 0.68) | 0.50 (0.38 to 0.61) |

All are *higher*. The first two rows leave out actions where the team lost the ball before any shot, which flatters risky play. The check keeps those actions in, with xG 0. Its differences are smaller, but its verdicts are the same, in the Premier League too.

Within 30 s the ball was lost in 44.8 of 100 cases after balls sent over 20 m forward and in 41.9 after balls not sent forward (difference 2.9, 2.0 to 4.0).

Passes whose outcome the source gives as unknown or as an injury clearance are not failed passes here and still count as 0 m: 0.4% of the midfielders' receptions in La Liga, 0.3% in the Premier League.

### Q4: through the match

Descriptive, no verdict. Periods are 15 minutes; stoppage time belongs to the third and sixth.

![Five values by 15-minute period](results/quarters.png)

## The findings page

Display only: no verdict depends on it. Its content and layout were redesigned after the results were known.

- League averages per reception and each player's xG come from `results/{league}_display.json`, written by `run`. They are plain means of the same input rows.
- The sentence about lost balls compares balls sent over 20 m forward with balls not sent forward, within 30 s. The code picks its wording from the 90% interval of the difference.
- The player table is ranked by own metres only. All columns except xG are adjusted for position and team style, as in Q1. The league average row is the plain mean.
- The number under each value is a percentile among all midfielders in the table, computed as for the traits and shown as at most 99. For losses and release time the order is reversed, so higher always means fewer losses or a quicker pass.
- Player xG is not adjusted. Its correlation between the halves of the La Liga season, tested like the traits, is -0.03 (19 players with 200 kept actions in both), so the page says not to compare players on it.
- Teammates' metres do not repeat either (0.00), and are shown for context only.
- The second group, the highest players outside the top five clubs of the final table, was added after the results were known and is display only.

## Time to shot

This explains the 15 s and 30 s limits. In La Liga, 11% of the midfielders' receptions led to an open-play shot without a turnover or a stoppage, a median 18 s after the reception.

| Within | 5 s | 10 s | 15 s | 20 s | 30 s | 45 s | 60 s |
|---|---|---|---|---|---|---|---|
| Share of those shots | 4% | 20% | 40% | 54% | 74% | 88% | 94% |

## Data checks

| League | Matches | Events | Receptions in `v_actions` |
|---|---|---|---|
| Premier League 2015/16 | 380 | 1,313,773 | 282,371 |
| La Liga 2015/16 | 380 | 1,295,354 | 276,446 |

No duplicate event keys; 20 teams with 38 matches each in both leagues; no missing coordinates on successful receptions; every shot has xG and a shot type; possession team is never missing.

## Extra checks (Premier League only)

xG per player (correlation between halves 0.04 after 15 s, 0.18 after 30 s) and a player's change in direct metres between the two halves of a match (0.14) are not used to rank or judge players because they do not repeat. The findings page shows a player's xG but says not to use it to compare players.

## Limitations

- One old season in two leagues.
- Every pitch is scaled to 105 x 68 m because the source gives no real pitch sizes.
- No running, age or tracking data.
- Between two events the ball is assumed to move in a straight line.
- Where a failed pass ended is only a stand-in for its target: an intercepted pass was often meant to go further.
- Timestamps come from video tagging, so differences of 0.1 s are noise.
- The traits describe a style, not quality.
- Receptions in the final third are left out.
- Line-breaking passes and defensive work are not measured.
- The quality of the passing options is not visible in these data.
- The role given by the coach cannot be separated from the player's own habit.
- Indirect metres are shared, so they must not be added up across players.

Next step: the same questions on tracking data with running speed.

## How AI was used

An early version asked an AI model for hypotheses and a summary; no hypothesis was confirmed and the summary added nothing to the findings page, so both were removed.

**In writing the code.** Code, tests and documentation were written with AI help (Claude Code). They are checked by tests on made-up data and by row counts against the source.
