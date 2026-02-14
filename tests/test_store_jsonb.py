from app.store import _as_dict


def test_as_dict_from_json_string() -> None:
    data = _as_dict('{"a": 1, "b": {"c": 2}}')
    assert data["a"] == 1
    assert data["b"]["c"] == 2


def test_as_dict_from_invalid_string_returns_empty() -> None:
    assert _as_dict("not-json") == {}


def test_as_dict_passthrough_dict() -> None:
    original = {"x": 1}
    assert _as_dict(original) == original
