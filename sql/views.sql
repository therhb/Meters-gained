-- one row per successful reception: what the player did next
create view v_actions as
with ball as (
  select * from events
  where type in ('Pass','Shot','Ball Receipt*','Ball Recovery','Interception',
                 'Clearance','Miscontrol','Dispossessed','Goal Keeper','Foul Won')
), nxt as (
  select b.*,
         lead(type)      over w as n_type,
         lead(player_id) over w as n_player,
         lead(ts)        over w - ts as dt,
         lead(outcome)   over w as n_outcome,
         lead(x)         over w as n_x,
         lead(end_x)     over w as n_end_x,
         lead(ts, 2)     over w as arrival_ts
  from ball b
  window w as (partition by match_id, period order by idx)
), own as (
  select *, coalesce(n_player = player_id, false) as same
  from nxt
  where type = 'Ball Receipt*' and outcome is null
), flagged as (
  select *,
         same and n_type = 'Pass' as attempted_pass,
         same and n_type = 'Pass' and n_outcome is null as completed_pass,
         coalesce(same and (n_type in ('Miscontrol','Dispossessed')
                  or (n_type = 'Pass' and n_outcome in ('Incomplete','Out','Pass Offside'))),
                  false) as lost
  from own
)
select match_id, idx, period, possession, possession_team_id, ts, player_id, team_id, position, x, y,
       under_pressure as pressed, attempted_pass, completed_pass, lost,
       case when attempted_pass then dt end as release_time,
       case when completed_pass then n_end_x - n_x else 0 end as pass_m,
       case when same then n_x - x else 0 end as carry_m,      -- kept even if he then loses the ball
       case when attempted_pass and lost then n_end_x - n_x else 0 end as failed_pass_m,
       case when completed_pass then arrival_ts
            when same then ts + dt else ts end as own_end_ts,  -- end of his own action
       case when period = 1 then least(floor(ts / 900), 2)
            when period = 2 then 3 + least(floor(ts / 900), 2) end as quarter
from flagged;

-- every touch with the team's next touch
create materialized view touches as
select match_id, period, team_id, idx, ts, x,
       lead(idx) over w as next_idx, lead(ts) over w as next_ts, lead(x) over w as next_x
from events
where x is not null
  and (type in ('Pass','Carry','Shot','Dispossessed','Miscontrol','Dribble','Foul Won')
       or (type = 'Ball Receipt*' and outcome is null))
window w as (partition by match_id, period, team_id order by ts, idx);
create index on touches (match_id, period, team_id, ts, idx);

-- where the ball is `secs` after `t0`, or where the team last had it before the opponent
-- took possession at event `loss`; between two touches it moves in a straight line
create function ball_x(m int, p int, team int, i int, loss int, t0 numeric, secs numeric)
returns real language sql stable as $$
  select case when next_idx < loss and next_ts > ts
              then x + (next_x - x) * ((least(t0 + secs, next_ts) - ts) / (next_ts - ts))::real
              else x end
  from touches
  where match_id = m and period = p and team_id = team
    and ts between t0 and t0 + secs and idx >= i and idx < loss
  order by ts desc, idx desc limit 1
$$;

-- The clock starts when the player RECEIVES the ball, for every action,
-- so opponents always get the same time to recover.
create view v_metres as
select a.*, a.pass_m + a.carry_m as direct_m,
       -- Q3 only: how far forward he sent the ball; a failed pass counts to where it ended
       a.pass_m + a.carry_m + a.failed_pass_m as sent_m,
       coalesce(b.x15 - a.x, 0) as total_15,
       case when a.own_end_ts <= a.ts + 15
            then coalesce(b.x15 - a.x, 0) - a.pass_m - a.carry_m else 0 end as indirect_15,
       -- xG of the team's shots before the opponent takes possession; penalties are left out
       q.xg_15, q.xg_30,
       coalesce(not (l.ts <= a.ts + 15 and q.shots_15 = 0), true) as kept_15,
       coalesce(not (l.ts <= a.ts + 30 and q.shots_30 = 0), true) as kept_30
from v_actions a
left join lateral (              -- first moment the opponent has the ball
  select e.idx, e.ts from events e
  where e.match_id = a.match_id and e.period = a.period
    and e.idx > a.idx and e.possession_team_id <> a.team_id
  order by e.idx limit 1
) l on true
cross join lateral (
  select ball_x(a.match_id, a.period, a.team_id, a.idx, coalesce(l.idx, 2147483647), a.ts, 15) as x15
) b
cross join lateral (
  select coalesce(sum(s.xg) filter (where s.ts <= a.ts + 15), 0) as xg_15,
         coalesce(sum(s.xg), 0) as xg_30,
         count(*) filter (where s.ts <= a.ts + 15) as shots_15, count(*) as shots_30
  from events s
  where s.match_id = a.match_id and s.period = a.period and s.team_id = a.team_id
    and s.type = 'Shot' and s.shot_type <> 'Penalty'
    and s.ts between a.ts and a.ts + 30 and s.idx > a.idx
    and s.idx < coalesce(l.idx, 2147483647)
) q;

-- first open-play shot after the reception, no time limit; a turnover or a stoppage
-- starts a new `possession`, so the same number means neither happened
create view v_time_to_shot as
select a.match_id, a.idx, a.player_id, a.team_id, a.position, a.x, a.y, a.pressed,
       s.ts - a.ts as shot_after, s.xg as shot_xg
from v_actions a
left join lateral (
  select e.ts, e.xg from events e
  where e.match_id = a.match_id and e.period = a.period and e.possession = a.possession
    and e.team_id = a.team_id and e.idx > a.idx
    and e.type = 'Shot' and e.shot_type = 'Open Play'
  order by e.idx limit 1
) s on true
where a.possession_team_id = a.team_id;
