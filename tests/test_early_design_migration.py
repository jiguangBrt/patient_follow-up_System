import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def test_hardening_migration_preserves_data_and_refuses_lossy_downgrade(tmp_path):
    root = Path(__file__).resolve().parents[1]
    path = tmp_path / "hardening-migration.db"
    env = {
        **os.environ,
        "DATABASE_URL": "sqlite:///" + path.as_posix(),
        "PYTHONPATH": str(root / "src"),
        "PYTHONIOENCODING": "utf-8",
    }

    def alembic(*args, success=True):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if success:
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            assert result.returncode != 0, result.stdout + result.stderr
        return result

    alembic("upgrade", "c31f9a2e8d04")
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "INSERT INTO users (id,username,display_name,password_hash,role,is_active) "
            "VALUES (1,'doctor','虚构医生','old-hash','doctor',1)"
        )
        db.execute(
            "INSERT INTO patients (id,patient_code,display_name,responsible_doctor_id) "
            "VALUES (1,'P-OLD','虚构旧患者',1)"
        )
        db.execute(
            "INSERT INTO patient_intake_links "
            "(id,token_digest,created_by_doctor_id,patient_id,expires_at) "
            "VALUES (1,'old-link-digest',1,1,'2030-01-01')"
        )
        db.execute(
            "INSERT INTO patient_intake_submissions "
            "(id,intake_link_id,submission_digest,display_name,sex,date_of_birth,"
            "operator_relationship,status,reviewed_by_doctor_id) "
            "VALUES (1,1,'old-submission','虚构旧患者','女','1980-01','本人','approved',1)"
        )
    alembic("upgrade", "head")
    alembic("check")
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT credential_version FROM users WHERE id=1").fetchone()[0] == 0
        assert db.execute("SELECT lifecycle_status FROM patients WHERE id=1").fetchone()[0] == "incomplete"
        assert db.execute("SELECT reviewed_by_id FROM patient_intake_submissions WHERE id=1").fetchone()[0] == 1
        db.execute("UPDATE users SET credential_version=1 WHERE id=1")
    alembic("downgrade", "c31f9a2e8d04", success=False)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM patient_intake_submissions").fetchone()[0] == 1
        db.execute("UPDATE users SET credential_version=0 WHERE id=1")
    alembic("upgrade", "head")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO patient_events (patient_id,actor_id,action,details) VALUES (1,1,'archive','{}')"
        )
    alembic("downgrade", "c31f9a2e8d04", success=False)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM patient_events")
    alembic("upgrade", "head")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO patient_intake_link_events "
            "(intake_link_id,actor_id,action,token_digest) VALUES (1,1,'rotate','new-digest')"
        )
    alembic("downgrade", "c31f9a2e8d04", success=False)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM patient_intake_link_events")
    alembic("downgrade", "c31f9a2e8d04", success=False)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM patient_profile_records").fetchone()[0] == 0
        db.execute("DELETE FROM patient_profile_records")
        db.execute("UPDATE patient_intake_submissions SET date_of_birth='1980-01-01' WHERE id=1")
    alembic("downgrade", "c31f9a2e8d04")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT username FROM users WHERE id=1").fetchone()[0] == "doctor"
        assert db.execute("SELECT reviewed_by_doctor_id FROM patient_intake_submissions WHERE id=1").fetchone()[0] == 1
        user_columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
        patient_columns = {row[1] for row in db.execute("PRAGMA table_info(patients)")}
        assert "credential_version" not in user_columns
        assert "lifecycle_status" not in patient_columns
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "patient_events" not in tables
        assert "patient_intake_link_events" not in tables
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
