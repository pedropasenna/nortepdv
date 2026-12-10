"""Rotas de autenticação e gestão de usuários (Seção 9)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import (
    ROLE_PERMISSIONS,
    authenticate_user,
    create_access_token,
    get_current_user,
    hash_password,
    require_permission,
)
from app.database import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, LoginResponse, UserCreate, UserOut
from app.services.audit_service import log_audit

router = APIRouter(prefix="/auth", tags=["Segurança & Autenticação"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = authenticate_user(db, payload.username, payload.password)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuário ou senha inválidos.")
    token = create_access_token(user)
    log_audit(db, acao="LOGIN", detalhes={"username": user.username, "role": user.role}, user_id=user.id, username=user.username)
    db.commit()
    return LoginResponse(
        access_token=token,
        user=UserOut.model_validate(user),
        permissoes=sorted(ROLE_PERMISSIONS.get(user.role, set())),
    )


@router.get("/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)):
    return current_user


@router.get("/usuarios", response_model=list[UserOut])
@require_permission("GERENCIAR_USUARIOS")
def list_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return db.query(User).order_by(User.id.asc()).all()


@router.post("/usuarios", response_model=UserOut, status_code=status.HTTP_201_CREATED)
@require_permission("GERENCIAR_USUARIOS")
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if db.query(User).filter(User.username == payload.username).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username já cadastrado.")
    user = User(
        username=payload.username,
        nome=payload.nome,
        password_hash=hash_password(payload.password),
        role=payload.role,
        ativo=True,
    )
    db.add(user)
    db.flush()
    log_audit(
        db,
        acao="CRIAR_USUARIO",
        detalhes={"novo_usuario": user.username, "role": user.role},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(user)
    return user
