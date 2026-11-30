"""The complete browser uses real, owner-scoped pages, not just the first 100."""

from app.services.review_storage import persist_reviews

SOURCE_URL = "https://www.google.com/maps/place/Coffee+Shop"


def create_target(client, auth_header, user, name):
    response = client.post(
        "/api/targets",
        json={"name": name, "platform": "google_maps", "source_url": SOURCE_URL},
        headers=auth_header(user),
    )
    assert response.status_code == 201
    return response.get_json()["id"]


def seed(client, owner, target, count):
    persist_reviews(
        client.application.extensions["database"],
        owner_id=owner,
        target_id=target,
        reviews=[{"text": f"{target} review {i}", "rating": 4} for i in range(count)],
        skipped_count=0,
        source_kind="google_maps",
    )


def test_complete_review_pages_are_distinct_and_owned(client, auth_header):
    mine = create_target(client, auth_header, "user-a", "Mine")
    other = create_target(client, auth_header, "user-a", "Other")
    seed(client, "user-a", mine, 125)
    seed(client, "user-a", other, 1)
    url = f"/api/targets/{mine}/reviews"
    headers = auth_header("user-a")
    first = client.get(url, headers=headers)
    second = client.get(f"{url}?offset=100", headers=headers)
    assert first.status_code == second.status_code == 200
    a, b = first.get_json()["reviews"], second.get_json()["reviews"]
    assert len(a) == 100
    assert len(b) == 25
    assert len({row["id"] for row in a + b}) == 125
    assert all(row["text"].startswith(mine) for row in a + b)
    assert client.get(f"{url}?offset=200", headers=headers).get_json()["reviews"] == []
    assert client.get(f"{url}?offset=100", headers=auth_header("user-b")).status_code == 404
