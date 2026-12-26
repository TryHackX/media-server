"""The fields of a request (Request): each is what it should be, or the request is refused."""
from __future__ import annotations

import pytest
from php_runner import php

READ = "out((new Request('x', $data['fields']))->{$data['how']}(...$data['with']));"


@pytest.mark.parametrize(("how", "given", "more", "read"), [
    ("id", 7, [], 7), ("id", "7", [], 7), ("optionalId", None, [], None), ("optionalId", "", [], None),
    ("number", None, [48, 1, 100], 48), ("number", "", [48, 1, 100], 48), ("number", "100", [48, 1, 100], 100),
    ("text", "", [], ""), ("text", None, ["title"], "title"), ("optionalText", "", [], None), ("optionalText", "a", [], "a"),
    ("flag", None, [], False), ("flag", None, [True], True), ("flag", False, [True], False),
])
def test_a_field_is_read_as_what_it_should_be(how: str, given: object, more: list, read: object) -> None:
    assert php(READ, fields={"f": given} if given is not None else {}, how=how, **{"with": ["f", *more]}) == read


@pytest.mark.parametrize(("how", "given", "more"), [
    ("id", None, []), ("id", 0, []), ("id", True, []), ("id", 1.5, []), ("id", "1 or 2", []), ("id", [1], []), ("optionalId", "x", []),
    ("number", 0, [48, 1, 100]), ("number", "101", [48, 1, 100]), ("number", False, [48, 1, 100]),
    ("text", None, []), ("text", 5, []), ("text", ["a"], [""]), ("optionalText", 5, []), ("flag", "true", []), ("flag", 1, []),
])
def test_anything_else_is_refused(how: str, given: object, more: list) -> None:
    assert "BridgeRequestException" in php(READ, fails=True, fields={"f": given} if given is not None else {}, how=how, **{"with": ["f", *more]})
