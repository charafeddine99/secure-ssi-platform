"""Holder sign-up rules, step 1: the name and the password (owner decisions of 2026-12-12)."""

import pytest

from app.domain.display_name_policy import display_name_problem, normalized_display_name
from app.domain.password_policy import MAXIMUM_LENGTH, MINIMUM_LENGTH, password_problem


@pytest.mark.parametrize("name", ["Al", "Cher", "Ayşe Yılmaz", "Ελένη", "محمد", "  Jo  ", "x" * 200])
def test_names_of_any_script_and_any_number_of_words_are_accepted(name):
    assert display_name_problem(name) is None


@pytest.mark.parametrize(("name", "fragment"), [
    ("", "2 to 200"),
    ("   ", "2 to 200"),
    (" a ", "2 to 200"),
    ("x" * 201, "at most 200"),
    ("Bad\x00Name", "cannot be used"),
    ("Line\nBreak", "cannot be used"),
    ("Tab\tName", "cannot be used"),
    ("Evil\u202eeman", "cannot be used"),
])
def test_unusable_names_are_refused(name, fragment):
    assert fragment in display_name_problem(name)


def test_the_stored_name_is_trimmed_but_keeps_inner_spacing():
    assert normalized_display_name("  Ada  Lovelace ") == "Ada  Lovelace"


def test_the_password_limits_match_the_owner_decision():
    assert MINIMUM_LENGTH == 15
    assert MAXIMUM_LENGTH >= 64


@pytest.mark.parametrize("password", [
    "correct horse battery staple",      # spaces
    "çok güzel bir şifre cümlesi",       # Turkish letters
    "パスワードではない長い文章です。はい",   # non-Latin script
    "x7 " + "long passphrase " * 4,        # 64+ characters
])
def test_spaces_unicode_and_long_passphrases_are_accepted(password):
    assert password_problem(password, username="holder@example.test") is None


def test_no_composition_rule_is_applied():
    # Only lower-case letters, no digit or symbol: still accepted when long and not common.
    assert password_problem("lowercase only but quite long", username="holder@example.test") is None


def test_a_password_over_the_maximum_is_refused():
    assert password_problem("a1b2c3d4e5" * 103, username="holder@example.test") == "This password is too long."
