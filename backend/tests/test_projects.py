import pytest


def test_get_projects(client):
    response = client.get("/projects")

    assert response.status_code == 200
    assert len(response.json()) == 3


def test_project_not_found(client):
    response = client.get("/projects/999")

    assert response.status_code == 404
    assert response.json() == {"detail": "Project not found"}


def test_create_project(client):
    payload = {
        "name": "test-agent",
        "repo_url": "https://github.com/example/test-agent"
    }

    response = client.post("/projects", json=payload)

    assert response.status_code == 201

    data = response.json()

    assert type(data["id"]) is int and data["id"] > 0
    assert data["id"] not in {1, 2, 3}
    assert data["name"] == payload["name"]
    assert data["repo_url"] == payload["repo_url"]
    assert data["language"] == "Python"

    # 验证新项目确实可以被查询
    get_response = client.get(f"/projects/{data['id']}")

    assert get_response.status_code == 200
    assert get_response.json() == data

@pytest.mark.parametrize("limit", [0, -1, 101, "abc"])
def test_invalid_limit(client, limit):
    response = client.get(
        "/projects",
        params={"limit": limit}
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "limit, expected_count",
    [
        (1, 1),
        (2, 2),
        (3, 3),
        (100, 3)
    ]
)
def test_valid_limit(client, limit, expected_count):
    response = client.get("/projects", params={"limit": limit})

    assert response.status_code == 200
    assert len(response.json()) == expected_count
    assert [project["id"] for project in response.json()] == [1, 2, 3][:limit]


@pytest.mark.parametrize("project_id", [0, -1, "abc"])
def test_invalid_project_id(client, project_id):
    response = client.get(f"/projects/{project_id}")

    assert response.status_code == 422

@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": "test-agent"},
        {"repo_url": "test-url"},
        {"name": 123, "repo_url": "test-url"},
        {"name": "", "repo_url": "test-url"},
        {"name": "a" * 101, "repo_url": "test-url"},
        {"name": "test-agent", "repo_url": ""},
        {"name": "test-agent", "repo_url": "a" * 2049},
        {
            "name": "test-agent",
            "repo_url": "test-url",
            "language": ""
        },
        {
            "name": "test-agent",
            "repo_url": "test-url",
            "language": "a" * 51
        }
    ]
)
def test_invalid_project_payload(client, payload):
    before_response = client.get("/projects")
    assert before_response.status_code == 200
    before = before_response.json()

    response = client.post("/projects", json=payload)

    assert response.status_code == 422

    after_response = client.get("/projects")
    assert after_response.status_code == 200
    after = after_response.json()

    assert after == before

@pytest.mark.parametrize(
    "name, repo_url, language",
    [
        ("a", "b", "c"),
        ("a" * 100, "b" * 2048, "c" * 50)
    ]
)
def test_project_payload_boundaries(
    client, name, repo_url, language
):
    payload = {
        "name": name,
        "repo_url": repo_url,
        "language": language
    }

    response = client.post("/projects", json=payload)

    assert response.status_code == 201

    data = response.json()

    assert data["name"] == name
    assert data["repo_url"] == repo_url
    assert data["language"] == language

def test_get_existing_project(client):
    response = client.get("/projects/1")

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == 1
    assert data["name"] == "personal-rag"
    assert data["language"] == "Python"

def test_create_project_custom_language(client):
    payload = {
        "name": "go-agent",
        "repo_url": "https://github.com/example/go-agent",
        "language": "Go"
    }

    response = client.post("/projects", json=payload)

    assert response.status_code == 201

    data = response.json()

    assert data["name"] == payload["name"]
    assert data["repo_url"] == payload["repo_url"]
    assert data["language"] == payload["language"]