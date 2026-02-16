from __future__ import annotations

from uuid import UUID

from app import store


def _u(value: int) -> UUID:
    return UUID(int=value)


def test_choose_next_objective_prefers_child_when_unlocked() -> None:
    a = _u(1)
    b = _u(2)
    c = _u(3)
    ordered = [a, b, c]
    parents = {a: set(), b: {a}, c: {b}}
    children = {a: {b}, b: {c}, c: set()}
    mastery = {
        str(a): {"value": 0.8},
        str(b): {"value": 0.0},
        str(c): {"value": 0.0},
    }

    selected = store._choose_next_objective_id(  # type: ignore[attr-defined]
        ordered_ids=ordered,
        parents=parents,
        children=children,
        mastery=mastery,
        current_objective_id=a,
    )
    assert selected == b


def test_choose_next_objective_stays_when_child_locked() -> None:
    a = _u(10)
    b = _u(11)
    ordered = [a, b]
    parents = {a: set(), b: {a}}
    children = {a: {b}, b: set()}
    mastery = {str(a): {"value": 0.2}, str(b): {"value": 0.0}}

    selected = store._choose_next_objective_id(  # type: ignore[attr-defined]
        ordered_ids=ordered,
        parents=parents,
        children=children,
        mastery=mastery,
        current_objective_id=a,
    )
    assert selected == a


def test_choose_next_objective_picks_lowest_mastery_unlocked_when_no_child() -> None:
    a = _u(20)
    b = _u(21)
    c = _u(22)
    ordered = [a, b, c]
    parents = {a: set(), b: set(), c: set()}
    children = {a: set(), b: set(), c: set()}
    mastery = {str(a): {"value": 0.6}, str(b): {"value": 0.2}, str(c): {"value": 0.4}}

    selected = store._choose_next_objective_id(  # type: ignore[attr-defined]
        ordered_ids=ordered,
        parents=parents,
        children=children,
        mastery=mastery,
        current_objective_id=a,
    )
    assert selected == b

