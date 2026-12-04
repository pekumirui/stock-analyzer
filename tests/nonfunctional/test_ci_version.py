from __future__ import annotations

import pytest

from tools.ci.version import next_tag


@pytest.mark.parametrize(("messages", "want"), [
    ("bug(KAB-1): x\nchore(KAB-2): y", "v0.139.267"),
    ("feature(KAB-1): x\nbug(KAB-2): y", "v0.140.0"),
    ("feat(KAB-1): x", "v0.140.0"),
    ("improve(KAB-1): x", "v0.139.267"),
    ("bug(KAB-1)!: x", "v1.0.0"),
    ("chore: x\n\nBREAKING CHANGE: y", "v1.0.0"),
    ("chore(KAB-1): mention feature(KAB-2): in the middle", "v0.139.267"),
])
def test_bump_follows_the_commit_titles(messages: str, want: str) -> None:
    assert next_tag("v0.139.266", messages) == want


def test_a_requested_bump_wins_and_the_first_tag_is_fixed() -> None:
    assert next_tag("v0.139.266", "feature(KAB-1): x", "patch") == "v0.139.267"
    assert next_tag("v1.2.3", "", "major") == "v2.0.0"
    assert next_tag("", "feature(KAB-1): x") == "v0.1.0"
    with pytest.raises(ValueError):
        next_tag("v1.2.3", "", "none")
