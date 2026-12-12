"""Статистика собственных бросков обычных костей без известных модификаторов."""


def _counts():
    return {"count": 0, "positive": 0, "negative": 0, "neutral": 0}


def _record(counts, impact):
    counts["count"] += 1
    counts[impact] += 1


def luck(db):
    """Count each regular roll once, with its own and nested effects' crown entries."""
    stats = {
        row["id"]: {
            "rolled": _counts(), "landed": _counts(), "applied": _counts(),
            "plus": 0, "minus": 0, "excluded": 0, "rerolls": 0,
            "byImpact": {k: dict(plus=0, minus=0, excluded=0, rerolls=0)
                         for k in ("negative", "positive", "neutral")},
        }
        for row in db.execute("SELECT id FROM players")
    }
    # The modifier ends in the acceptance operation. For a minigame this may
    # differ from the roll operation. Link via the case, never by timestamp.
    rows = db.execute("""
        WITH modified AS (
            SELECT DISTINCT link.case_id
            FROM effect_cases modifier
            JOIN events ended ON ended.id=modifier.end_event
            JOIN events accepted ON accepted.operation_id=ended.operation_id
                                AND accepted.player_id=ended.player_id
            JOIN effect_events link ON link.event_id=accepted.id AND link.role='accepted'
            WHERE modifier.end_reason='roll-pool-modifier'
        ), money AS (
            SELECT c.root_id, m.player_id,
                   sum(max(m.delta,0)) AS plus, sum(min(m.delta,0)) AS minus
            FROM effect_crowns m JOIN case_history c ON c.id=m.case_id
            WHERE c.origin_roll_kind='regular'
            GROUP BY c.root_id, m.player_id
        )
        SELECT r.source_player, r.impact, r.delivery, r.confirmed_applications,
               modified.case_id IS NOT NULL AS modified,
               coalesce(m.plus,0) AS plus, coalesce(m.minus,0) AS minus
        FROM case_history r
        LEFT JOIN modified ON modified.case_id=r.id
        LEFT JOIN money m ON m.root_id=r.id AND m.player_id=r.source_player
        WHERE r.source_kind='roll' AND r.roll_kind='regular'
    """)
    for row in rows:
        player = stats[row["source_player"]]
        bucket = player["byImpact"][row["impact"]]
        if row["modified"]:
            player["excluded"] += 1
            bucket["excluded"] += 1
            continue
        _record(player["rolled"], row["impact"])
        if row["delivery"] == "casino-reroll":
            player["rerolls"] += 1
            bucket["rerolls"] += 1
        if row["delivery"] == "landed":
            _record(player["landed"], row["impact"])
            if row["confirmed_applications"]:
                _record(player["applied"], row["impact"])
        for sign in ("plus", "minus"):
            player[sign] += row[sign]
            bucket[sign] += row[sign]
    return stats
