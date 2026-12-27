# Metres Gained

How many metres does a central midfielder gain for his team, in what way, and does it matter how fast he plays the ball?

**For scouting.** The project describes how a midfielder moves the ball forward and checks whether he repeats it. It helps to choose whom to watch on video. It does not say who is better.

**[Key findings: one page, no statistics needed](https://TODO-login.github.io/metres-gained/)**

## Questions and answers

| Question | Answer (La Liga 2015/16) |
|---|---|
| Does a midfielder repeat it through the season? | TODO: one sentence from the results |
| Does it matter how fast he plays the ball? | TODO: one sentence from the results |
| Do the metres turn into chances (xG after 15 and 30 s, ball not lost)? | TODO: one sentence from the results |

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

An AI model can suggest ideas to test and write a short summary, while the code does all calculations and checks every number in the text. The project works without it; see a real [example output](examples/ai_output.md).

## Data

StatsBomb Open Data.

![StatsBomb](results/statsbomb.png)
