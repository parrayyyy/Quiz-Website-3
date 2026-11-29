"""Stage 5: topic-wise results. Pure functions (no Flask, no DB) so the maths is unit-testable.

Accuracy of a topic = correct / counted, where `counted` is every question of that topic, or - when
count_unanswered_as_wrong is False - only the ones the student actually answered.
Status: accuracy >= strong -> "strong", >= average -> "average", else "weak"; no counted question -> "none".
"""
STRONG, AVERAGE, WEAK, NONE = "strong", "average", "weak", "none"
_ORDER = {WEAK: 0, AVERAGE: 1, STRONG: 2, NONE: 3}


def classify(correct: int, counted: int, strong: float, average: float) -> str:
    if counted <= 0:
        return NONE
    acc = round(correct / counted, 9)
    if acc >= strong - 1e-9:
        return STRONG
    if acc >= average - 1e-9:
        return AVERAGE
    return WEAK


def topic_stats(items: list[dict], strong: float, average: float, count_unanswered_as_wrong: bool = True) -> list[dict]:
    """items: [{"topic_id", "topic", "unit", "selected_index", "is_correct"}] -> one row per topic,
    weakest first (then by name). accuracy is a 0-100 float rounded to 1 decimal, or None if no data."""
    rows: dict = {}
    for it in items:
        r = rows.setdefault(it["topic_id"], {"topic_id": it["topic_id"], "name": it["topic"], "unit": it.get("unit") or "",
                                             "correct": 0, "wrong": 0, "unanswered": 0})
        if it["selected_index"] is None:
            r["unanswered"] += 1
        elif it["is_correct"]:
            r["correct"] += 1
        else:
            r["wrong"] += 1
    out = []
    for r in rows.values():
        r["total"] = r["correct"] + r["wrong"] + r["unanswered"]
        r["counted"] = r["total"] if count_unanswered_as_wrong else r["correct"] + r["wrong"]
        r["accuracy"] = round(100 * r["correct"] / r["counted"], 1) if r["counted"] else None
        r["status"] = classify(r["correct"], r["counted"], strong, average)
        out.append(r)
    out.sort(key=lambda r: (_ORDER[r["status"]], r["accuracy"] if r["accuracy"] is not None else 101, r["name"].casefold()))
    return out


def overall(items: list[dict], count_unanswered_as_wrong: bool = True) -> dict:
    correct = sum(1 for i in items if i["selected_index"] is not None and i["is_correct"])
    unanswered = sum(1 for i in items if i["selected_index"] is None)
    counted = len(items) if count_unanswered_as_wrong else len(items) - unanswered
    return {"correct": correct, "unanswered": unanswered, "total": len(items), "counted": counted,
            "accuracy": round(100 * correct / counted, 1) if counted else None}


def focus_list(stats: list[dict]) -> list[dict]:
    """The topics to revise: weak ones first, then average ones (stats are already sorted that way)."""
    return [s for s in stats if s["status"] in (WEAK, AVERAGE)]
