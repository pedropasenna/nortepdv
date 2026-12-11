"""Autenticação local, RBAC e decorador @require_permission com autorização de gerente (Seção 9)."""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import inspect
import json
import secrets
from datetime import datetime, timedelta
from typing import Any, Callable

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.config import SECRET_KEY, TOKEN_TTL_HOURS
from app.database import get_db
from app.models.user import User, UserRole

# Permissões por perfil (somente ADMIN tem acesso a tudo)
ROLE_PERMISSIONS: dict[str, set[str]] = {
    UserRole.OPERADOR.value: {
        "OPERAR_CAIXA",
        "CONSULTAR_PRODUTO",
        "SUPRIMENTO",
    },
    UserRole.GERENTE.value: {
        "ACESSAR_GESTAO",
        "GESTAO_OPERACAO",
        "OPERAR_CAIXA",
        "CONSULTAR_PRODUTO",
        "SUPRIMENTO",
        "CANCELAR_VENDA",
        "CANCELAR_ITEM",
        "DESCONTO_ACIMA_LIMITE",
        "SANGRIA",
        "AJUSTE_ESTOQUE",
        "VISUALIZAR_CUSTO",
        "DESCARTE_LOTE",
        "GERENCIAR_PRODUTOS",
        "NOTAS_FISCAIS",
        "IMPORTAR_NFE",
        "CONFIG_LOJA",
        "AUDITORIA",
        "BACKUP",
    },
    UserRole.CONTADOR.value: {
        "ACESSAR_GESTAO",
        "CONSULTAR_PRODUTO",
        "VISUALIZAR_CUSTO",
        "NOTAS_FISCAIS",
        "IMPORTAR_NFE",
        "FINANCEIRO",
        "TRIBUTACAO",
        "CONTADOR",
        "EMPRESA_FISCAL",
    },
    UserRole.ADMIN.value: {
        "ACESSAR_GESTAO",
        "GESTAO_OPERACAO",
        "OPERAR_CAIXA",
        "CONSULTAR_PRODUTO",
        "SUPRIMENTO",
        "CANCELAR_VENDA",
        "CANCELAR_ITEM",
        "DESCONTO_ACIMA_LIMITE",
        "SANGRIA",
        "AJUSTE_ESTOQUE",
        "VISUALIZAR_CUSTO",
        "DESCARTE_LOTE",
        "GERENCIAR_PRODUTOS",
        "NOTAS_FISCAIS",
        "IMPORTAR_NFE",
        "FINANCEIRO",
        "TRIBUTACAO",
        "CONTADOR",
        "EMPRESA_FISCAL",
        "CONFIG_LOJA",
        "AUDITORIA",
        "BACKUP",
        "GERENCIAR_USUARIOS",
    },
}

# Seed inicial documentado (Seção 9)
DEFAULT_USERS: list[tuple[str, str, str, str]] = [
    ("admin", "Administrador", "admin123", UserRole.ADMIN.value),
    ("gerente", "Gerente de Loja", "gerente123", UserRole.GERENTE.value),
    ("contador", "Contador", "contador123", UserRole.CONTADOR.value),
    ("operador", "Operador de Caixa", "operador123", UserRole.OPERADOR.value),
]


def hash_password(password: str, salt: str | None = None) -> str:
    """Gera hash PBKDF2-SHA256 com salt aleatório."""
    used_salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), used_salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${used_salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Valida senha em tempo constante."""
    try:
        algo, salt, digest = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        candidate = hash_password(password, salt=salt).split("$", 2)[2]
        return hmac.compare_digest(candidate, digest)
    except ValueError:
        return False


def create_access_token(user: User) -> str:
    """Cria token local assinado com HMAC-SHA256."""
    payload = {
        "sub": user.id,
        "username": user.username,
        "role": user.role,
        "exp": int((datetime.now() + timedelta(hours=TOKEN_TTL_HOURS)).timestamp()),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(SECRET_KEY.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def decode_access_token(token: str) -> dict[str, Any]:
    """Decodifica e valida assinatura e expiração do token local."""
    try:
        b64, sig = token.split(".", 1)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token inválido") from exc

    expected = hmac.new(SECRET_KEY.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Assinatura de token inválida")

    try:
        payload = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Payload de token corrompido") from exc

    if int(payload.get("exp", 0)) < int(datetime.now().timestamp()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expirado")
    return payload


def seed_default_users(db: Session) -> None:
    """Garante existência dos usuários padrão (admin, gerente, operador)."""
    created = False
    for username, nome, password, role in DEFAULT_USERS:
        existing = db.query(User).filter(User.username == username).first()
        if existing is None:
            db.add(
                User(
                    username=username,
                    nome=nome,
                    password_hash=hash_password(password),
                    role=role,
                    ativo=True,
                )
            )
            created = True
    if created:
        db.commit()


def authenticate_user(db: Session, username: str, password: str) -> User | None:
    """Autentica um usuário ativo por username e senha."""
    user = db.query(User).filter(User.username == username, User.ativo.is_(True)).first()
    if user is None or not verify_password(password, user.password_hash):
        return None
    return user


def user_has_permission(user: User, permission: str) -> bool:
    """Verifica se o papel do usuário possui a permissão informada."""
    return permission in ROLE_PERMISSIONS.get(user.role, set())


def verify_permission(
    db: Session,
    user: User,
    permission: str,
    manager_username: str | None = None,
    manager_password: str | None = None,
) -> str | None:
    """Valida permissão do usuário ou elevação pontual por credenciais de gerente/admin.

    Retorna o username do gerente autorizador quando houve elevação, ou None se o próprio usuário já tem permissão.
    """
    if user_has_permission(user, permission):
        return None

    if manager_username and manager_password:
        manager = authenticate_user(db, manager_username, manager_password)
        if manager is not None and user_has_permission(manager, permission):
            return manager.username
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Credenciais de gerente inválidas ou sem permissão '{permission}'.",
        )

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Permissão '{permission}' negada para perfil '{user.role}'. Informe credenciais de gerente para autorizar.",
    )


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Obtém o usuário autenticado via header Authorization: Bearer <token>."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticação obrigatória. Envie Authorization: Bearer <token>.",
        )
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    user = db.query(User).filter(User.id == payload.get("sub"), User.ativo.is_(True)).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuário inativo ou inexistente.")
    return user


def get_optional_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User | None:
    """Obtém usuário autenticado se token foi enviado; caso contrário retorna None."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    return db.query(User).filter(User.id == payload.get("sub"), User.ativo.is_(True)).first()


def _extract_manager_credentials(kwargs: dict[str, Any]) -> tuple[str | None, str | None]:
    m_user = kwargs.get("manager_username")
    m_pass = kwargs.get("manager_password")
    if m_user and m_pass:
        return m_user, m_pass

    for val in kwargs.values():
        if hasattr(val, "manager_username") and hasattr(val, "manager_password"):
            if val.manager_username and val.manager_password:
                return val.manager_username, val.manager_password
        elif isinstance(val, dict) and val.get("manager_username") and val.get("manager_password"):
            return str(val["manager_username"]), str(val["manager_password"])
    return None, None


def require_any_permission(*permissions: str) -> Callable:
    """Decorador que exige ao menos uma das permissões listadas."""

    def decorator(func: Callable) -> Callable:
        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                current_user: User | None = kwargs.get("current_user")
                if current_user is None:
                    raise HTTPException(status_code=500, detail="Dependências de autenticação ausentes na rota.")
                if not any(user_has_permission(current_user, p) for p in permissions):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Acesso negado para o perfil '{current_user.role}'.",
                    )
                return await func(*args, **kwargs)

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            current_user: User | None = kwargs.get("current_user")
            if current_user is None:
                raise HTTPException(status_code=500, detail="Dependências de autenticação ausentes na rota.")
            if not any(user_has_permission(current_user, p) for p in permissions):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Acesso negado para o perfil '{current_user.role}'.",
                )
            return func(*args, **kwargs)

        return sync_wrapper

    return decorator


def require_permission(permission: str) -> Callable:
    """Decorador que valida permissão do usuário atual ou credenciais de gerente no payload/kwargs."""

    def decorator(func: Callable) -> Callable:
        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                db: Session | None = kwargs.get("db")
                current_user: User | None = kwargs.get("current_user")
                if db is None or current_user is None:
                    raise HTTPException(status_code=500, detail="Dependências de autenticação ausentes na rota.")
                m_user, m_pass = _extract_manager_credentials(kwargs)
                authorized_by = verify_permission(db, current_user, permission, m_user, m_pass)
                setattr(current_user, "_authorized_by", authorized_by)
                return await func(*args, **kwargs)

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            db: Session | None = kwargs.get("db")
            current_user: User | None = kwargs.get("current_user")
            if db is None or current_user is None:
                raise HTTPException(status_code=500, detail="Dependências de autenticação ausentes na rota.")
            m_user, m_pass = _extract_manager_credentials(kwargs)
            authorized_by = verify_permission(db, current_user, permission, m_user, m_pass)
            setattr(current_user, "_authorized_by", authorized_by)
            return func(*args, **kwargs)

        return sync_wrapper

    return decorator
