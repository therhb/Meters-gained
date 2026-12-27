# AI summary

- Model: claude-sonnet-5-6
- Date: 2026-12-27
- Command: `python -m metres ai summary --save-example`

## Summary

Across 380 La Liga matches in 2015/16, 45 central midfielders were studied. How far they moved the ball towards goal by passing or carrying, and how quickly they released it, stayed consistent through the season. Ball losses were only loosely consistent. The ground teammates gained afterwards showed no real consistency.

Quick release (up to 1 second), compared with slow (over 2), went with less forward ground overall, although teammates added more afterwards. It also went with more ball losses. We cannot tell whether chances created differed. Forward passes or carries, especially over 20 metres, were followed by better scoring chances. These patterns describe style, not who is better, and do not show that one thing causes another.

## Hypotheses

| x | y | Predicted | Premier League 2015/16 (dev) | La Liga 2015/16 (holdout) |
|---|---|---|---|---|
| pressed_share | release_time | - | failed (rho -0.18, adjusted p 0.29) | not tested |
| receptions_per_match | lost | - | failed (rho 0.21, adjusted p 0.29) | not tested |
| mean_x | pressed_share | + | failed (rho 0.26, adjusted p 0.21) | not tested |
