from __future__ import annotations

from tools.settings.render import PAGE, env_table, render


def test_every_env_read_and_backup_constant_is_listed():
    page = render()[PAGE]
    for name in env_table():
        assert f"| `{name}` |" in page, name
    assert "| `OFFSITE_DAILY_KEEP` | `7` |" in page
