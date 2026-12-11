"""Rotas de autenticação e gestão de usuários (Seção 9)."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import (
    ROLE_PERMISSIONS,
    authenticate_user,
    create_access_token,
    create_manager_auth_grant,
    get_current_user,
    hash_manager_card,
    hash_password,
    mask_card_hint,
    require_permission,
)
from app.database import get_db
from app.models.user import User, UserRole
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    ManagerAuthorizeRequest,
    ManagerAuthorizeResponse,
    ManagerCardUpdateRequest,
    UserCreate,
    UserOut,
)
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


@router.post("/autorizar-gerente", response_model=ManagerAuthorizeResponse)
def post_autorizar_gerente(
    payload: ManagerAuthorizeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Autoriza uma única operação (ex.: desconto) por login+senha ou cartão do gerente sem trocar a conta logada."""
    grant, manager = create_manager_auth_grant(
        db,
        requester=current_user,
        permission=payload.permission,
        manager_username=payload.manager_username,
        manager_password=payload.manager_password,
        manager_card_code=payload.manager_card_code,
    )
    db.commit()
    return ManagerAuthorizeResponse(
        auth_token=grant.token,
        manager_username=manager.username,
        manager_nome=manager.nome or manager.username,
        metodo=grant.metodo,  # type: ignore[arg-type]
        uso_unico=True,
        expira_em=grant.expira_em,
    )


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

    card_hash = None
    card_hint = None
    if payload.manager_card_code and payload.manager_card_code.strip():
        if payload.role not in (UserRole.GERENTE.value, UserRole.ADMIN.value):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cartão de autorização é permitido apenas para perfis GERENTE ou ADMIN.",
            )
        clean_card = payload.manager_card_code.strip()
        if len(clean_card) < 4:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Código do cartão deve ter ao menos 4 caracteres.")
        card_hash = hash_manager_card(clean_card)
        if db.query(User).filter(User.manager_card_hash == card_hash).first():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este código de cartão já está vinculado a outro gerente.")
        card_hint = mask_card_hint(clean_card)

    user = User(
        username=payload.username,
        nome=payload.nome,
        password_hash=hash_password(payload.password),
        role=payload.role,
        ativo=True,
        manager_card_hash=card_hash,
        manager_card_hint=card_hint,
    )
    db.add(user)
    db.flush()
    log_audit(
        db,
        acao="CRIAR_USUARIO",
        detalhes={"novo_usuario": user.username, "role": user.role, "cartao_cadastrado": bool(card_hash)},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(user)
    return user


@router.put("/usuarios/{user_id}/cartao-gerente")
@require_permission("GERENCIAR_USUARIOS")
def update_user_manager_card(
    user_id: int,
    payload: ManagerCardUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cadastra, gera ou remove o cartão/crachá de autorização de um Gerente ou Admin."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuário não encontrado.")
    if user.role not in (UserRole.GERENTE.value, UserRole.ADMIN.value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Somente usuários com perfil GERENTE ou ADMIN podem possuir cartão de autorização.",
        )

    plain_code: str | None = None
    if payload.gerar_automatico:
        plain_code = f"MGR-{user.id:02d}-{secrets.token_hex(4).upper()}"
    elif payload.card_code is not None and payload.card_code.strip():
        plain_code = payload.card_code.strip()
        if len(plain_code) < 4:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Código do cartão deve ter ao menos 4 caracteres.")

    if plain_code:
        card_hash = hash_manager_card(plain_code)
        dup = db.query(User).filter(User.manager_card_hash == card_hash, User.id != user.id).first()
        if dup is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este código de cartão já pertence a outro usuário.")
        user.manager_card_hash = card_hash
        user.manager_card_hint = mask_card_hint(plain_code)
        acao_detalhe = "CADASTRADO"
    else:
        user.manager_card_hash = None
        user.manager_card_hint = None
        acao_detalhe = "REMOVIDO"

    log_audit(
        db,
        acao="ATUALIZAR_CARTAO_GERENTE",
        detalhes={
            "target_username": user.username,
            "target_nome": user.nome or user.username,
            "operacao": acao_detalhe,
            "card_hint": user.manager_card_hint,
        },
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(user)
    return {
        "user": UserOut.model_validate(user),
        "codigo_gerado": plain_code,
        "operacao": acao_detalhe,
    }
