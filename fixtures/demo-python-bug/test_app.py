import pytest

from app import normalize_name


def test_empty_name_is_normalized_safely() -> None:
    assert normalize_name("") == ""


def test_normal_name_is_regression_safe() -> None:
    assert normalize_name("  ada lovelace  ") == "Ada Lovelace"
