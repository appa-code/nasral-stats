"""Effect instances for the overview. Source, impact and proof are independent."""
from collections import Counter


# A roll that only generates another negative effect is not itself a consequence.
GENERATORS = {"random_gnus_on_self", "judge_random_gnus"}
GROUPS = {
    "money": {
        "fast_finish_reward_cut", "full_drop_penalty", "game_reward_hltb_penalty",
        "ggp_loss_per_three_regular_rolls", "ggp_minus_3", "random_parameter_zeroed",
        "target_game_half_parameters", "thrower_taxes_target_game", "target_next_minigame_no_gain",
        "game_reward_percent_bonus", "ggp_by_rival_positives", "ggp_by_standing",
        "ggp_plus_2", "ggp_plus_4", "minigame_ggp_plus_1", "personal_global_event_bonus",
        "random_parameter_doubled", "softer_drop_penalty", "ggp_by_effect_balance", "watch_highlights_bonus",
    },
    "difficulty": {"hardest_difficulty", "easiest_difficulty"},
    "dice": {
        "gnus_daily_count_reset", "gnus_daily_limit_plus_1", "lose_next_charged_roll",
        "target_loses_next_charged_roll", "target_next_roll_no_positives",
        "target_next_roll_positives_to_ggp_loss", "target_next_roll_negatives_to_ggp",
        "grant_gnus_roll", "gnus_daily_count_plus_2", "bonus_charged_roll_next_turn",
        "swap_charged_roll_for_three_regular", "global_double_charged_rolls",
    },
    "removal": {"lose_all_positives", "lose_random_positive", "target_loses_random_positive", "reset_random_effect"},
    "auction": {
        "junk_chest_gnus_lot", "auction_wheel_reroll", "movie_auction_ticket",
        "genre_category_auction", "junk_chest_lot", "lotto_lot_auction", "luck_multiplier_auction",
        "minus_donations_auction", "post_2011_games_auction", "pre_2012_games_auction",
    },
    "help": {"coop_friend_helper", "guides_allowed", "voice_ai_helper"},
    "protection": {"negative_cleanse_or_shield", "positive_reset_guard"},
    "upgrade": {"enhance_random_potion", "copy_competitor_positive"},
    "challenge": {
        "geoguessr_minigame", "gwent_match_minigame", "rhythm_dance_minigame", "riddles_minigame",
        "rule34dle_minigame", "straw_draw_minigame", "trivia_minigame", "wordle_minigame",
        "judge_gamedle_challenge", "judge_song_challenge", "judge_standup_laugh_penalty", "judge_streamer_duel",
    },
    "bonus": {"invert_global_bonuses_next_turn", "next_turn_positive_activation_may_fail",
              "target_game_loses_random_bonus"},
}
CATEGORY = {effect: group for group, effects in GROUPS.items() for effect in effects}


def effect_sources(db, players):
    for p in players.values():
        p["effects"] = []
        p["removals"] = []
        p["protected"] = 0
    # One row per landed instance, even for multiple payouts or applications.
    rows = db.execute("""
        WITH costs AS (
            SELECT case_id, player_id, sum(min(delta,0)) AS loss, sum(max(delta,0)) AS gain
            FROM effect_crowns GROUP BY case_id, player_id
        )
        SELECT u.player_id, u.effect_name, u.display_name, u.impact,
               CASE
                 WHEN h.origin_kind='self' THEN 'self'
                 WHEN h.origin_kind='player' THEN json_extract(a.payload,'$.actionData.delivery.pick')
                 WHEN h.origin_kind='judge' THEN
                   CASE
                     WHEN json_extract(root.definition,'$.targetRules.type')='global' THEN 'judgeGlobal'
                     WHEN root.name='judge_random_gnus' THEN 'judgeRandom'
                     WHEN json_extract(root.definition,'$.ownerRole')='judge'
                      AND json_extract(root.definition,'$.targetRules.selectionMode')='random'
                     THEN 'judgeRandom'
                     -- A normal gnus can also be assigned randomly by the judge.
                     -- Its default selection mode alone is insufficient evidence.
                     WHEN json_extract(root.definition,'$.ownerRole')='judge'
                      AND json_extract(root.definition,'$.targetRules.type') IN ('targeted','targeted-multi')
                      AND json_extract(root.definition,'$.targetRules.selectionMode')='manual'
                     THEN 'judgeTargeted'
                     ELSE 'judgeUnknown'
                   END
               END AS source,
               CASE WHEN u.reason='applied' THEN 'applied'
                    WHEN u.reason IN ('activated','immediate') THEN u.reason ELSE u.outcome END AS status,
               count(*) AS n, sum(coalesce(m.loss,0)) AS loss, sum(coalesce(m.gain,0)) AS gain
        FROM effect_usage u JOIN case_history h ON h.id=u.id
        JOIN effect_cases origin ON origin.id=h.root_id
        JOIN effects root ON root.name=origin.effect_name
        LEFT JOIN effect_events l ON l.case_id=h.root_id AND l.role='accepted'
        LEFT JOIN events a ON a.id=l.event_id
        LEFT JOIN costs m ON m.case_id=u.id AND m.player_id=u.player_id
        GROUP BY u.player_id, u.effect_name, source, status
        ORDER BY u.player_id, u.display_name
    """)
    generators = Counter()
    for r in rows:
        pid = r["player_id"]
        if r["effect_name"] in GENERATORS:
            generators[pid, r["impact"]] += r["n"]
            continue
        source = r["source"]
        if source not in ("self", "chosen", "random", "judgeTargeted", "judgeRandom", "judgeGlobal", "judgeUnknown"):
            raise ValueError(f"Unknown effect source for {r['effect_name']}")
        players[pid]["effects"].append({
            "name": r["display_name"], "source": source, "status": r["status"], "impact": r["impact"],
            "group": CATEGORY.get(r["effect_name"], "global" if r["effect_name"].startswith("global_") else "other"),
            "n": r["n"], "loss": r["loss"], "gain": r["gain"],
        })

    # Count each removed instance, including ones already used. Filter by the
    # effect that caused the removal, not by the type of the removed effect.
    for row in db.execute("""
        SELECT h.recipient, cause.impact AS cause, h.impact AS target, count(*) AS n
        FROM case_history h JOIN effects cause ON cause.name=h.ended_by
        WHERE h.delivery='landed' AND h.end_reason='effect-removed'
        GROUP BY h.recipient, cause.impact, h.impact
    """):
        players[row["recipient"]]["removals"].append({
            "cause": row["cause"], "target": row["target"], "n": row["n"],
        })

    # One shield may block several incoming effects. Count stopped deliveries
    # once even when both sender and recipient have log entries.
    for row in db.execute("""
        SELECT c.target_player, count(*) AS n
        FROM effect_cases c
        JOIN effect_events l ON l.case_id=c.id AND l.role='protection-block'
        JOIN events e ON e.id=l.event_id
        JOIN effects shield ON shield.name=coalesce(
            json_extract(e.payload,'$.actionData.delivery.result.byEffect.effectName'),
            json_extract(e.payload,'$.actionData.byEffect.effectName')
        )
        WHERE c.delivery='protection-block' AND shield.impact='positive'
        GROUP BY c.target_player
    """):
        players[row["target_player"]]["protected"] = row["n"]
    for pid, p in players.items():
        for impact in ("negative", "positive", "neutral"):
            count = sum(r["n"] for r in p["effects"] if r["impact"] == impact)
            if count + generators[pid, impact] != p[impact]:
                raise ValueError(f"Не сходится разбивка эффектов {impact} у {p['name']}")
