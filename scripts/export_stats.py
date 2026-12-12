"""Экспорт агрегатов по игрокам без исходных журналов."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .attacks import attacks
    from .luck import luck
    from .effect_sources import effect_sources
else:
    from attacks import attacks
    from luck import luck
    from effect_sources import effect_sources

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "derived" / "effects.sqlite"
OUTPUT = ROOT / "public" / "stats.json"


def usage(db, players):
    for p in players.values():
        p["usage"] = {impact: [] for impact in ("positive", "negative", "neutral")}
    for row in db.execute("""
        SELECT player_id, impact, display_name AS name, outcome, reason,
               CASE WHEN outcome='burned' THEN cause END AS lost_to, count(*) AS n
        FROM effect_usage
        GROUP BY player_id,impact,effect_name,outcome,reason,lost_to
        ORDER BY n DESC,display_name
    """):
        entry = dict(row)
        pid, impact = entry.pop("player_id"), entry.pop("impact")
        if entry["lost_to"] is None:
            del entry["lost_to"]
        players[pid]["usage"][impact].append(entry)
    for p in players.values():
        for impact, entries in p["usage"].items():
            if sum(entry["n"] for entry in entries) != p[impact]:
                raise ValueError(f"Не сходятся исходы эффектов {impact} у {p['name']}")


def sections(db, players):
    usage(db, players)
    effect_sources(db, players)
    for p in players.values():
        p["sources"] = dict(regular=0, platinum=0, sent=0, incoming=0, judge=0)
        p["byImpact"] = {
            impact: dict(plus=0, minus=0, sources=p["sources"].copy(),
                         judge={s: dict(plus=0, minus=0) for s in ("personal", "global")})
            for impact in ("positive", "negative", "neutral")
        }
        p["duels"] = dict(records=0, defended=0, losses=0, protected=0, plus=0, minus=0)
        p["judge"] = {
            scope: dict(positive=0, negative=0, neutral=0, plus=0, minus=0)
            for scope in ("personal", "global")
        }
        p["manual"] = dict(count=0, linked=0, plus=0, minus=0, linkedNet=0)

    # A child of a global event belongs to that event even if it has a single recipient.
    global_roots = {row[0] for row in db.execute("""
        SELECT c.id FROM effect_cases c JOIN effects e ON e.name=c.effect_name
        WHERE c.parent_id IS NULL AND json_extract(e.definition,'$.targetRules.type')='global'
    """)}
    for row in db.execute("""
        SELECT recipient, root_id, impact FROM case_history
        WHERE origin_kind='judge' AND delivery='landed'
    """):
        scope = "global" if row["root_id"] in global_roots else "personal"
        players[row["recipient"]]["judge"][scope][row["impact"]] += 1

    for row in db.execute("""
        SELECT m.player_id, m.origin_kind, m.origin_roll_kind, m.delta, h.root_id, e.impact
        FROM effect_crowns m LEFT JOIN case_history h ON h.id=m.case_id
        JOIN effects e ON e.name=m.effect_name
    """):
        p = players[row["player_id"]]
        delta = row["delta"]
        bucket = p["byImpact"][row["impact"]]
        sign = "plus" if delta > 0 else "minus"
        bucket[sign] += delta
        if row["origin_kind"] == "judge":
            scope = "global" if row["root_id"] in global_roots else "personal"
            p["judge"][scope][sign] += delta
            bucket["judge"][scope][sign] += delta
            source = "judge"
        elif row["origin_kind"] == "player":
            source = "incoming"
        elif row["origin_kind"] == "self":
            source = "sent" if row["origin_roll_kind"] == "gnus" else row["origin_roll_kind"]
        else:
            raise ValueError(f"Неизвестный источник крон у {p['name']}")
        p["sources"][source] += delta
        bucket["sources"][source] += delta

    for row in db.execute("""
        SELECT player_id, delta, EXISTS (
            SELECT 1 FROM effect_adjustments a WHERE a.event_id=m.event_id AND a.line_no=m.line_no
        ) AS linked FROM crown_entries m WHERE cause='judge-manual'
    """):
        manual = players[row["player_id"]]["manual"]
        manual["count"] += 1
        manual["plus" if row["delta"] > 0 else "minus"] += row["delta"]
        if row["linked"]:
            manual["linked"] += 1
            manual["linkedNet"] += row["delta"]

    # A duel has one result per participant. The two logs may be fetched a few minutes apart.
    outcomes = {"speedrun-duel-won": "records", "speedrun-duel-defended": "defended",
                "speedrun-duel-lost": "losses"}
    operations = set()
    for row in db.execute("""
        SELECT player_id, operation_id, action_type, json_extract(payload,'$.actionData.crowns') AS status,
               coalesce(json_extract(payload,'$.ggp.total'), 0) AS delta
        FROM events WHERE action_type LIKE 'speedrun-duel-%'
    """):
        operations.add(row["operation_id"])
        duel = players[row["player_id"]]["duels"]
        duel[outcomes[row["action_type"]]] += 1
        duel["protected"] += row["status"] == "protected-by-place"
        duel["plus" if row["delta"] > 0 else "minus"] += row["delta"]

    rolls = luck(db)
    for pid, p in players.items():
        p["luck"] = rolls[pid]
        for sign in ("plus", "minus"):
            if sum(b[sign] for b in p["byImpact"].values()) != p[sign]:
                raise ValueError(f"Не сходятся кроны по типу эффекта у {p['name']}")
        if sum(p["sources"].values()) != p["plus"] + p["minus"]:
            raise ValueError(f"Не сходится разбивка крон у {p['name']}")
    return len(operations)


def summary(db):
    db.row_factory = sqlite3.Row
    players = []
    timestamps = []
    for row in db.execute("""
        SELECT player_id AS id, name, received AS total, positive, negative, neutral,
               crowns_plus AS plus, crowns_minus AS minus, fetched_at
        FROM player_summary
        LEFT JOIN snapshots ON path = 'raw/action-logs/player-' || player_id || '.json'
        ORDER BY player_id
    """):
        player = dict(row)
        stamp = player.pop("fetched_at")
        if not stamp:
            raise ValueError(f"Нет снимка журнала игрока {row['id']}")
        fetched = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if fetched.tzinfo is None:
            raise ValueError(f"Неизвестен часовой пояс снимка игрока {row['id']}")
        counts = row["positive"], row["negative"], row["neutral"]
        if min(counts) < 0 or sum(counts) != row["total"]:
            raise ValueError(f"Не сходится число эффектов игрока {row['id']}")
        if row["plus"] < 0 or row["minus"] > 0:
            raise ValueError(f"Неверный знак суммы крон игрока {row['id']}")
        timestamps.append(fetched)
        players.append(player)

    if not players:
        raise ValueError("В базе нет игроков")
    latest = max(timestamps).astimezone(timezone.utc)
    duel_count = sections(db, {p["id"]: p for p in players})
    return {"updatedAt": latest.isoformat(timespec="milliseconds"), "players": players,
            "duelCount": duel_count, "attacks": attacks(db)}


def main():
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as db:
        stats = summary(db)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT.parent) as tmp:
        staged = Path(tmp) / OUTPUT.name
        staged.write_text(json.dumps(stats, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        staged.replace(OUTPUT)
    print(f"Игроков {len(stats['players'])} · {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
