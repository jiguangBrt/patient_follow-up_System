import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def test_profile_migration_preserves_and_backfills_approved_intake(tmp_path):
    root = Path(__file__).resolve().parents[1]
    path = tmp_path / "profile-migration.db"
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
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if success:
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            assert result.returncode != 0, result.stdout + result.stderr
        return result

    alembic("upgrade", "c31f9a2e8d04")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO users (id,username,display_name,password_hash,role,is_active) "
            "VALUES (1,'doctor','虚构医生','untouched-hash','doctor',1)"
        )
        db.execute(
            "INSERT INTO patients (id,patient_code,display_name,responsible_doctor_id) "
            "VALUES (1,'P-PROFILE','虚构患者',1)"
        )
        db.execute(
            "INSERT INTO patient_intake_links "
            "(id,token_digest,created_by_doctor_id,patient_id,expires_at) "
            "VALUES (1,'fixture-digest',1,1,'2030-01-01 00:00:00')"
        )
        db.execute(
            "INSERT INTO patient_intake_submissions "
            "(id,intake_link_id,submission_digest,display_name,sex,date_of_birth,operator_relationship,"
            "status,created_at,reviewed_by_doctor_id,reviewed_at,created_patient_id) "
            "VALUES (1,1,'submission-digest','虚构患者','女','1980-02-03','家属协助',"
            "'approved','2026-01-02 16:30:00',1,'2026-01-02 17:00:00',1)"
        )
    alembic("upgrade", "head")
    alembic("check")
    with sqlite3.connect(path) as db:
        columns = {row[1]: row[2] for row in db.execute("PRAGMA table_info(patient_intake_submissions)")}
        assert columns["date_of_birth"].upper() == "VARCHAR(10)"
        assert columns["phone"].upper() == "VARCHAR(30)"
        row = db.execute(
            "SELECT patient_id,version,recorded_on,basic,lifestyle,source,intake_submission_id,"
            "operator_relationship,status,confirmed_by_id FROM patient_profile_records"
        ).fetchone()
        assert row[:3] == (1, 1, "2026-01-03")
        assert row[5:] == ("intake", 1, "家属协助", "confirmed", 1)
        basic = json.loads(row[3])
        lifestyle = json.loads(row[4])
        assert basic["display_name"] == "虚构患者"
        assert basic["date_of_birth"] == "1980-02-03"
        assert basic["phone"] is None
        assert basic["height_cm"] is None and basic["weight_jin"] is None
        assert lifestyle["smoking"] == "未知/待确认"
        assert lifestyle["drinking"] == "未知/待确认"
        assert lifestyle["diet"] == []
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []

    alembic("downgrade", "c31f9a2e8d04", success=False)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM patient_profile_records").fetchone()[0] == 1
        db.execute("DELETE FROM patient_profile_records")
    alembic("downgrade", "c31f9a2e8d04")
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "patient_profile_records" not in tables
        columns = {row[1] for row in db.execute("PRAGMA table_info(patient_intake_submissions)")}
        assert "phone" not in columns
    alembic("upgrade", "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM patient_profile_records").fetchone()[0] == 1
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
