# Metres Gained

How many metres does a central midfielder gain for his team, in what way, and does it matter how fast he plays the ball?

**For scouting.** The project describes how a midfielder moves the ball forward and checks whether he repeats it. It helps to choose whom to watch on video. It does not say who is better.

**[Key findings: one page, no statistics needed](https://therhb.github.io/Meters-gained/)** (also as a [PDF](docs/key-findings.pdf))

In La Liga 2015/16 a midfielder gained 4.0 m per reception himself, and the team added 10.5 m within 15 seconds.

## Questions and answers

| Question | Answer (La Liga 2015/16) |
|---|---|
| Does a midfielder repeat it through the season? | Yes for own metres and release time (correlation 0.60 and 0.80 between the two halves of the season, 1 being a perfect match), only weakly for ball losses (0.38). |
| Does it matter how fast he plays the ball? | Yes: from similar places, passes within 1 s were followed by 5.3 fewer metres per reception after 15 s than passes after more than 2 s, which is not proof of cause. No difference in chances (xG) was detected. |
| Do the metres turn into chances? | Yes: balls sent over 20 m forward were followed by about twice the xG of balls not sent forward (2.8 against 1.3 per 100 attacks without a loss, within 30 s). They were also lost slightly more often (45 against 42 in 100). |

*Own metres:* gained by his own pass or carry. *Teammates' metres:* what the team adds next, before the opponent takes the ball, up to 15 seconds after he received it. Only receptions in the first 70 m of the pitch count.

<img src="results/time_and_metres.png" alt="Own metres and teammates' metres per reception by release time" width="600">

The method was built on the Premier League, frozen, and then tested on La Liga: 760 matches, 2.6 million events. The grouping used for chances was refined afterwards (method-v2). Details, checks and limitations are in [METHOD.md](METHOD.md).

## Run it

The results are already in [`results/`](results/). To rebuild them you need Docker and Python 3.12. `load` downloads about 2.2 GB.

```
docker compose up -d
pip install -e .
python -m metres load
python -m metres run --league la-liga
python -m metres findings
```

To run the same analysis on another league, add it to [`leagues.toml`](leagues.toml).

## Data

StatsBomb Open Data.

<img src="results/statsbomb.svg" alt="StatsBomb" width="240">
