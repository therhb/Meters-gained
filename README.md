# Metres Gained

How many metres does a central midfielder gain for his team, in what way, and does it matter how fast he plays the ball?

**For scouting.** The project describes how a midfielder moves the ball forward and checks whether he repeats it. It helps to choose whom to watch on video. It does not say who is better.

**[Key findings: one page, no statistics needed](https://therhb.github.io/Meters-gained/)** (also as a [PDF](docs/key-findings.pdf))

## Questions and answers

| Question | Answer (La Liga 2015/16) |
|---|---|
| Does a midfielder repeat it through the season? | Yes for metres gained and release time (correlation 0.60 and 0.80 between the two halves of the season, 1 being a perfect match), only weakly for ball losses (0.38). |
| Does it matter how fast he plays the ball? | Yes: from similar places, passes within 1 s were followed by 53 fewer metres per 10 receptions after 15 s than passes after more than 2 s, which is not proof of cause. |
| Do the metres turn into chances (xG after 15 and 30 s, ball not lost)? | Yes: forward passes and carries, above all over 20 m, were followed by more xG after both times, with lost balls left out or counted as zero. |

*Direct metres:* gained by his own pass or carry. *Indirect metres:* added by teammates before the opponent takes the ball, up to 15 seconds after he received it. Only receptions in the first 70 m of the pitch count.

![Metres gained by release time](results/time_and_metres.png)

The method was built on the Premier League, frozen, and then tested once on La Liga with rules set in advance: 760 matches, 2.6 million events. Details, checks and limitations are in [METHOD.md](METHOD.md).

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

## Optional AI step

An AI model can write a short summary of the results, while the code does all calculations and checks every number in the text. The project works without it; see a real [example output](examples/ai_output.md).

## Data

StatsBomb Open Data.

<img src="results/statsbomb.svg" alt="StatsBomb" width="240">
