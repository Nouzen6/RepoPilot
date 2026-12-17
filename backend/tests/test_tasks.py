import pytest


def create_test_task(client):
    payload = {
        "project_id": 1,
        "title": "test-task",
        "description": "test-description"
    }

    response = client.post("/tasks", json=payload)

    assert response.status_code == 201

    return response.json()

def test_create_task(client):
    data = create_test_task(client)

    assert type(data["id"]) is int and data["id"] > 0
    stored = client.get(f"/tasks/{data['id']}")
    assert stored.status_code == 200
    assert stored.json() == data
    assert data["project_id"] == 1
    assert data["title"] == "test-task"
    assert data["description"] == "test-description"
    assert data["status"] == "pending"

def test_create_task_project_not_found(client):
    payload = {
        "project_id": 999,
        "title": "test-task",
        "description": "test-description"
    }

    response = client.post("/tasks", json=payload)

    assert response.status_code == 404
    assert response.json() == {
        "detail": "Project not found"
    }

    get_response = client.get("/tasks")

    assert get_response.status_code == 200
    assert get_response.json() == []

def test_get_empty_tasks(client):
    response = client.get("/tasks")

    assert response.status_code == 200
    assert response.json() == []

def test_get_tasks(client):
    task = create_test_task(client)

    response = client.get("/tasks")

    assert response.status_code == 200
    assert response.json() == [task]

def test_get_task(client):
    task = create_test_task(client)

    response = client.get(f"/tasks/{task['id']}")

    assert response.status_code == 200
    assert response.json() == task

def test_task_not_found(client):
    response = client.get("/tasks/999")

    assert response.status_code == 404
    assert response.json() == {
        "detail": "Task not found"
    }


@pytest.mark.parametrize("task_id", [0, -1, "abc"])
def test_invalid_task_id(client, task_id):
    response = client.get(f"/tasks/{task_id}")

    assert response.status_code == 422

def test_start_task(client):
    task = create_test_task(client)

    response = client.patch(
        f"/tasks/{task['id']}/status",
        json={"status": "running"}
    )

    assert response.status_code == 200
    assert response.json()["status"] == "running"

    get_response = client.get(f"/tasks/{task['id']}")

    assert get_response.status_code == 200
    assert get_response.json() == {
        **task,
        "status": "running"
    }

def test_invalid_task_transition(client):
    task = create_test_task(client)

    response = client.patch(
        f"/tasks/{task['id']}/status",
        json={"status": "succeeded"}
    )

    assert response.status_code == 409

    get_response = client.get(f"/tasks/{task['id']}")

    assert get_response.status_code == 200
    assert get_response.json() == task

def test_update_task_not_found(client):
    response = client.patch(
        "/tasks/999/status",
        json={"status": "running"}
    )

    assert response.status_code == 404
    assert response.json() == {
        "detail": "Task not found"
    }

@pytest.mark.parametrize(
    "new_status",
    ["hello", "success", ""]
)
def test_invalid_task_status(client, new_status):
    task = create_test_task(client)

    response = client.patch(
        f"/tasks/{task['id']}/status",
        json={"status": new_status}
    )

    assert response.status_code == 422

def test_task_lifecycle(client):
    task = create_test_task(client)

    url = f"/tasks/{task['id']}/status"

    response = client.patch(
        url,
        json={"status": "running"}
    )

    assert response.status_code == 200

    response = client.patch(
        url,
        json={"status": "succeeded"}
    )

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"

    response = client.patch(
        url,
        json={"status": "running"}
    )

    assert response.status_code == 409

@pytest.mark.parametrize(
    "current_status, new_status, expected_code",
    [
        ("pending", "pending", 409),
        ("pending", "running", 200),
        ("pending", "succeeded", 409),
        ("pending", "failed", 409),
        ("pending", "cancelled", 200),

        ("running", "pending", 409),
        ("running", "running", 409),
        ("running", "succeeded", 200),
        ("running", "failed", 200),
        ("running", "cancelled", 200),

        ("succeeded", "pending", 409),
        ("succeeded", "running", 409),
        ("succeeded", "succeeded", 409),
        ("succeeded", "failed", 409),
        ("succeeded", "cancelled", 409),

        ("failed", "pending", 409),
        ("failed", "running", 409),
        ("failed", "succeeded", 409),
        ("failed", "failed", 409),
        ("failed", "cancelled", 409),

        ("cancelled", "pending", 409),
        ("cancelled", "running", 409),
        ("cancelled", "succeeded", 409),
        ("cancelled", "failed", 409),
        ("cancelled", "cancelled", 409)
    ]
)
def test_task_status_transitions(
    client, current_status, new_status, expected_code
):
    task = create_test_task(client)

    url = f"/tasks/{task['id']}/status"

    # 将任务调整到指定的初始状态
    if current_status in ["running", "succeeded", "failed"]:
        response = client.patch(
            url, json={"status": "running"}
        )
        assert response.status_code == 200

    if current_status in ["succeeded", "failed", "cancelled"]:
        response = client.patch(
            url, json={"status": current_status}
        )
        assert response.status_code == 200

    # 获取修改前的任务数据
    before = client.get(f"/tasks/{task['id']}")
    assert before.status_code == 200
    before_data = before.json()
    assert before_data["status"] == current_status

    # 执行真正需要测试的状态转换
    response = client.patch(
        url,
        json={"status": new_status}
    )

    assert response.status_code == expected_code

    # 查询修改后的实际数据
    after = client.get(f"/tasks/{task['id']}")
    assert after.status_code == 200

    if expected_code == 200:
        expected = {
            **before_data,
            "status": new_status
        }
        assert response.json() == expected
        assert after.json() == expected
    else:
        assert after.json() == before_data

@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"project_id": 1, "title": "test"},
        {"project_id": 1, "description": "test"},
        {"title": "test", "description": "test"},

        {"project_id": 0, "title": "test", "description": "test"},
        {"project_id": -1, "title": "test", "description": "test"},
        {"project_id": "abc", "title": "test", "description": "test"},

        {"project_id": 1, "title": "", "description": "test"},
        {"project_id": 1, "title": "a" * 101, "description": "test"},
        {"project_id": 1, "title": 123, "description": "test"},

        {"project_id": 1, "title": "test", "description": ""},
        {"project_id": 1, "title": "test", "description": "a" * 5001},
        {"project_id": 1, "title": "test", "description": 123},
        {
            "project_id": True,
            "title": "test",
            "description": "test"
        },
        {
            "project_id": "1",
            "title": "test",
            "description": "test"
        },
        {
            "project_id": 1.0,
            "title": "test",
            "description": "test"
        },
    ]
)
def test_invalid_task_payload(client, payload):
    before = client.get("/tasks")
    assert before.status_code == 200

    response = client.post("/tasks", json=payload)

    assert response.status_code == 422

    after = client.get("/tasks")
    assert after.status_code == 200
    assert after.json() == before.json()

@pytest.mark.parametrize(
    "title, description",
    [
        ("a", "test"),
        ("a" * 100, "test"),
        ("test", "a"),
        ("test", "a" * 5000),
    ]
)
def test_task_payload_boundaries(client, title, description):
    payload = {
        "project_id": 1,
        "title": title,
        "description": description
    }

    response = client.post("/tasks", json=payload)

    assert response.status_code == 201

    data = response.json()

    assert data["title"] == title
    assert data["description"] == description
    assert data["status"] == "pending"

@pytest.mark.parametrize("task_id", [0, -1, "abc"])
def test_invalid_update_task_id(client, task_id):
    response = client.patch(
        f"/tasks/{task_id}/status",
        json={"status": "running"}
    )

    assert response.status_code == 422