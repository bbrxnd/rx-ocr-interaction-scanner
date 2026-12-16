"""Local caretaker accounts, sessions, patient factors, and medication lists."""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, StringConstraints

router = APIRouter(prefix="/api", tags=["Caretaker profiles"])
SESSION_COOKIE = "caretaker_session"
SESSION_SECONDS = 7 * 24 * 60 * 60
MAX_MEDICATIONS = 10
RxCUI = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,10}$")]
Username = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_.-]{3,40}$")]
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class Credentials(BaseModel):
    username: Username
    password: SecretStr


class RecoverySetup(BaseModel):
    new_recovery_code: SecretStr
    recovery_saved: Literal[True]


class Registration(Credentials, RecoverySetup):
    first_name: PersonName
    last_name: PersonName


class PasswordReset(RecoverySetup):
    username: Username
    recovery_code: SecretStr
    new_password: SecretStr


class RecoveryCodeChange(RecoverySetup):
    password: SecretStr


class ProfileChange(BaseModel):
    first_name: PersonName | None = None
    last_name: PersonName | None = None
    username: Username | None = None


class AccountDeletion(BaseModel):
    password: SecretStr
    confirmed: Literal[True]


class PatientInput(BaseModel):
    first_name: PersonName
    last_name: PersonName


class PatientFactors(BaseModel):
    foods: str = Field(default="", max_length=2000)
    drinks: str = Field(default="", max_length=2000)
    allergies: str = Field(default="", max_length=2000)
    habits: str = Field(default="", max_length=2000)


class SavedMedication(BaseModel):
    rxcui: RxCUI
    name: str = Field(min_length=1, max_length=500)
    tty: str = Field(max_length=12)
    ingredients: list[Annotated[str, StringConstraints(min_length=1, max_length=500)]] = Field(max_length=100)
    source: Literal["search", "photo"]


def database_path() -> Path:
    default = Path(__file__).resolve().parents[1] / ".data" / "profiles.sqlite3"
    return Path(os.environ.get("PROFILES_DB_PATH", default))


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(database_path(), check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_database() -> None:
    database_path().parent.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS caretakers (
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                first_name TEXT,
                last_name TEXT,
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                recovery_code_hash BLOB
            );
            CREATE TABLE IF NOT EXISTS caretaker_id_sequence (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                last_id INTEGER NOT NULL
            );
            INSERT OR IGNORE INTO caretaker_id_sequence (singleton, last_id)
                SELECT 1, COALESCE(MAX(id), 0) FROM caretakers;
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash BLOB PRIMARY KEY,
                caretaker_id INTEGER NOT NULL REFERENCES caretakers (id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS patients (
                id INTEGER PRIMARY KEY,
                caretaker_id INTEGER NOT NULL REFERENCES caretakers (id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                first_name TEXT,
                last_name TEXT,
                foods TEXT NOT NULL DEFAULT '', drinks TEXT NOT NULL DEFAULT '',
                allergies TEXT NOT NULL DEFAULT '', habits TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS patients_by_caretaker ON patients (caretaker_id);
            CREATE TABLE IF NOT EXISTS patient_id_sequence (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                last_id INTEGER NOT NULL
            );
            INSERT OR IGNORE INTO patient_id_sequence (singleton, last_id)
                SELECT 1, COALESCE(MAX(id), 0) FROM patients;
            CREATE TABLE IF NOT EXISTS patient_medications (
                patient_id INTEGER NOT NULL REFERENCES patients (id) ON DELETE CASCADE,
                rxcui TEXT NOT NULL,
                medication TEXT NOT NULL,
                PRIMARY KEY (patient_id, rxcui)
            );
        """)
        with db:
            db.execute("BEGIN IMMEDIATE")
            for table in ("caretakers", "patients"):
                columns = {column["name"] for column in db.execute(f"PRAGMA table_info({table})")}
                for name in ("first_name", "last_name"):
                    if name not in columns:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT")
                if table == "patients" and "patient_number" in columns:
                    # Remove the temporary display number from databases that already picked it up.
                    db.execute("DROP INDEX IF EXISTS patients_by_number")
                    db.execute("ALTER TABLE patients DROP COLUMN patient_number")
                if table == "patients":
                    for name in ("foods", "drinks", "allergies", "habits"):
                        if name not in columns:
                            db.execute(f"ALTER TABLE patients ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
            columns = {column["name"] for column in db.execute("PRAGMA table_info(caretakers)")}
            if "recovery_code_hash" not in columns:
                db.execute("ALTER TABLE caretakers ADD COLUMN recovery_code_hash BLOB")
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS caretaker_recovery_codes ON caretakers (recovery_code_hash)"
            )


def get_db():
    with closing(connect()) as db:
        yield db


DB = Annotated[sqlite3.Connection, Depends(get_db)]
SessionToken = Annotated[str | None, Cookie(alias=SESSION_COOKIE)]


def password_digest(password: SecretStr, salt: bytes) -> bytes:
    value = password.get_secret_value()
    if not 8 <= len(value) <= 128:
        raise HTTPException(422, "Use a password between 8 and 128 characters.")
    return hashlib.pbkdf2_hmac("sha256", value.encode(), salt, 600_000)


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def recovery_digest(code: SecretStr) -> bytes:
    value = re.sub(r"[\s-]+", "", code.get_secret_value())
    if not re.fullmatch(r"[0-9a-fA-F]{32}", value):
        raise HTTPException(422, "Enter a valid recovery code.")
    return hashlib.sha256(bytes.fromhex(value)).digest()


def replacement_recovery_digest(code: SecretStr, previous: bytes | None) -> bytes:
    digest = recovery_digest(code)
    if previous is not None and secrets.compare_digest(digest, previous):
        raise HTTPException(409, "Generate a new recovery code that differs from the current one.")
    return digest


@contextmanager
def recovery_write(db: sqlite3.Connection):
    try:
        with db:
            yield
    except sqlite3.IntegrityError as error:
        if error.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise
        raise HTTPException(409, "That recovery code is already in use. Generate a new code.") from error


def end_session(db: sqlite3.Connection, token: str | None) -> None:
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest(token),))


def start_session(
    db: sqlite3.Connection, caretaker_id: int, password_hash: bytes,
    request: Request, response: Response, old_token: str | None,
) -> None:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    end_session(db, old_token)
    db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    inserted = db.execute(
        """INSERT INTO sessions (token_hash, caretaker_id, expires_at)
           SELECT ?, id, ? FROM caretakers WHERE id = ? AND password_hash = ?""",
        (token_digest(token), now + SESSION_SECONDS, caretaker_id, password_hash),
    )
    if not inserted.rowcount:
        raise HTTPException(401, "Log in as a caretaker to continue.")
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_SECONDS, path="/api",
        httponly=True, samesite="strict", secure=request.url.scheme == "https",
    )
    response.headers["Cache-Control"] = "no-store"


def current_caretaker(response: Response, db: DB, token: SessionToken = None) -> sqlite3.Row:
    caretaker = None
    if token:
        caretaker = db.execute(
            """SELECT caretakers.id, caretakers.username, caretakers.first_name, caretakers.last_name FROM sessions
               JOIN caretakers ON caretakers.id = sessions.caretaker_id
               WHERE token_hash = ? AND expires_at > ?""",
            (token_digest(token), int(time.time())),
        ).fetchone()
    if caretaker is None:
        raise HTTPException(401, "Log in as a caretaker to continue.")
    response.headers["Cache-Control"] = "no-store"
    return caretaker


Caretaker = Annotated[sqlite3.Row, Depends(current_caretaker)]


@router.post("/auth/register", status_code=201)
def register(
    credentials: Registration, request: Request, response: Response, db: DB, token: SessionToken = None
) -> dict:
    recovery_hash = recovery_digest(credentials.new_recovery_code)
    salt = secrets.token_bytes(16)
    digest = password_digest(credentials.password, salt)
    with recovery_write(db):
        # A stale request must never resolve to a new account after its owner deletes their account.
        (caretaker_id,) = db.execute(
            "UPDATE caretaker_id_sequence SET last_id = last_id + 1 WHERE singleton = 1 RETURNING last_id"
        ).fetchone()
        caretaker = db.execute(
            """INSERT INTO caretakers
                   (id, username, first_name, last_name, password_salt, password_hash, recovery_code_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (username) DO NOTHING RETURNING id, username, first_name, last_name""",
            (caretaker_id, credentials.username, credentials.first_name, credentials.last_name, salt, digest, recovery_hash),
        ).fetchone()
        if caretaker is None:
            raise HTTPException(409, "That username is already taken.")
        start_session(db, caretaker["id"], digest, request, response, token)
    return dict(caretaker)


@router.post("/auth/login")
def login(
    credentials: Credentials, request: Request, response: Response, db: DB, token: SessionToken = None
) -> dict:
    caretaker = db.execute("SELECT * FROM caretakers WHERE username = ?", (credentials.username,)).fetchone()
    digest = password_digest(credentials.password, caretaker["password_salt"] if caretaker else bytes(16))
    if caretaker is None or not secrets.compare_digest(digest, caretaker["password_hash"]):
        raise HTTPException(401, "Incorrect username or password.")
    with db:
        start_session(db, caretaker["id"], digest, request, response, token)
    return {field: caretaker[field] for field in ("id", "username", "first_name", "last_name")}


@router.post("/auth/logout", status_code=204)
def logout(response: Response, db: DB, token: SessionToken = None) -> None:
    with db:
        end_session(db, token)
    response.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite="strict")


@router.get("/auth/session")
def session(caretaker: Caretaker) -> dict:
    return dict(caretaker)


@router.post("/auth/reset-password", status_code=204)
def reset_password(reset: PasswordReset, db: DB) -> None:
    current_code = recovery_digest(reset.recovery_code)
    account = db.execute(
        "SELECT id, recovery_code_hash FROM caretakers WHERE username = ?", (reset.username,)
    ).fetchone()
    stored_code = account["recovery_code_hash"] if account else None
    if stored_code is None or not secrets.compare_digest(current_code, stored_code):
        raise HTTPException(403, "Incorrect username or recovery code.")

    replacement = replacement_recovery_digest(reset.new_recovery_code, stored_code)
    salt = secrets.token_bytes(16)
    digest = password_digest(reset.new_password, salt)
    with recovery_write(db):
        updated = db.execute(
            """UPDATE caretakers SET password_salt = ?, password_hash = ?, recovery_code_hash = ?
               WHERE id = ? AND recovery_code_hash = ?""",
            (salt, digest, replacement, account["id"], stored_code),
        )
        if not updated.rowcount:
            raise HTTPException(403, "Incorrect username or recovery code.")
        db.execute("DELETE FROM sessions WHERE caretaker_id = ?", (account["id"],))


@router.put("/auth/recovery-code", status_code=204)
def change_recovery_code(change: RecoveryCodeChange, db: DB, caretaker: Caretaker) -> None:
    account = db.execute(
        "SELECT password_salt, password_hash, recovery_code_hash FROM caretakers WHERE id = ?", (caretaker["id"],)
    ).fetchone()
    if account is None:
        raise HTTPException(401, "Log in as a caretaker to continue.")
    digest = password_digest(change.password, account["password_salt"])
    if not secrets.compare_digest(digest, account["password_hash"]):
        raise HTTPException(403, "Incorrect current password.")

    replacement = replacement_recovery_digest(change.new_recovery_code, account["recovery_code_hash"])
    with recovery_write(db):
        updated = db.execute(
            """UPDATE caretakers SET recovery_code_hash = ?
               WHERE id = ? AND password_hash = ? AND recovery_code_hash IS ?""",
            (replacement, caretaker["id"], digest, account["recovery_code_hash"]),
        )
        if not updated.rowcount:
            raise HTTPException(409, "Your account changed. Open profile settings and try again.")


@router.patch("/auth/account")
def change_profile(change: ProfileChange, db: DB, caretaker: Caretaker) -> dict:
    try:
        with db:
            updated = db.execute(
                """UPDATE caretakers
                   SET username = COALESCE(?, username), first_name = COALESCE(?, first_name),
                       last_name = COALESCE(?, last_name)
                   WHERE id = ? RETURNING id, username, first_name, last_name""",
                (change.username, change.first_name, change.last_name, caretaker["id"]),
            ).fetchone()
    except sqlite3.IntegrityError as error:
        raise HTTPException(409, "That username is already taken.") from error
    if updated is None:
        raise HTTPException(401, "Log in as a caretaker to continue.")
    return dict(updated)


@router.delete("/auth/account", status_code=204)
def delete_account(deletion: AccountDeletion, response: Response, db: DB, caretaker: Caretaker) -> None:
    account = db.execute(
        "SELECT password_salt, password_hash FROM caretakers WHERE id = ?", (caretaker["id"],)
    ).fetchone()
    if account is None:
        raise HTTPException(401, "Log in as a caretaker to continue.")
    digest = password_digest(deletion.password, account["password_salt"])
    if not secrets.compare_digest(digest, account["password_hash"]):
        raise HTTPException(403, "Incorrect current password.")
    with db:
        # Cascades through sessions, patients, and each patient's saved medications.
        deleted = db.execute(
            "DELETE FROM caretakers WHERE id = ? AND password_hash = ?", (caretaker["id"], digest)
        )
        if not deleted.rowcount:
            raise HTTPException(403, "Incorrect current password.")
    response.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite="strict")


def owned_patient(db: sqlite3.Connection, caretaker_id: int, patient_id: int) -> dict:
    patient = db.execute(
        "SELECT id, name, first_name, last_name FROM patients WHERE caretaker_id = ? AND id = ?", (caretaker_id, patient_id)
    ).fetchone()
    if patient is None:
        raise HTTPException(404, "Patient not found.")
    return dict(patient)


def medications_for(db: sqlite3.Connection, patient_id: int) -> list[dict]:
    rows = db.execute(
        "SELECT medication FROM patient_medications WHERE patient_id = ? ORDER BY rowid", (patient_id,)
    )
    return [json.loads(row["medication"]) for row in rows]


@router.get("/patients")
def list_patients(db: DB, caretaker: Caretaker) -> list[dict]:
    patients = db.execute(
        "SELECT id, name, first_name, last_name FROM patients WHERE caretaker_id = ? ORDER BY id",
        (caretaker["id"],),
    )
    return [dict(patient) for patient in patients]


@router.post("/patients", status_code=201)
def create_patient(profile: PatientInput, db: DB, caretaker: Caretaker) -> dict:
    name = f"{profile.first_name} {profile.last_name}"
    with db:
        # Never reuse a deleted profile's ID, even if another tab still has it open.
        (patient_id,) = db.execute(
            "UPDATE patient_id_sequence SET last_id = last_id + 1 WHERE singleton = 1 RETURNING last_id"
        ).fetchone()
        patient = db.execute(
            """INSERT INTO patients (id, caretaker_id, name, first_name, last_name)
               SELECT ?, id, ?, ?, ? FROM caretakers WHERE id = ?
               RETURNING id, name, first_name, last_name""",
            (patient_id, name, profile.first_name, profile.last_name, caretaker["id"]),
        ).fetchone()
        if patient is None:
            raise HTTPException(401, "Log in as a caretaker to continue.")
    return dict(patient)


@router.get("/patients/{patient_id}")
def get_patient(patient_id: int, db: DB, caretaker: Caretaker) -> dict:
    patient = owned_patient(db, caretaker["id"], patient_id)
    factors = db.execute("SELECT foods, drinks, allergies, habits FROM patients WHERE id = ?", (patient_id,)).fetchone()
    return {**patient, **dict(factors), "medications": medications_for(db, patient_id)}


@router.patch("/patients/{patient_id}/factors")
def edit_patient_factors(patient_id: int, factors: PatientFactors, db: DB, caretaker: Caretaker) -> dict:
    with db:
        updated = db.execute(
            "UPDATE patients SET foods=?, drinks=?, allergies=?, habits=? WHERE id=? AND caretaker_id=? RETURNING foods, drinks, allergies, habits",
            (factors.foods.strip(), factors.drinks.strip(), factors.allergies.strip(), factors.habits.strip(), patient_id, caretaker["id"]),
        ).fetchone()
    if updated is None:
        raise HTTPException(404, "Patient not found.")
    return dict(updated)


@router.patch("/patients/{patient_id}")
def edit_patient(patient_id: int, profile: PatientInput, db: DB, caretaker: Caretaker) -> dict:
    name = f"{profile.first_name} {profile.last_name}"
    with db:
        updated = db.execute(
            """UPDATE patients SET name = ?, first_name = ?, last_name = ?
               WHERE id = ? AND caretaker_id = ? RETURNING id, name, first_name, last_name""",
            (name, profile.first_name, profile.last_name, patient_id, caretaker["id"]),
        ).fetchone()
    if updated is None:
        raise HTTPException(404, "Patient not found.")
    return dict(updated)


@router.delete("/patients/{patient_id}", status_code=204)
def delete_patient(patient_id: int, db: DB, caretaker: Caretaker) -> None:
    # Foreign keys are enabled on every connection, so deleting the patient also deletes all their medications.
    with db:
        deleted = db.execute("DELETE FROM patients WHERE id = ? AND caretaker_id = ?", (patient_id, caretaker["id"]))
        if not deleted.rowcount:
            raise HTTPException(404, "Patient not found.")


@router.post("/patients/{patient_id}/medications", status_code=201)
def add_medication(patient_id: int, medication: SavedMedication, db: DB, caretaker: Caretaker) -> list[dict]:
    with db:
        # Serialize writes so concurrent requests cannot exceed the per-patient limit.
        db.execute("BEGIN IMMEDIATE")
        owned_patient(db, caretaker["id"], patient_id)
        medications = medications_for(db, patient_id)
        if any(item["rxcui"] == medication.rxcui for item in medications):
            raise HTTPException(409, "That medication is already on this patient's list.")
        if len(medications) >= MAX_MEDICATIONS:
            raise HTTPException(409, "This patient already has 10 medications.")
        db.execute(
            "INSERT INTO patient_medications (patient_id, rxcui, medication) VALUES (?, ?, ?)",
            (patient_id, medication.rxcui, medication.model_dump_json()),
        )
    return [*medications, medication.model_dump()]


@router.delete("/patients/{patient_id}/medications/{rxcui}")
def remove_medication(patient_id: int, rxcui: RxCUI, db: DB, caretaker: Caretaker) -> list[dict]:
    with db:
        db.execute("BEGIN IMMEDIATE")
        owned_patient(db, caretaker["id"], patient_id)
        db.execute("DELETE FROM patient_medications WHERE patient_id = ? AND rxcui = ?", (patient_id, rxcui))
        medications = medications_for(db, patient_id)
    return medications
