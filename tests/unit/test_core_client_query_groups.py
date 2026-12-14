# ---------- Клиент ядра: создание группы по запросу ----------
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.core_api.client import CoreClient


def test_create_query_group_sends_levels_for_relevance_filter(monkeypatch):
    client = CoreClient("http://core", "key", llm_timeout=150.0)
    calls = []

    def fake_request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return httpx.Response(202, json={})

    monkeypatch.setattr(client, "_request", fake_request)
    group = SimpleNamespace(id=uuid4(), marketplace="ozon", category="kids_clothing",
                            geo="Санкт-Петербург", search_query="Жилетки Демисезон",
                            level2="Детская одежда", level3="Демисезон", level4="Жилетки")

    client.create_query_group(group)

    method, path, kwargs = calls[0]
    assert (method, path) == ("POST", "/api/v1/query_groups")
    assert kwargs["json"] == {
        "external_id": str(group.id), "marketplace": "ozon", "category": "kids_clothing",
        "geo": "Санкт-Петербург", "search_query": "Жилетки Демисезон",
        "level2": "Детская одежда", "level3": "Демисезон", "level4": "Жилетки"}
