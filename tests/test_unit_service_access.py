import inspect

import pytest

import unit_service_access as module
from unit_service_access import SERVICE_ACCESS_SIDES, parse_service_access


def _raises(fn, *args):
    try:
        fn(*args)
    except ValueError as exc:
        return str(exc)
    raise AssertionError("expected ValueError")


def test_missing_keys_mean_not_documented():
    result = parse_service_access({"model": "anything"})
    assert result.side is None and result.source is None
    assert result.is_documented is False


def test_null_side_keeps_the_explanatory_source():
    result = parse_service_access({
        "service_access_side": None,
        "service_access_source": "Not specified in supplied catalog"})
    assert result.side is None
    assert result.source == "Not specified in supplied catalog"


def test_unspecified_and_blank_normalise_to_none():
    for value in ("unspecified", "  Unspecified ", "", "   "):
        assert parse_service_access({"service_access_side": value}).side is None


def test_documented_side_requires_a_source():
    assert "requires service_access_source" in _raises(
        parse_service_access, {"service_access_side": "right"})
    assert "requires service_access_source" in _raises(
        parse_service_access,
        {"service_access_side": "bottom", "service_access_source": "  "})


def test_documented_side_with_source_is_accepted_and_case_insensitive():
    result = parse_service_access({
        "service_access_side": " Right ",
        "service_access_source": "Installation manual, section 6"})
    assert result.side == "right" and result.is_documented


def test_every_allowed_side_parses():
    for side in SERVICE_ACCESS_SIDES:
        assert parse_service_access({
            "service_access_side": side,
            "service_access_source": "manual"}).side == side


def test_unknown_side_is_rejected_with_the_allowed_values_listed():
    message = _raises(parse_service_access,
                      {"service_access_side": "depth", "service_access_source": "x"})
    assert "left" in message and "multiple" in message


def test_module_has_no_model_or_manufacturer_logic():
    source = inspect.getsource(module).lower()
    for token in ("qdmt", "kdmt", "carrier", "miraco"):
        assert token not in source
