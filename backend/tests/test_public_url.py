"""SA_PUBLIC_URL: where the app lives. Opened on another domain (an old one), the app goes there and
takes the device's saved data along (frontend lib/domainMove.ts)."""

from __future__ import annotations

import pytest

from app.core.config import Settings, settings


def test_public_url_is_kept_as_an_origin():
    assert Settings(SA_PUBLIC_URL="https://new.example/").public_url == "https://new.example"


@pytest.mark.parametrize("value", ["new.example", "https://new.example/app", "ftp://new.example"])
def test_a_public_url_that_is_not_an_origin_refuses_to_boot(value):
    # The move keeps only scheme and host: a path would be dropped without a word.
    with pytest.raises(ValueError, match="SA_PUBLIC_URL"):
        Settings(SA_PUBLIC_URL=value)


@pytest.mark.asyncio
async def test_site_tells_the_app_where_it_lives(client, monkeypatch):
    monkeypatch.setattr(settings, "public_url", "")
    assert (await client.get("/api/v1/site")).json() == {"public_url": None}
    monkeypatch.setattr(settings, "public_url", "https://new.example")
    assert (await client.get("/api/v1/site")).json() == {"public_url": "https://new.example"}
