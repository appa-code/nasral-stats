"""Атаки гнусными костями по отправителю, цели, способу выбора и эффекту."""


def attacks(db):
    """Одно попадание или блок на экземпляр. У судьи source=0, выбор игрока неизвестен."""
    rows = db.execute("""
        WITH losses AS (
            SELECT case_id, player_id, sum(delta) AS minus
            FROM effect_crowns
            WHERE delta < 0 AND case_id IS NOT NULL
            GROUP BY case_id, player_id
        ), attempts AS (
            SELECT CASE WHEN c.origin_kind='judge' THEN 0 ELSE c.origin_player END AS source,
                   c.target_player AS target, e.display_name AS effect,
                   CASE WHEN c.origin_kind='player' THEN json_extract(a.payload,'$.actionData.delivery.pick')
                        WHEN json_extract(r.definition,'$.targetRules.type')='global' THEN 'global'
                        ELSE 'judge' END AS pick,
                   c.delivery<>'landed' AS blocked, coalesce(m.minus,0) AS minus
            FROM case_history c
            JOIN effects e ON e.name=c.effect_name
            JOIN effect_cases root ON root.id=c.root_id
            JOIN effects r ON r.name=root.effect_name
            LEFT JOIN effect_events l ON l.case_id=c.root_id AND l.role='accepted'
            LEFT JOIN events a ON a.id=l.event_id
            LEFT JOIN losses m ON m.case_id=c.id AND m.player_id=c.recipient
            WHERE c.origin_kind IN ('player','judge') AND c.impact='negative'
              AND c.delivery IN ('landed','protection-block','annihilation')
              AND EXISTS (SELECT 1 FROM json_each(e.definition,'$.pools') WHERE value='gnus')
        )
        SELECT source, target, pick, effect, count(*) AS count, sum(blocked) AS blocked, sum(minus) AS minus
        FROM attempts
        GROUP BY source, target, pick, effect
        ORDER BY source, target, pick, effect
    """)
    result = []
    for row in rows:
        source, target, pick, effect, count, blocked, minus = row
        allowed = ("judge", "global") if source == 0 else ("chosen", "random")
        if pick not in allowed or target is None or source == target:
            raise ValueError(f"Неизвестный способ атаки {source} → {target} ({pick})")
        result.append(dict(source=source, target=target, pick=pick, effect=effect,
                           count=count, blocked=blocked, minus=minus))
    return result
