"""Rebuild the effects database offline from public JSON snapshots."""
import json
import os
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPTS = Path(__file__).resolve().parent


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def snapshot(db, data, name):
    path = data / "raw" / name
    value = json.loads(path.read_text())
    db.execute("INSERT INTO snapshots VALUES (?,?)", (str(path.relative_to(data)), value["fetchedAt"]))
    return value


def kind(event):
    return event["actionData"]["kind"] if event["actionType"] == "effect-notification" else event["actionType"]


def load_sources(db, data):
    effects = snapshot(db, data, "effects.json")["array"]
    for e in effects:
        db.execute("INSERT INTO effects VALUES (?,?,?,?,?)",
                   (e["name"], e["displayName"], e["impact"], e["behavior"], packed(e)))
    players = snapshot(db, data, "players.json")["array"]
    logs = []
    ledger = defaultdict(list)
    for item in players:
        p = item["player"]
        pid = p["id"]
        db.execute("INSERT INTO players VALUES (?,?)", (pid, p["name"]))
        for location in ("inventoryEffects", "activeEffects"):
            for e in item[location]:
                db.execute("INSERT INTO inventory VALUES (?,?,?,?)", (e["id"], pid, e["name"], location))
        batch = snapshot(db, data, f"action-logs/player-{pid}.json")
        if batch["playerId"] != pid or len(batch["logs"]) != batch["total"] or any(
                l["playerId"] != pid for l in batch["logs"]):
            raise ValueError(f"Inconsistent action log for {pid}")
        logs.extend(batch["logs"])
        for game in snapshot(db, data, f"auction-history/player-{pid}.json")["array"]:
            for r in game["ggpLedger"]:
                db.execute("INSERT INTO auction_ledger VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (r["id"], r["playerId"], game["id"], r["correlationId"], r["effectName"],
                            r["effectInstanceId"], r["delta"], r["cause"], r["isReversed"],
                            r["reversalOfId"], packed(r)))
                key = (r["correlationId"], r["playerId"], r["effectName"], r["delta"], r["cause"], r["label"])
                ledger[key].append(r)
    for l in logs:
        db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)",
                   (l["id"], l["playerId"], l["turn"], l["operationId"], l["createdAt"],
                    l["actionType"], kind(l), packed(l)))
    return sorted(logs, key=lambda l: l["id"]), ledger


class History:
    def __init__(self, db):
        self.db = db
        self.pending = {}
        self.instances = {}
        self.by_operation = defaultdict(set)
        self.windows = defaultdict(list)
        self.obligations = {row[0] for row in db.execute("SELECT name FROM effects WHERE behavior='obligation'")}
        self.immediate_scores = {row[0] for row in db.execute(
            """SELECT name FROM effects WHERE behavior='immediate'
               AND json_extract(definition,'$.capabilityKind') IN ('score','score-selected-players')""")}

    def link(self, event, case, role, basis):
        self.db.execute("INSERT OR IGNORE INTO effect_events VALUES (?,?,?,?)",
                        (event["id"], case, role, basis))

    def case(self, l, name, source, sender=None, parent=None, roll=None):
        return self.db.execute(
            """INSERT INTO effect_cases(effect_name,origin_event,source_kind,source_player,parent_id,
                                        roll_kind,delivery) VALUES (?,?,?,?,?,?,'pending')""",
            (name, l["id"], source, sender, parent, roll)).lastrowid

    def deliver(self, l, case, name, player, result, instance=None, target=None):
        self.db.execute("""UPDATE effect_cases SET recipient=?,target_player=?,delivery=?,instance_id=?
                           WHERE id=?""", (player if result == "landed" else None,
                                            target if target is not None else player, result, instance, case))
        self.by_operation[l["operationId"], player, name].add(case)
        if instance is not None:
            self.instances[instance] = case
            self.windows[player, name].append((case, l["id"]))
        self.link(l, case, result, "delivery")

    def index(self, l):
        d, k, p = l["actionData"], kind(l), l["playerId"]
        n = (d.get("effect") or {}).get("effectName")
        if k == "rolled":
            c = self.case(l, n, "roll", p, roll=d["rollKind"])
            if p in self.pending:
                raise ValueError(f"Overlapping pending rolls at {l['id']}")
            self.pending[p] = (n, c)
            self.link(l, c, k, "roll")
        elif k in ("casino-reroll", "casino-roll-voided"):
            old = d.get("previousEffectName") or d["effectName"]
            c = self.take_roll(p, old, l)
            self.db.execute("UPDATE effect_cases SET delivery=? WHERE id=?", (k, c))
            self.link(l, c, k, "pending_roll")
        elif k == "accepted":
            c = self.take_roll(p, n, l)
            self.link(l, c, k, "pending_roll")
            dl = d["delivery"]
            to, result = dl["to"], dl["result"]
            owner = dl.get("playerId", p)
            if to in ("copy", "sub-effect"):
                self.deliver(l, c, n, p, "landed")
                self.link(l, c, "applied", "generated_delivery")
                child = (dl.get("subEffect") or dl["effect"])["effectName"]
                c = self.case(l, child, to, p, parent=c)
                if to == "copy":
                    self.db.execute("UPDATE effect_cases SET copied_from=? WHERE id=?", (dl["fromPlayerId"], c))
                n = child
            # The selected rival supplies the count; the roller receives Vampirism.
            recipient = p if n == "ggp_by_rival_positives" else owner
            status = result.get("mode") if result["kind"] == "stopped" else result["kind"]
            self.deliver(l, c, n, recipient, status, result.get("effectInstanceId"), owner)
            if status == "landed":
                self.detail_evidence(l, c)
        elif k in ("received", "reflected", "sub-effect-delivered"):
            if k == "reflected":
                n = d["incomingEffect"]["effectName"]
            if k == "sub-effect-delivered":
                n = d["subEffect"]["effectName"]
            iid = d.get("effectInstanceId")
            matches = self.by_operation[l["operationId"], p, n]
            c = self.instances.get(iid)
            if c is None and len(matches) == 1:
                c = next(iter(matches))
            if c is None:
                outer_name = (d.get("outerEffect") or {}).get("effectName")
                if k == "reflected" and d.get("sourceKind") == "judge":
                    outer_name = "global_gnus_for_all"
                parents = self.by_operation[l["operationId"], p, outer_name]
                parent = next(iter(parents)) if len(parents) == 1 else None
                if k == "sub-effect-delivered" and parent is None:
                    raise ValueError(f"Missing parent for {l['id']}")
                c = self.case(l, n, "sub-effect" if parent else d["sourceKind"],
                              d.get("fromPlayerId"), parent)
                self.deliver(l, c, n, p, d["mode"] if k == "reflected" else "landed", iid)
                if parent:
                    self.link(l, parent, "applied", "generated_delivery")
            self.link(l, c, k, "instance" if iid else "operation")
            if k == "received":
                self.detail_evidence(l, c)
        elif k == "ended":
            c = self.instances[d["effectInstanceId"]]
            changed = self.db.execute("""UPDATE effect_cases SET end_event=?,end_reason=?
                                         WHERE id=? AND recipient=? AND effect_name=? AND end_event IS NULL""",
                                      (l["id"], d["reason"], c, p, n)).rowcount
            if changed != 1:
                raise ValueError(f"Inconsistent end for instance {d['effectInstanceId']}")
            self.link(l, c, "ended", "instance")
            if d["reason"] in ("protection", "trigger", "roll-pool-modifier", "regular-roll-owed"):
                self.link(l, c, "applied", "end_reason")

    def take_roll(self, p, name, l):
        actual, case = self.pending.pop(p)
        if actual != name:
            raise ValueError(f"Unexpected roll at {l['id']}: {actual}, {name}")
        return case

    def detail_evidence(self, l, c):
        d = l["actionData"]
        if d["effect"]["effectName"] in self.immediate_scores and l.get("ggp") is not None:
            self.link(l, c, "applied", "score_evaluated")
        for detail in d.get("details", []):
            if (detail["kind"] == "removed-effects" and detail.get("effects")) or detail["kind"] == "enhanced-effect":
                self.link(l, c, "applied", "effect_details")
        if d.get("gnusCleared"):
            self.link(l, c, "applied", "gnus_cleared")

    def observe(self, l, owner, name, role, instance=None, pending=None):
        direct = self.instances.get(instance)
        key = (l["operationId"], owner, name)
        matched = self.by_operation.get(key, set())
        if direct:
            cases, basis = {direct}, "instance"
        elif matched:
            cases, basis = matched, "operation"
        elif pending:
            cases, basis = pending, "pending_obligation"
        else:
            cases = {c for c, start in self.windows[owner, name] if start <= l["id"]
                     and (c not in self.end_at or self.end_at[c] >= l["id"]
                          or self.end_op[c] == l["operationId"])}
            basis = "unique_open_instance"
        case = next(iter(cases)) if len(cases) == 1 else None
        if not case:
            basis = "ambiguous" if cases else "unresolved"
        obs = self.db.execute("INSERT INTO observations(event_id,player_id,effect_name,role,basis,case_id) "
                              "VALUES (?,?,?,?,?,?)", (l["id"], owner, name, role, basis, case)).lastrowid
        if case:
            self.link(l, case, role, basis)
        elif cases:
            self.db.executemany("INSERT INTO observation_candidates VALUES (?,?)", [(obs,c) for c in cases])
        return obs, case, basis

    def outcomes(self, logs, ledger):
        ends = list(self.db.execute("SELECT c.id,e.id,e.operation_id FROM effect_cases c "
                                    "JOIN events e ON e.id=c.end_event"))
        self.end_at = {c: event for c,event,op in ends}
        self.end_op = {c: op for c,event,op in ends}
        pending = defaultdict(set)
        line_counts = Counter((l["operationId"], l["playerId"], r["effectName"], r["delta"], r["cause"], r["label"])
                              for l in logs for r in (l.get("ggp") or {}).get("lines", []))
        for l in logs:
            d, k, p = l["actionData"], kind(l), l["playerId"]
            name = (d.get("effect") or {}).get("effectName")
            waiting = pending[p, name]
            if k == "received" and name in self.obligations and d.get("effectInstanceId") is None:
                waiting.update(self.by_operation[l["operationId"], p, name])
            if k in ("activated", "resolution-resolved"):
                _, case, basis = self.observe(l, p, name, k, pending=waiting if k == "resolution-resolved" else None)
                if k == "resolution-resolved" and case in waiting:
                    waiting.remove(case)
                    self.by_operation[l["operationId"], p, name].add(case)
                    self.link(l, case, "applied", basis)
            if k == "ended" and d.get("byEffect") and d["reason"] in ("effect-removed","activation-failed"):
                self.observe(l, p, d["byEffect"]["effectName"], "applied")
            if k == "reflected":
                self.observe(l, p, d["byEffect"]["effectName"], "applied")
            if k == "accepted":
                delivery = d["delivery"]
                result = delivery["result"]
                if result.get("byEffect"):
                    role = "applied" if result.get("mode") == "protection-block" else "countered"
                    self.observe(l, delivery.get("playerId", p), result["byEffect"]["effectName"], role)
            if k == "score-changed":
                for step in d["breakdown"]["steps"]:
                    if step.get("effectName") and step["valueAfter"] != step["valueBefore"]:
                        self.observe(l, p, step["effectName"], "applied")
                # The cancelling effect worked even though the bonus did not appear in the ledger.
                for disabled in d["breakdown"].get("switchedOff", []):
                    if disabled.get("byEffectName"):
                        self.observe(l, p, disabled["byEffectName"], "applied")
            g = l.get("ggp")
            if not g:
                continue
            if sum(r["delta"] for r in g["lines"]) != g["total"]:
                raise ValueError(f"Inconsistent money lines at {l['id']}")
            for idx, r in enumerate(g["lines"]):
                n, delta = r["effectName"], r["delta"]
                key = (l["operationId"], p, n, delta, r["cause"], r["label"])
                rows = ledger.get(key, [])
                entry = rows[0] if len(rows) == line_counts[key] == 1 else {}
                obs = None
                if n:
                    owner = d["fromPlayerId"] if k == "effect-payout" else p
                    obs, c, basis = self.observe(l, owner, n, "money", entry.get("effectInstanceId"))
                    if c and delta:
                        self.link(l, c, "applied", basis)
                self.db.execute("INSERT INTO crown_entries VALUES (?,?,?,?,?,?,?,?,?)",
                                (l["id"], idx, p, n, delta, r["cause"], r["label"], obs, entry.get("id")))


# API event ID -> (player, evidence, [(effect, related event, signed adjustment)]).
# Only reviewed lines belong here. The API does not link judge-manual entries to effects.
MANUAL_ADJUSTMENTS = {
    274: (9, "inferred", [("riddles_minigame", 264, 2)]),
    2391: (8, "judge_comment", [("straw_draw_minigame", 2370, -6)]),
    3086: (10, "inferred", [("wordle_minigame", 3079, -3)]),  # Hint penalty, likely Wordle.
    4580: (15, "inferred_refund", [("judge_streamer_duel", 4579, 2)]),
    6899: (1, "reviewed_refund", [
        ("judge_standup_laugh_penalty", 6889, 1000),
        ("judge_song_challenge", 6890, 5),
    ]),
    6905: (1, "inferred", [("judge_song_challenge", 6890, 5)]),
    7741: (2, "inferred", [("geoguessr_minigame", 7362, -8)]),
    8061: (4, "judge_comment", [("judge_gamedle_challenge", 8015, -6)]),
}

# Judge Dance pays participants without a corresponding effect delivery in their logs.
for event_id, player_id in [(5864, 9), (5866, 8), (5867, 15), (5868, 11),
                            (5869, 16), (5870, 6), (5876, 4)]:
    MANUAL_ADJUSTMENTS[event_id] = (player_id, "inferred_judge_bonus", [("judge_dance_praise", None, 2)])


def link_adjustments(db):
    for event, (player, basis, parts) in MANUAL_ADJUSTMENTS.items():
        if not db.execute("SELECT 1 FROM events WHERE id=?", (event,)).fetchone():
            continue  # Snapshot predates the adjustment.
        rows = db.execute("SELECT player_id, cause, effect_name, delta FROM crown_entries WHERE event_id=?",
                          (event,)).fetchall()
        if rows != [(player, "judge-manual", None, sum(delta for _, _, delta in parts))]:
            raise ValueError(f"Unexpected manual adjustment at event {event}")
        for effect, related, delta in parts:
            case_id = None
            if related is not None:
                matches = db.execute("""
                    SELECT c.id FROM effect_events l JOIN effect_cases c ON c.id=l.case_id
                    WHERE l.event_id=? AND l.role='applied' AND c.recipient=? AND c.effect_name=?
                """, (related, player, effect)).fetchall()
                if len(matches) != 1:
                    raise ValueError(f"Cannot match adjustment {event} to effect at {related}")
                case_id = matches[0][0]
            if basis.endswith("_refund"):
                charges = db.execute("""
                    SELECT delta FROM crown_entries
                    WHERE event_id=? AND player_id=? AND effect_name=? AND cause='effect-auto'
                """, (related, player, effect)).fetchall()
                if charges != [(-delta,)]:
                    raise ValueError(f"Refund {event} does not match charge {related}")
            db.execute("INSERT INTO effect_adjustments VALUES (?, 0, ?, ?, ?, ?, ?)",
                       (event, effect, related, case_id, delta, basis))


def build(data=SCRIPTS.parent / "data"):
    output = data / "derived" / "effects.sqlite"
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp) / output.name
        db = sqlite3.connect(path)
        try:
            db.executescript((SCRIPTS / "effects_schema.sql").read_text())
            logs, ledger = load_sources(db, data)
            history = History(db)
            for l in logs:
                history.index(l)
            history.outcomes(logs, ledger)
            link_adjustments(db)
            if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Database integrity check failed")
            db.commit()
        finally:
            db.close()
        os.replace(path, output)
    return output


if __name__ == "__main__":
    print(build())
