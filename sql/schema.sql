create table matches (match_id int primary key, match_week int not null,
  league text not null);               -- key from leagues.toml
create table players (player_id int primary key, player_name text not null);
create table teams   (team_id int primary key, team_name text not null);
create table events (
  match_id int references matches, idx int, period int not null,
  ts numeric(8,3) not null,          -- seconds from the start of the period
  possession int not null, possession_team_id int not null, type text not null,
  player_id int, team_id int not null, position text,
  x real, y real, end_x real, end_y real,   -- metres, pitch 105 x 68; end_* for Pass, Carry, Shot
  under_pressure boolean not null default false,
  outcome text,                      -- Pass, Shot, Ball Receipt* only
  xg real, shot_type text,           -- Shot only
  primary key (match_id, idx)
);
create index on events (match_id, period, possession, team_id, ts);
create index on events (match_id, period, team_id, ts) where type = 'Shot';
