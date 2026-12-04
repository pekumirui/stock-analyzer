from __future__ import annotations

from tools.settings.render import PAGE, REBUILD, env_table, render, stale


def test_settings_doc_matches_the_code():
    bad = stale()
    assert not bad, f"環境変数・定数と合わない。`{REBUILD}` で作り直してコミットする: {bad}"


def test_every_env_read_and_backup_constant_is_listed():
    page = render()[PAGE]
    for name in env_table():
        assert f"| `{name}` |" in page, name
    assert "| `OFFSITE_DAILY_KEEP` | `7` |" in page
