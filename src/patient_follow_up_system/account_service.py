import secrets

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from patient_follow_up_system.auth import hash_password
from patient_follow_up_system.models import AccountEvent, User, UserRole


def generate_username(role: UserRole) -> str:
    if role == UserRole.PATIENT:
        return str(secrets.randbelow(90_000_000) + 10_000_000)
    prefix = {UserRole.DOCTOR: "doc_", UserRole.STUDENT: "stu_"}[role]
    return prefix + secrets.token_hex(8)


def create_user_account(
    db: Session,
    *,
    actor: User | None,
    display_name: str,
    password: str,
    role: UserRole,
    mentor_doctor_id: int | None = None,
    username: str | None = None,
) -> User:
    generated = username is None
    password_hash = hash_password(password)
    for _ in range(20 if generated else 1):
        user = User(
            username=username or generate_username(role),
            display_name=display_name,
            password_hash=password_hash,
            role=role,
            mentor_doctor_id=mentor_doctor_id,
            is_active=True,
        )
        try:
            with db.begin_nested():
                db.add(user)
                db.flush()
                db.add(
                    AccountEvent(
                        actor_id=actor.id if actor else user.id,
                        target_id=user.id,
                        action="create",
                    )
                )
                db.flush()
        except IntegrityError as exc:
            if not generated:
                raise HTTPException(409, "用户名已存在，请使用其他用户名。") from exc
            continue
        return user
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="暂时无法分配登录账号，请稍后重试。",
    )


def update_user_password(
    db: Session, *, actor: User, target: User, password: str, action: str
) -> None:
    target.password_hash = hash_password(password)
    target.credential_version += 1
    db.add(AccountEvent(actor_id=actor.id, target_id=target.id, action=action))
