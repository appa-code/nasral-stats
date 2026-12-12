PRAGMA foreign_keys=ON;
CREATE TABLE snapshots(path TEXT PRIMARY KEY, fetched_at TEXT NOT NULL);
CREATE TABLE players(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE effects(name TEXT PRIMARY KEY, display_name TEXT NOT NULL, impact TEXT NOT NULL,
                     behavior TEXT, definition TEXT NOT NULL);
CREATE TABLE inventory(instance_id INTEGER PRIMARY KEY, player_id INTEGER REFERENCES players,
                       effect_name TEXT REFERENCES effects, location TEXT NOT NULL);
CREATE TABLE events(id INTEGER PRIMARY KEY, player_id INTEGER NOT NULL REFERENCES players, turn INTEGER,
                    operation_id TEXT, created_at TEXT NOT NULL, action_type TEXT NOT NULL,
                    kind TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX events_operation ON events(operation_id);
CREATE TABLE effect_cases(
    id INTEGER PRIMARY KEY, effect_name TEXT NOT NULL REFERENCES effects,
    origin_event INTEGER NOT NULL REFERENCES events, parent_id INTEGER REFERENCES effect_cases,
    source_kind TEXT NOT NULL, source_player INTEGER REFERENCES players, roll_kind TEXT,
    copied_from INTEGER REFERENCES players, target_player INTEGER REFERENCES players,
    recipient INTEGER REFERENCES players, delivery TEXT NOT NULL, instance_id INTEGER UNIQUE,
    end_event INTEGER REFERENCES events, end_reason TEXT
);
CREATE INDEX cases_owner ON effect_cases(recipient, effect_name);
CREATE TABLE effect_events(
    event_id INTEGER NOT NULL REFERENCES events, case_id INTEGER NOT NULL REFERENCES effect_cases,
    role TEXT NOT NULL, basis TEXT NOT NULL, PRIMARY KEY(event_id,case_id,role)
);
CREATE INDEX links_case ON effect_events(case_id);
CREATE TABLE observations(
    id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events, player_id INTEGER REFERENCES players,
    effect_name TEXT NOT NULL REFERENCES effects, role TEXT NOT NULL, basis TEXT NOT NULL,
    case_id INTEGER REFERENCES effect_cases
);
CREATE TABLE observation_candidates(observation_id INTEGER REFERENCES observations,
                                   case_id INTEGER REFERENCES effect_cases, PRIMARY KEY(observation_id,case_id));
CREATE TABLE auction_ledger(id INTEGER PRIMARY KEY, player_id INTEGER REFERENCES players,
    auction_id INTEGER, operation_id TEXT, effect_name TEXT, instance_id INTEGER, delta INTEGER,
    cause TEXT, is_reversed INTEGER, reversal_of INTEGER, payload TEXT NOT NULL);
CREATE TABLE crown_entries(
    event_id INTEGER NOT NULL REFERENCES events, line_no INTEGER NOT NULL, player_id INTEGER NOT NULL REFERENCES players,
    effect_name TEXT REFERENCES effects, delta INTEGER NOT NULL, cause TEXT NOT NULL, label TEXT,
    observation_id INTEGER REFERENCES observations, ledger_id INTEGER UNIQUE REFERENCES auction_ledger,
    PRIMARY KEY(event_id,line_no)
);
CREATE TABLE effect_adjustments(
    event_id INTEGER NOT NULL, line_no INTEGER NOT NULL, effect_name TEXT NOT NULL REFERENCES effects,
    related_event INTEGER REFERENCES events, case_id INTEGER REFERENCES effect_cases,
    delta INTEGER NOT NULL, basis TEXT NOT NULL,
    PRIMARY KEY(event_id,line_no,effect_name),
    FOREIGN KEY(event_id,line_no) REFERENCES crown_entries(event_id,line_no),
    CHECK ((case_id IS NULL) = (related_event IS NULL))
);
CREATE VIEW case_history AS
WITH RECURSIVE origins(id,root_id) AS (
    SELECT id,id FROM effect_cases WHERE parent_id IS NULL UNION ALL
    SELECT c.id,o.root_id FROM effect_cases c JOIN origins o ON o.id=c.parent_id
)
SELECT c.*, o.root_id, root.source_player AS origin_player, root.roll_kind AS origin_roll_kind,
       CASE WHEN root.source_kind='judge' THEN 'judge'
            WHEN root.source_player=coalesce(c.recipient,c.target_player) THEN 'self'
            WHEN root.source_player IS NOT NULL THEN 'player' ELSE 'unknown' END AS origin_kind,
       e.display_name, e.impact, e.behavior, i.location AS snapshot_location,
       CASE WHEN c.delivery<>'landed' THEN c.delivery WHEN c.end_event IS NOT NULL THEN 'ended'
            WHEN i.location='activeEffects' THEN 'active_at_snapshot'
            WHEN i.location='inventoryEffects' THEN 'in_inventory_at_snapshot'
            WHEN c.instance_id IS NOT NULL THEN 'end_unobserved'
            WHEN e.behavior='immediate' THEN 'immediate'
            WHEN EXISTS (SELECT 1 FROM effect_events l WHERE l.case_id=c.id AND l.role='resolution-resolved')
                THEN 'resolved' ELSE 'end_unobserved' END AS lifecycle,
       (SELECT count(*) FROM effect_events l WHERE l.case_id=c.id AND l.role='activated') AS activations,
       (SELECT count(*) FROM effect_events l WHERE l.case_id=c.id AND l.role='resolution-resolved') AS resolutions,
       json_extract(f.payload,'$.actionData.byEffect.effectName') AS ended_by,
       (SELECT count(DISTINCT coalesce(v.operation_id,cast(v.id AS TEXT)))
        FROM effect_events l JOIN events v ON v.id=l.event_id
        WHERE l.case_id=c.id AND l.role='applied') AS confirmed_applications
FROM effect_cases c JOIN effects e ON e.name=c.effect_name
JOIN origins o ON o.id=c.id JOIN effect_cases root ON root.id=o.root_id
LEFT JOIN events f ON f.id=c.end_event
LEFT JOIN inventory i ON i.instance_id=c.instance_id AND i.player_id=c.recipient;
-- One mutually exclusive outcome per received instance. A later loss never
-- erases a confirmed use. Only match a disabled bonus in its final operation:
-- a global bonus disabled for one game may still apply to another.
CREATE VIEW effect_usage AS
WITH disabled AS (
    SELECT s.player_id, s.operation_id, json_extract(item.value,'$.effectName') AS effect_name,
           max(json_extract(item.value,'$.byEffectName')) AS cause
    FROM events s, json_each(s.payload,'$.actionData.breakdown.switchedOff') item
    WHERE s.kind='score-changed'
    GROUP BY s.player_id,s.operation_id,json_extract(item.value,'$.effectName')
), outcomes AS (
    SELECT h.id, h.recipient AS player_id, h.effect_name, h.display_name, h.impact,
           CASE
             WHEN h.confirmed_applications>0 THEN 'applied'
             WHEN h.end_reason='activation-failed' THEN 'failed'
             WHEN d.effect_name IS NOT NULL THEN 'disabled'
             WHEN h.activations>0 THEN 'activated'
             WHEN h.lifecycle='immediate' THEN 'immediate'
             WHEN h.end_reason='effect-removed' THEN 'removed'
             WHEN h.end_reason='annihilated' THEN 'cancelled'
             WHEN h.end_reason='expired' AND h.effect_name='minigame_ggp_plus_1' THEN 'expired'
             WHEN h.lifecycle='in_inventory_at_snapshot' THEN 'inventory'
             WHEN h.lifecycle='active_at_snapshot' THEN 'active'
             WHEN h.end_reason='content-cleanup' THEN 'cleanup'
             WHEN h.end_reason='expired' THEN 'timeout'
             ELSE 'unobserved'
           END AS reason,
           source.display_name AS cause
    FROM case_history h
    LEFT JOIN events e ON e.id=h.end_event
    LEFT JOIN disabled d ON d.operation_id=e.operation_id AND d.player_id=h.recipient AND d.effect_name=h.effect_name
    LEFT JOIN effects source ON source.name=coalesce(d.cause,h.ended_by)
    WHERE h.delivery='landed'
)
SELECT *, CASE
    WHEN reason IN ('applied','activated','immediate') THEN 'played'
    WHEN reason IN ('removed','cancelled','failed','disabled','expired') THEN 'burned'
    WHEN reason IN ('inventory','active') THEN 'pending'
    ELSE 'unknown' END AS outcome
FROM outcomes;
CREATE VIEW player_effect_sources AS
SELECT recipient AS player_id, effect_name, display_name, impact, source_kind, origin_kind, origin_player, origin_roll_kind,
       count(*) AS received, sum(confirmed_applications>0) AS confirmed_used,
       sum(confirmed_applications) AS confirmed_applications, count(end_event) AS ended
FROM case_history WHERE delivery='landed'
GROUP BY recipient,effect_name,source_kind,origin_kind,origin_player,origin_roll_kind;
CREATE VIEW effect_crowns AS
WITH attributed AS (
    SELECT m.*, o.case_id, o.basis, NULL AS refund_of_event
    FROM crown_entries m LEFT JOIN observations o ON o.id=m.observation_id
    WHERE m.effect_name IS NOT NULL
    UNION ALL
    -- One judge payment can cover multiple effects. Keep the original API line intact.
    SELECT r.event_id, r.line_no, r.player_id, a.effect_name, a.delta, r.cause, r.label,
           r.observation_id, r.ledger_id, a.case_id, a.basis,
           CASE WHEN a.basis LIKE '%_refund' THEN a.related_event END
    FROM effect_adjustments a
    JOIN crown_entries r ON (r.event_id,r.line_no)=(a.event_id,a.line_no)
)
SELECT m.*, CASE WHEN m.basis='inferred_judge_bonus' THEN 'judge' ELSE c.source_kind END AS source_kind, c.source_player, c.roll_kind,
       c.recipient AS effect_recipient, c.origin_player, c.origin_roll_kind,
       CASE WHEN c.origin_kind='judge' OR m.basis='inferred_judge_bonus' THEN 'judge'
            WHEN c.origin_player=m.player_id THEN 'self'
            WHEN c.origin_player IS NOT NULL THEN 'player' ELSE 'unknown' END AS origin_kind
FROM attributed m LEFT JOIN case_history c ON c.id=m.case_id;
CREATE VIEW player_effect_breakdown AS
WITH facts AS (
    SELECT player_id,effect_name,origin_kind,origin_player,origin_roll_kind,
           received,confirmed_used,confirmed_applications,0 AS crowns_plus,0 AS crowns_minus
    FROM player_effect_sources
    UNION ALL
    SELECT player_id,effect_name,origin_kind,origin_player,origin_roll_kind,
           0,0,0,max(delta,0),min(delta,0)
    FROM effect_crowns
)
SELECT f.player_id,p.name AS player,e.display_name,e.impact,f.effect_name,f.origin_kind,
       f.origin_player,s.name AS source_player_name,f.origin_roll_kind,
       sum(received) AS received,sum(confirmed_used) AS confirmed_used,
       sum(confirmed_applications) AS confirmed_applications,
       sum(crowns_plus) AS crowns_plus,sum(crowns_minus) AS crowns_minus
FROM facts f JOIN players p ON p.id=f.player_id JOIN effects e ON e.name=f.effect_name
LEFT JOIN players s ON s.id=f.origin_player
GROUP BY f.player_id,f.effect_name,f.origin_kind,f.origin_player,f.origin_roll_kind;
CREATE VIEW player_summary AS
SELECT p.id AS player_id, p.name,
       (SELECT count(*) FROM effect_events l JOIN events v ON v.id=l.event_id
        WHERE l.role='rolled' AND v.player_id=p.id) AS rolled,
       (SELECT count(*) FROM effect_cases c WHERE c.source_player=p.id AND c.recipient<>p.id
          AND c.delivery='landed' AND c.parent_id IS NULL) AS sent,
       coalesce(s.received,0) AS received, coalesce(s.positive,0) AS positive,
       coalesce(s.negative,0) AS negative, coalesce(s.neutral,0) AS neutral,
       coalesce(s.confirmed_used,0) AS confirmed_used,
       coalesce(m.plus,0) AS crowns_plus, coalesce(m.minus,0) AS crowns_minus
FROM players p LEFT JOIN (
    SELECT player_id,sum(received) AS received,sum(confirmed_used) AS confirmed_used,
           sum(CASE WHEN impact='positive' THEN received ELSE 0 END) AS positive,
           sum(CASE WHEN impact='negative' THEN received ELSE 0 END) AS negative,
           sum(CASE WHEN impact='neutral' THEN received ELSE 0 END) AS neutral
    FROM player_effect_sources GROUP BY player_id
) s ON s.player_id=p.id LEFT JOIN (
    SELECT player_id,sum(max(delta,0)) AS plus,sum(min(delta,0)) AS minus
    FROM effect_crowns GROUP BY player_id
) m ON m.player_id=p.id;
