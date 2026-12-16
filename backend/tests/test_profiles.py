import hashlib
import secrets
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.profiles import SESSION_COOKIE

PASSWORD = "local-test-password"
NAMES = {"first_name": "Jamie", "last_name": "Kim"}
ASPIRIN = {
    "rxcui": "1191", "name": "Aspirin", "tty": "IN",
    "ingredients": ["aspirin"], "source": "search",
}
IBUPROFEN = {
    "rxcui": "5640", "name": "Ibuprofen", "tty": "IN",
    "ingredients": ["ibuprofen"], "source": "photo",
}


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "profiles.sqlite3"
    monkeypatch.setenv("PROFILES_DB_PATH", str(path))
    return path


@pytest.fixture
def client(db_path):
    with TestClient(app) as client:
        yield client


def recovery_setup(code=None):
    return {"new_recovery_code": code or secrets.token_hex(16), "recovery_saved": True}


def register(client, username="caretaker", code=None):
    response = client.post(
        "/api/auth/register", json={"username": username, "password": PASSWORD, **NAMES, **recovery_setup(code)}
    )
    assert response.status_code == 201, response.text
    return response


def add_patient(client, first_name, last_name):
    response = client.post("/api/patients", json={"first_name": first_name, "last_name": last_name})
    assert response.status_code == 201, response.text
    return f"/api/patients/{response.json()['id']}"


def medications(client, patient):
    response = client.get(patient)
    assert response.status_code == 200, response.text
    return response.json()["medications"]


def add_medication(client, patient, medication):
    return client.post(f"{patient}/medications", json=medication)


def test_register_login_logout_and_session_revocation(client, db_path):
    assert client.get("/api/auth/session").status_code == 401
    short_password = client.post(
        "/api/auth/register", json={"username": "Caretaker", "password": "short", **NAMES, **recovery_setup()}
    )
    assert short_password.status_code == 422
    assert "short" not in short_password.text
    response = register(client, "CareTaker")
    assert "HttpOnly" in response.headers["Set-Cookie"]
    assert "SameSite=strict" in response.headers["Set-Cookie"]
    assert response.json().keys() == {"id", "username", "first_name", "last_name"}
    assert {field: response.json()[field] for field in NAMES} == NAMES
    assert client.get("/api/auth/session").json() == response.json()
    assert client.get("/api/auth/session").headers["Cache-Control"] == "no-store"
    session_token = client.cookies[SESSION_COOKIE]

    duplicate = client.post(
        "/api/auth/register", json={"username": "caretaker", "password": PASSWORD, **NAMES, **recovery_setup()}
    )
    assert duplicate.status_code == 409
    with closing(sqlite3.connect(db_path)) as db:
        salt, digest = db.execute("SELECT password_salt, password_hash FROM caretakers").fetchone()
        (stored_token,) = db.execute("SELECT token_hash FROM sessions").fetchone()
        assert len(salt) == 16 and isinstance(digest, bytes) and digest != PASSWORD.encode()
        assert stored_token != session_token.encode()

    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/session").status_code == 401
    assert client.get("/api/auth/session", headers={"Cookie": f"{SESSION_COOKIE}={session_token}"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "caretaker", "password": "wrong-password"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "caretaker", "password": PASSWORD}).json() == response.json()


def test_profile_change_checks_local_accounts_and_keeps_patients(client):
    assert client.patch("/api/auth/account", json={"username": "available"}).status_code == 401
    caretaker = register(client, "original").json()
    patient = add_patient(client, "Sam", "Rivera")
    assert add_medication(client, patient, ASPIRIN).status_code == 201
    with TestClient(app) as other:
        register(other, "Taken")
        assert client.patch("/api/auth/account", json={"username": "TAKEN", "first_name": "New"}).status_code == 409
        assert client.get("/api/auth/session").json() == caretaker
        assert other.get("/api/auth/session").json()["username"] == "Taken"

    assert client.patch("/api/auth/account", json={"username": "two words"}).status_code == 422
    assert client.patch("/api/auth/account", json={"last_name": "   "}).status_code == 422
    assert client.patch("/api/auth/account", json={"username": "Original"}).status_code == 200
    updated = client.patch(
        "/api/auth/account", json={"username": "new-name", "first_name": "  Alex  ", "last_name": "O’Neill"}
    )
    assert updated.json() == {
        "id": caretaker["id"], "username": "new-name", "first_name": "Alex", "last_name": "O’Neill",
    }
    assert client.get("/api/auth/session").json() == updated.json()
    assert medications(client, patient) == [ASPIRIN]
    assert client.post("/api/auth/logout").status_code == 204
    assert client.post("/api/auth/login", json={"username": "original", "password": PASSWORD}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "new-name", "password": PASSWORD}).json() == updated.json()


def test_registration_requires_both_names(client):
    credentials = {"username": "caretaker", "password": PASSWORD, **recovery_setup()}
    for names in ({"first_name": "Jamie"}, {"last_name": "Kim"}, {**NAMES, "first_name": "   "}):
        assert client.post("/api/auth/register", json={**credentials, **names}).status_code == 422
    response = client.post("/api/auth/register", json={**credentials, "first_name": " Jamie ", "last_name": " Kim "})
    assert response.status_code == 201
    assert {field: response.json()[field] for field in NAMES} == NAMES


def test_registration_requires_a_saved_unique_recovery_code(client, db_path):
    credentials = {"username": "caretaker", "password": PASSWORD, **NAMES}
    setup = recovery_setup()
    assert client.post("/api/auth/register", json=credentials).status_code == 422
    response = client.post("/api/auth/register", json={**credentials, **setup, "recovery_saved": False})
    assert response.status_code == 422
    assert client.post("/api/auth/register", json={**credentials, **setup}).status_code == 201
    response = client.post("/api/auth/register", json={**credentials, **setup, "username": "another"})
    assert response.status_code == 409
    assert "recovery code" in response.json()["detail"]
    with closing(sqlite3.connect(db_path)) as db:
        (digest,) = db.execute("SELECT recovery_code_hash FROM caretakers").fetchone()
        assert digest == hashlib.sha256(bytes.fromhex(setup["new_recovery_code"])).digest()


def test_password_reset_requires_the_right_code_rotates_it_and_keeps_patient_data(client):
    original_code = secrets.token_hex(16)
    caretaker = register(client, code=original_code).json()
    patient = add_patient(client, "Alex", "Lee")
    assert add_medication(client, patient, ASPIRIN).status_code == 201
    new_password = "my-replacement-password"
    reset = {"username": "CARETAKER", "new_password": new_password, **recovery_setup()}
    formatted_code = "-".join(original_code[index:index + 8].upper() for index in range(0, 32, 8))
    with TestClient(app) as recovering, TestClient(app) as other:
        other_code = secrets.token_hex(16)
        register(other, "another", other_code)
        wrong_code = recovering.post("/api/auth/reset-password", json={**reset, "recovery_code": other_code})
        unknown_user = recovering.post(
            "/api/auth/reset-password", json={**reset, "username": "unknown", "recovery_code": original_code}
        )
        assert wrong_code.status_code == unknown_user.status_code == 403
        assert wrong_code.json() == unknown_user.json()
        assert recovering.post(
            "/api/auth/reset-password", json={**reset, "recovery_code": formatted_code, "recovery_saved": False}
        ).status_code == 422
        assert recovering.post(
            "/api/auth/reset-password", json={**reset, "recovery_code": formatted_code, "new_recovery_code": other_code}
        ).status_code == 409
        assert client.get("/api/auth/session").json() == caretaker

        assert recovering.post(
            "/api/auth/reset-password", json={**reset, "recovery_code": formatted_code}
        ).status_code == 204
        assert client.get("/api/auth/session").status_code == 401
        assert other.get("/api/auth/session").json()["username"] == "another"
        assert recovering.post(
            "/api/auth/reset-password", json={**reset, **recovery_setup(), "recovery_code": original_code}
        ).status_code == 403
        assert recovering.post("/api/auth/login", json={"username": "caretaker", "password": PASSWORD}).status_code == 401
        assert recovering.post("/api/auth/login", json={"username": "caretaker", "password": new_password}).json() == caretaker
        assert medications(recovering, patient) == [ASPIRIN]
        assert recovering.post(
            "/api/auth/reset-password", json={**reset, **recovery_setup(), "recovery_code": reset["new_recovery_code"]}
        ).status_code == 204


def test_replacing_recovery_code_requires_current_password(client):
    old_code = secrets.token_hex(16)
    register(client, code=old_code)
    setup = recovery_setup()
    assert client.put("/api/auth/recovery-code", json={**setup, "password": "wrong-password"}).status_code == 403
    assert client.put("/api/auth/recovery-code", json={**setup, "password": PASSWORD}).status_code == 204
    reset = {"username": "caretaker", "new_password": "a-replacement-password", **recovery_setup()}
    assert client.post("/api/auth/reset-password", json={**reset, "recovery_code": old_code}).status_code == 403
    assert client.post(
        "/api/auth/reset-password", json={**reset, "recovery_code": setup["new_recovery_code"]}
    ).status_code == 204


def test_existing_account_can_add_names_after_database_migration(db_path):
    salt = b"test-legacy-salt"
    digest = hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), salt, 600_000)
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("""
            CREATE TABLE caretakers (
                id INTEGER PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_salt BLOB NOT NULL, password_hash BLOB NOT NULL
            )
        """)
        db.execute("INSERT INTO caretakers VALUES (1, ?, ?, ?)", ("legacy", salt, digest))
        db.execute("""
            CREATE TABLE patients (
                id INTEGER PRIMARY KEY, caretaker_id INTEGER NOT NULL REFERENCES caretakers (id) ON DELETE CASCADE,
                name TEXT NOT NULL
            )
        """)
        db.execute("INSERT INTO patients VALUES (1, 1, 'Alex Lee')")
        db.execute("INSERT INTO patients VALUES (7, 1, 'Sam Rivera')")
        db.execute("ALTER TABLE patients ADD COLUMN patient_number INTEGER")
        db.execute("UPDATE patients SET patient_number = CASE id WHEN 1 THEN 1 ELSE 2 END")
        db.execute("CREATE UNIQUE INDEX patients_by_number ON patients (caretaker_id, patient_number)")

    with TestClient(app) as legacy:
        response = legacy.post("/api/auth/login", json={"username": "legacy", "password": PASSWORD})
        assert response.json() == {"id": 1, "username": "legacy", "first_name": None, "last_name": None}
        response = legacy.patch("/api/auth/account", json=NAMES)
        assert response.json() == {"id": 1, "username": "legacy", **NAMES}
        assert legacy.put("/api/auth/recovery-code", json={"password": PASSWORD, **recovery_setup()}).status_code == 204
        assert legacy.get("/api/patients/1").json() == {
            "id": 1, "name": "Alex Lee",
            "first_name": None, "last_name": None, "medications": [],
        }
        assert legacy.get("/api/patients/7").json()["name"] == "Sam Rivera"
        response = legacy.patch("/api/patients/1", json={"first_name": "Alex", "last_name": "de León"})
        assert response.json()["name"] == "Alex de León"

    with TestClient(app) as restarted:
        response = restarted.post("/api/auth/login", json={"username": "legacy", "password": PASSWORD})
        assert response.json() == {"id": 1, "username": "legacy", **NAMES}
        assert restarted.get("/api/patients/1").json()["last_name"] == "de León"
        assert restarted.get("/api/patients/7").json()["name"] == "Sam Rivera"
    with closing(sqlite3.connect(db_path)) as db:
        assert "patient_number" not in {column[1] for column in db.execute("PRAGMA table_info(patients)")}


def test_account_deletion_requires_confirmation_and_password_and_removes_owned_data(client, db_path):
    def delete_account(browser, **body):
        return browser.request("DELETE", "/api/auth/account", json=body)

    assert delete_account(client, password=PASSWORD, confirmed=True).status_code == 401
    caretaker = register(client).json()
    patient = add_patient(client, "Sam", "Rivera")
    assert add_medication(client, patient, ASPIRIN).status_code == 201
    patient_id = int(patient.rsplit("/", 1)[-1])

    with TestClient(app) as second_session, TestClient(app) as other:
        assert second_session.post("/api/auth/login", json={"username": "caretaker", "password": PASSWORD}).status_code == 200
        second_token = second_session.cookies[SESSION_COOKIE]
        other_caretaker = other.post(
            "/api/auth/register", json={"username": "other", "password": "other-password", **NAMES, **recovery_setup()}
        ).json()
        other_patient = add_patient(other, "Alex", "Lee")
        assert add_medication(other, other_patient, IBUPROFEN).status_code == 201

        assert delete_account(client, password=PASSWORD).status_code == 422
        assert delete_account(client, password=PASSWORD, confirmed=False).status_code == 422
        assert delete_account(client, password="other-password", confirmed=True).status_code == 403
        assert medications(client, patient) == [ASPIRIN]

        assert delete_account(client, password=PASSWORD, confirmed=True).status_code == 204
        assert SESSION_COOKIE not in client.cookies
        assert client.get("/api/auth/session").status_code == 401
        assert second_session.get("/api/auth/session", headers={"Cookie": f"{SESSION_COOKIE}={second_token}"}).status_code == 401
        assert client.post("/api/auth/login", json={"username": "caretaker", "password": PASSWORD}).status_code == 401
        assert other.get("/api/auth/session").json() == other_caretaker
        assert medications(other, other_patient) == [IBUPROFEN]

    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT 1 FROM caretakers WHERE id = ?", (caretaker["id"],)).fetchone() is None
        assert db.execute("SELECT 1 FROM sessions WHERE caretaker_id = ?", (caretaker["id"],)).fetchone() is None
        assert db.execute("SELECT 1 FROM patients WHERE caretaker_id = ?", (caretaker["id"],)).fetchone() is None
        assert db.execute("SELECT 1 FROM patient_medications WHERE patient_id = ?", (patient_id,)).fetchone() is None
    assert register(client).json()["id"] != caretaker["id"]


def test_profiles_and_medications_survive_new_session_and_backend_startup(db_path):
    with TestClient(app) as first:
        register(first)
        # The same display name and the same RxCUI can be used by different patients.
        both = add_patient(first, "Alex", "Lee")
        one = add_patient(first, "Alex", "Lee")
        empty = add_patient(first, "Sam", "Rivera")
        assert medications(first, empty) == []
        assert add_medication(first, both, ASPIRIN).status_code == 201
        assert add_medication(first, both, IBUPROFEN).json() == [ASPIRIN, IBUPROFEN]
        assert add_medication(first, one, ASPIRIN).json() == [ASPIRIN]
        assert add_medication(first, one, ASPIRIN).status_code == 409
        assert first.delete(f"{one}/medications/{ASPIRIN['rxcui']}").json() == []
        assert medications(first, both) == [ASPIRIN, IBUPROFEN]
        assert first.post("/api/auth/logout").status_code == 204

    with TestClient(app) as restarted:
        assert restarted.get("/api/patients").status_code == 401
        assert restarted.post("/api/auth/login", json={"username": "caretaker", "password": PASSWORD}).status_code == 200
        assert [entry["name"] for entry in restarted.get("/api/patients").json()] == ["Alex Lee", "Alex Lee", "Sam Rivera"]
        assert medications(restarted, both) == [ASPIRIN, IBUPROFEN]
        assert medications(restarted, one) == []
        assert medications(restarted, empty) == []


def test_caretaker_cannot_read_or_change_another_accounts_patient(client):
    register(client, "first")
    first_patient = add_patient(client, "Alex", "Lee")
    assert add_medication(client, first_patient, ASPIRIN).status_code == 201
    names = {"first_name": "Changed", "last_name": "Name"}
    with TestClient(app) as other:
        assert other.get(first_patient).status_code == 401
        assert other.patch(first_patient, json=names).status_code == 401
        assert other.delete(first_patient).status_code == 401
        assert add_medication(other, first_patient, IBUPROFEN).status_code == 401
        assert other.delete(f"{first_patient}/medications/{ASPIRIN['rxcui']}").status_code == 401
        register(other, "second")
        assert other.get("/api/patients").json() == []
        second_patient = add_patient(other, "Sam", "Rivera")
        assert other.get(first_patient).status_code == 404
        assert other.patch(first_patient, json=names).status_code == 404
        assert other.delete(first_patient).status_code == 404
        assert add_medication(other, first_patient, IBUPROFEN).status_code == 404
        assert other.delete(f"{first_patient}/medications/{ASPIRIN['rxcui']}").status_code == 404
        assert client.get(second_patient).status_code == 404
    assert medications(client, first_patient) == [ASPIRIN]
    assert client.get(first_patient).json()["name"] == "Alex Lee"


def test_edit_patient_name_updates_list_and_preserves_medications(client):
    register(client)
    patient = add_patient(client, "Alex", "Lee")
    assert add_medication(client, patient, ASPIRIN).status_code == 201
    assert client.patch(patient, json={"first_name": "Anne Marie", "last_name": "   "}).status_code == 422
    response = client.patch(patient, json={"first_name": "  Anne Marie  ", "last_name": " de León "})
    assert response.status_code == 200
    renamed = response.json()
    assert renamed["name"] == "Anne Marie de León"
    assert renamed["first_name"] == "Anne Marie"
    assert renamed["last_name"] == "de León"
    assert client.get("/api/patients").json() == [renamed]
    assert client.get(patient).json() == {**renamed, "medications": [ASPIRIN]}


def test_deleting_patient_removes_all_of_their_data_and_keeps_other_profiles(client, db_path):
    caretaker = register(client).json()
    remaining = add_patient(client, "Sam", "Rivera")
    deleted = add_patient(client, "Alex", "Lee")
    assert add_medication(client, remaining, ASPIRIN).status_code == 201
    assert add_medication(client, deleted, ASPIRIN).status_code == 201
    assert add_medication(client, deleted, IBUPROFEN).status_code == 201

    assert client.delete(deleted).status_code == 204
    assert client.get(deleted).status_code == 404
    assert client.delete(deleted).status_code == 404
    assert add_medication(client, deleted, IBUPROFEN).status_code == 404
    assert [patient["name"] for patient in client.get("/api/patients").json()] == ["Sam Rivera"]
    assert medications(client, remaining) == [ASPIRIN]
    assert client.get("/api/auth/session").json() == caretaker

    deleted_id = int(deleted.rsplit("/", 1)[-1])
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT 1 FROM patients WHERE id = ?", (deleted_id,)).fetchone() is None
        assert db.execute("SELECT 1 FROM patient_medications WHERE patient_id = ?", (deleted_id,)).fetchone() is None
    assert add_patient(client, "Alex", "Lee") != deleted


def test_deleting_middle_patient_preserves_actual_ids_and_medications(client, db_path):
    caretaker = register(client).json()
    first = add_patient(client, "Alex", "Lee")
    deleted = add_patient(client, "Jamie", "Lee")
    third = add_patient(client, "Sam", "Rivera")
    fourth = add_patient(client, "Morgan", "Kim")
    assert add_medication(client, third, ASPIRIN).status_code == 201
    assert add_medication(client, fourth, IBUPROFEN).status_code == 201

    def patient_paths(browser):
        return [f"/api/patients/{patient['id']}" for patient in browser.get("/api/patients").json()]

    assert patient_paths(client) == [first, deleted, third, fourth]
    with TestClient(app) as other:
        register(other, "separate")
        other_first = add_patient(other, "Alex", "Lee")
        other_second = add_patient(other, "Jamie", "Lee")
        assert patient_paths(other) == [other_first, other_second]

        assert client.delete(deleted).status_code == 204
        assert client.get(deleted).status_code == 404
        assert patient_paths(client) == [first, third, fourth]
        assert patient_paths(other) == [other_first, other_second]
        assert medications(client, third) == [ASPIRIN]
        assert medications(client, fourth) == [IBUPROFEN]

    with closing(sqlite3.connect(db_path)) as db:
        rows = db.execute(
            "SELECT id FROM patients WHERE caretaker_id = ? ORDER BY id", (caretaker["id"],)
        ).fetchall()
        assert [f"/api/patients/{patient_id}" for (patient_id,) in rows] == [first, third, fourth]

    new_patient = add_patient(client, "Jamie", "Lee")
    assert new_patient != deleted
    assert patient_paths(client) == [first, third, fourth, new_patient]


def test_patient_name_medication_validation_and_list_limit(client):
    register(client)
    for invalid_name in (
        {"first_name": "Alex"},
        {"last_name": "Lee"},
        {"first_name": "   ", "last_name": "Lee"},
        {"first_name": "Alex", "last_name": "   "},
    ):
        assert client.post("/api/patients", json=invalid_name).status_code == 422
    assert client.get("/api/patients").json() == []
    patient = add_patient(client, "  Alex  ", "  Lee  ")
    assert client.get(patient).json()["name"] == "Alex Lee"
    assert add_medication(client, patient, {**ASPIRIN, "rxcui": "invalid"}).status_code == 422
    for number in range(1, 11):
        assert add_medication(client, patient, {**ASPIRIN, "rxcui": str(number)}).status_code == 201
    assert add_medication(client, patient, IBUPROFEN).status_code == 409
    assert len(medications(client, patient)) == 10
    assert client.delete(f"{patient}/medications/1").status_code == 200
    assert add_medication(client, patient, IBUPROFEN).status_code == 201
