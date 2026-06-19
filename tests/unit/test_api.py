import pytest
from fastapi.testclient import TestClient
from quantbot.api.main import app

client = TestClient(app)

def test_get_dashboard():
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "QuantBot | Command Center" in response.text

def test_get_state():
    response = client.get("/api/state")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert "total_equity" in data

def test_execute_command_halt():
    response = client.post("/api/command", json={"command": "HALT"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    
    # Check that state was updated
    state_response = client.get("/api/state")
    assert state_response.json()["status"] == "HALTED"
    assert state_response.json()["circuit_breaker"] == "HARD_STOP"

def test_execute_command_start():
    # It might be HALTED from the previous test, let's start it
    response = client.post("/api/command", json={"command": "START"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    
    # Check that state was updated
    state_response = client.get("/api/state")
    assert state_response.json()["status"] == "RUNNING"
    assert state_response.json()["circuit_breaker"] == "NORMAL"

def test_execute_unknown_command():
    response = client.post("/api/command", json={"command": "BOOM"})
    assert response.status_code == 200
    assert response.json()["status"] == "error"
