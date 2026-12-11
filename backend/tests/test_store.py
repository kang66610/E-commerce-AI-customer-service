from test_foundation import client


def test_store_browses_catalog_and_product_detail_without_login(client):
    categories = client.get("/api/v1/store/categories")
    assert categories.status_code == 200
    names = [item["category"] for item in categories.json["items"]]
    assert {"手表", "耳机", "键盘", "音箱", "配件"} <= set(names)

    page = client.get("/api/v1/store/products?category=手表&sort=price_asc&limit=5")
    assert page.status_code == 200, page.json
    items = page.json["items"]
    assert items and all(item["category"] == "手表" for item in items)
    prices = [item["price_cents"] for item in items]
    assert prices == sorted(prices)
    assert all("attributes" in item and item["attributes"] for item in items)
    assert page.json["total"] >= len(items)

    detail = client.get(f"/api/v1/store/products/{items[0]['sku']}")
    assert detail.status_code == 200
    assert detail.json["product"]["sku"] == items[0]["sku"]
    assert detail.json["product"]["attributes"]
    assert all(row["category"] == detail.json["product"]["category"] for row in detail.json["related"])
    assert len(detail.json["related"]) <= 4

    assert client.get("/api/v1/store/products/QJ-9999").status_code == 404
    assert client.get("/api/v1/store/products?sort=unknown").status_code == 400
    assert client.get("/api/v1/store/products?min_price_cents=-1").status_code == 400


def test_store_search_and_offset_pagination(client):
    first = client.get("/api/v1/store/products?sort=new&limit=5&offset=0")
    second = client.get("/api/v1/store/products?sort=new&limit=5&offset=5")
    assert first.status_code == second.status_code == 200
    assert first.json["total"] >= 250
    assert first.json["has_more"] is True and first.json["next_offset"] == 5
    assert not ({row["sku"] for row in first.json["items"]} & {row["sku"] for row in second.json["items"]})

    search = client.get("/api/v1/store/products?q=方舟智能手表")
    assert [row["sku"] for row in search.json["items"]] == ["QJ-003"]

    affordable = client.get("/api/v1/store/products?category=手表&max_price_cents=30000&limit=48")
    assert affordable.json["items"]
    assert all(row["price_cents"] <= 30000 for row in affordable.json["items"])
