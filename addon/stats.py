"""Query Anki's revlog and cards tables without touching the review screen."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Set, Tuple


@dataclass
class ChallengeProgress:
    goal_type: str
    goal_target: int
    current_value: int
    progress_ratio: float
    total_reviews: int
    review_correct: int
    review_incorrect: int
    relearned_lapses: int
    study_minutes: float
    is_complete: bool

    @property
    def accuracy_pct(self) -> Optional[int]:
        denom = self.review_correct + self.review_incorrect
        if denom == 0:
            return None
        return round((self.review_correct / denom) * 100)


def _deck_ids_for_filter(col: Any, deck_filter: Any) -> Optional[List[int]]:
    """Return matching deck IDs for a string or list of deck prefixes, or None for all."""
    if not deck_filter:
        return None
    if isinstance(deck_filter, str):
        filters = [deck_filter.strip()] if deck_filter.strip() else []
    else:
        filters = [str(f).strip() for f in deck_filter if str(f).strip()]
    if not filters:
        return None

    match_rules = [(f.lower(), f.lower() + "::", f.lower() + " ") for f in filters]
    matched: List[int] = []

    def _matches(name_low: str) -> bool:
        for exact, p_colon, p_space in match_rules:
            if name_low == exact or name_low.startswith(p_colon) or name_low.startswith(p_space):
                return True
        return False

    if hasattr(col, "decks") and hasattr(col.decks, "all_names_and_ids"):
        for item in col.decks.all_names_and_ids():
            if _matches(item.name.lower()):
                matched.append(int(item.id))
    elif hasattr(col, "decks") and hasattr(col.decks, "all"):
        for d in col.decks.all():
            if _matches(str(d.get("name", "")).lower()):
                matched.append(int(d["id"]))

    return matched


def _db_all(db: Any, sql: str, *params: Any) -> List[Tuple[Any, ...]]:
    """Support both Anki's DBProxy.all(sql, *params) and plain sqlite3 connections."""
    if hasattr(db, "all"):
        return list(db.all(sql, *params))
    return list(db.execute(sql, params).fetchall())


def count_mature_cards(col: Any, deck_filter: str = "", mature_ivl: int = 21) -> int:
    """Count non-suspended cards currently at or above the maturity interval."""
    deck_ids = _deck_ids_for_filter(col, deck_filter)
    if deck_ids is not None:
        if not deck_ids:
            return 0
        placeholders = ",".join("?" for _ in deck_ids)
        sql = f"SELECT COUNT(*) FROM cards WHERE did IN ({placeholders}) AND queue >= 0 AND ivl >= ?"
        rows = _db_all(col.db, sql, *deck_ids, mature_ivl)
    else:
        sql = "SELECT COUNT(*) FROM cards WHERE queue >= 0 AND ivl >= ?"
        rows = _db_all(col.db, sql, mature_ivl)
    return int(rows[0][0]) if rows else 0


def count_due_reviews_now(col: Any, deck_filter: str = "") -> int:
    """Count review cards due today (plus active learning cards) in the filtered decks."""
    today = int(col.sched.today)
    deck_ids = _deck_ids_for_filter(col, deck_filter)
    if deck_ids is not None:
        if not deck_ids:
            return 0
        placeholders = ",".join("?" for _ in deck_ids)
        # queue 2 = review, queue 1/3 = learning/day learning; ignore suspended (-1) and buried (-2/-3)
        sql = (
            f"SELECT COUNT(*) FROM cards WHERE did IN ({placeholders}) AND ("
            f"(queue = 2 AND due <= ?) OR queue IN (1, 3))"
        )
        rows = _db_all(col.db, sql, *deck_ids, today)
    else:
        sql = "SELECT COUNT(*) FROM cards WHERE (queue = 2 AND due <= ?) OR queue IN (1, 3)"
        rows = _db_all(col.db, sql, today)
    return int(rows[0][0]) if rows else 0


def query_revlog_stats(
    col: Any,
    started_at_ms: int,
    deck_filter: str = "",
    min_review_ms: int = 0,
) -> Tuple[int, int, int, int, float]:
    """Return (total_reviews, review_correct, review_incorrect, relearned_lapses, minutes).

    Uses revlog.type == 1 (Review cards) for accuracy so learning/relearning steps
    do not skew correct/incorrect ratios.

    A card counts as a 'relearned lapse' when it was rated Again (ease == 1) and
    subsequently rated Hard/Good/Easy (ease >= 2) within the challenge window.
    """
    deck_ids = _deck_ids_for_filter(col, deck_filter)
    if deck_ids is not None and not deck_ids:
        return (0, 0, 0, 0, 0.0)

    if deck_ids is not None:
        placeholders = ",".join("?" for _ in deck_ids)
        sql = (
            "SELECT r.cid, r.ease, r.type, r.time "
            "FROM revlog r "
            "JOIN cards c ON c.id = r.cid "
            f"WHERE r.id >= ? AND r.ease IN (1,2,3,4) AND r.time >= ? "
            f"AND c.did IN ({placeholders}) "
            "ORDER BY r.id ASC"
        )
        rows = _db_all(col.db, sql, int(started_at_ms), int(min_review_ms), *deck_ids)
    else:
        sql = (
            "SELECT cid, ease, type, time "
            "FROM revlog "
            "WHERE id >= ? AND ease IN (1,2,3,4) AND time >= ? "
            "ORDER BY id ASC"
        )
        rows = _db_all(col.db, sql, int(started_at_ms), int(min_review_ms))

    total = 0
    correct = 0
    incorrect = 0
    total_ms = 0
    lapsed_cards: Set[int] = set()
    relearned_cards: Set[int] = set()

    for cid, ease, rtype, rtime in rows:
        total_ms += int(rtime or 0)
        if ease >= 2:
            total += 1
        if rtype == 1:
            if ease == 1:
                incorrect += 1
            else:
                correct += 1

        if ease == 1:
            lapsed_cards.add(int(cid))
        elif int(cid) in lapsed_cards:
            relearned_cards.add(int(cid))

    return total, correct, incorrect, len(relearned_cards), total_ms / 60000.0


def evaluate_challenge(
    col: Any,
    *,
    goal_type: str,
    goal_target: int,
    started_at_ms: Optional[int],
    deck_filter: Any = "",
    baseline_mature: int = 0,
    due_zero_dates: Optional[Sequence[str]] = None,
    min_review_ms: int = 0,
    accumulated_reviews: int = 0,
    accumulated_correct: int = 0,
    accumulated_incorrect: int = 0,
    accumulated_relearned: int = 0,
    accumulated_minutes: float = 0.0,
    accumulated_mature: int = 0,
    is_tracking: bool = True,
) -> ChallengeProgress:
    """Compute live progress for a challenge.

    When is_tracking is False (another challenge is currently active), only
    banked accumulated progress is counted so only one challenge progresses at a time.
    """
    if is_tracking and started_at_ms is not None:
        live_total, live_correct, live_incorrect, live_relearned, live_minutes = query_revlog_stats(
            col,
            started_at_ms=started_at_ms,
            deck_filter=deck_filter,
            min_review_ms=min_review_ms,
        )
    else:
        live_total = live_correct = live_incorrect = live_relearned = 0
        live_minutes = 0.0

    total = int(accumulated_reviews) + live_total
    correct = int(accumulated_correct) + live_correct
    incorrect = int(accumulated_incorrect) + live_incorrect
    relearned = int(accumulated_relearned) + live_relearned
    minutes = float(accumulated_minutes) + live_minutes

    target = max(1, int(goal_target))
    if goal_type == "reviews":
        current = total
    elif goal_type == "mature_cards":
        if is_tracking:
            live_mature = max(0, count_mature_cards(col, deck_filter=deck_filter) - int(baseline_mature))
        else:
            live_mature = 0
        current = int(accumulated_mature) + live_mature
    elif goal_type == "due_zero_days":
        current = len(set(due_zero_dates or ()))
    else:
        current = total

    ratio = min(1.0, max(0.0, current / target))
    return ChallengeProgress(
        goal_type=goal_type,
        goal_target=target,
        current_value=current,
        progress_ratio=ratio,
        total_reviews=total,
        review_correct=correct,
        review_incorrect=incorrect,
        relearned_lapses=relearned,
        study_minutes=minutes,
        is_complete=(current >= target),
    )


def format_goal_label(goal_type: str, current: int, target: int) -> str:
    if goal_type == "reviews":
        return f"{current:,} / {target:,} reviews"
    if goal_type == "mature_cards":
        return f"{current:,} / {target:,} mature cards"
    if goal_type == "due_zero_days":
        return f"{current} / {target} due-zero days"
    return f"{current:,} / {target:,}"
