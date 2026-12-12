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

from app.config import IS_PRODUCTION, LOGIN_LOCKOUT_MINUTES, LOGIN_MAX_ATTEMPTS, SECRET_KEY, TOKEN_TTL_HOURS
from app.database import get_db
from app.models.user import ManagerAuthGrant, User, UserRole

# Controle em memória de tentativas falhas de cartão de gerente por solicitante (anti brute-force)
_CARD_FAIL_TRACKER: dict[str, list[datetime]] = {}


def _check_and_record_card_failure(db: Session, requester: User | None, *, record_failure: bool = False) -> None:
    """Verifica/registra tentativas falhas de cartão do gerente (HTTP 429 após LOGIN_MAX_ATTEMPTS)."""
    key = f"user:{requester.id}" if requester is not None else "anon"
    now = datetime.now()
    cutoff = now - timedelta(minutes=LOGIN_LOCKOUT_MINUTES)
    recent = [ts for ts in _CARD_FAIL_TRACKER.get(key, []) if ts >= cutoff]
    if len(recent) >= LOGIN_MAX_ATTEMPTS and not record_failure:
        _CARD_FAIL_TRACKER[key] = recent
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Muitas tentativas inválidas de cartão do gerente. Aguarde {LOGIN_LOCKOUT_MINUTES} minutos.",
        )
    if record_failure:
        recent.append(now)
        _CARD_FAIL_TRACKER[key] = recent
        from app.services.audit_service import log_audit

        log_audit(
            db,
            acao="LOGIN_FALHO",
            detalhes={
                "username": requester.username if requester else "desconhecido",
                "motivo": "Cartão de gerente inválido",
                "tentativas": len(recent),
            },
            user_id=requester.id if requester else None,
            username=requester.username if requester else None,
        )
        db.commit()
        if len(recent) >= LOGIN_MAX_ATTEMPTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Muitas tentativas inválidas de cartão do gerente. Aguarde {LOGIN_LOCKOUT_MINUTES} minutos.",
            )


def _clear_card_failures(requester: User | None) -> None:
    key = f"user:{requester.id}" if requester is not None else "anon"
    _CARD_FAIL_TRACKER.pop(key, None)


def invalidate_manager_grants(db: Session, manager_user_id: int) -> int:
    """Invalida todas as autorizações pontuais ainda não utilizadas emitidas por um gerente."""
    now = datetime.now()
    return (
        db.query(ManagerAuthGrant)
        .filter(
            ManagerAuthGrant.manager_user_id == manager_user_id,
            ManagerAuthGrant.usado.is_(False),
        )
        .update({"usado": True, "usado_em": now}, synchronize_session=False)
    )

# Permissões por perfil (somente ADMIN tem acesso a tudo)
ROLE_PERMISSIONS: dict[str, set[str]] = {
    UserRole.OPERADOR.value: {
        "OPERAR_CAIXA",
        "CONSULTAR_PRODUTO",
        "SUPRIMENTO",
        "CANCELAR_VENDA",
        "CANCELAR_ITEM",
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
        "EDITAR_FISCAL_PRODUTO",
        "NOTAS_FISCAIS",
        "CONSULTAR_NFE",
        "IMPORTAR_NFE",
        "CONFIG_LOJA",
        "BACKUP",
    },
    UserRole.CONTADOR.value: {
        "ACESSAR_GESTAO",
        "CONSULTAR_PRODUTO",
        "VISUALIZAR_CUSTO",
        "EDITAR_FISCAL_PRODUTO",
        "NOTAS_FISCAIS",
        "CONSULTAR_NFE",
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
        "EDITAR_FISCAL_PRODUTO",
        "NOTAS_FISCAIS",
        "CONSULTAR_NFE",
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

_WEAK_CARD_CODES = {
    "123456", "12345678", "000000", "00000000", "111111", "11111111",
    "ABCDEF", "ABCDEFGH", "GERENTE", "ADMIN123",
}


def validate_manager_card_code(card_code: str) -> str:
    """Valida que o código do crachá não é curto, trivial ou previsível."""
    clean = (card_code or "").strip()
    if len(clean) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código do crachá deve ter ao menos 8 caracteres (use 'Gerar automático' para código aleatório seguro).",
        )
    upper = clean.upper()
    alnum = upper.replace("-", "")
    if len(set(alnum)) <= 2 or alnum in _WEAK_CARD_CODES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código do crachá muito previsível ou repetitivo. Use um código aleatório forte.",
        )
    if IS_PRODUCTION and (upper.startswith("MGR-ADMIN") or upper.startswith("MGR-GERENTE") or len(clean) < 10):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Em produção, o crachá do gerente deve ter ao menos 10 caracteres aleatórios e não pode usar códigos padrão.",
        )
    return clean

# Seed inicial documentado (Seção 9)
DEFAULT_USERS: list[tuple[str, str, str, str]] = [
    ("admin", "Administrador", "admin123", UserRole.ADMIN.value),
    ("gerente", "Gerente de Loja", "gerente123", UserRole.GERENTE.value),
    ("contador", "Contador", "contador123", UserRole.CONTADOR.value),
    ("operador", "Operador de Caixa", "operador123", UserRole.OPERADOR.value),
]

# Cartões padrão iniciais para testes locais (Admin pode trocar/revogar em A Loja -> Usuários)
DEFAULT_MANAGER_CARDS: dict[str, str] = {
    "admin": "MGR-ADMIN-001",
    "gerente": "MGR-GERENTE-001",
}


def hash_manager_card(card_code: str) -> str:
    """Gera hash determinístico PBKDF2-HMAC-SHA256 do código do cartão/crachá do gerente."""
    normalized = card_code.strip()
    salt = f"nortepdv_manager_card:{SECRET_KEY}".encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", normalized.encode("utf-8"), salt, 60_000).hex()


def mask_card_hint(card_code: str) -> str:
    """Retorna dica mascarada do código do cartão (ex.: ••••-001)."""
    clean = card_code.strip()
    if len(clean) <= 4:
        return "••••"
    return f"••••{clean[-4:]}"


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
    """Cria token local assinado com HMAC-SHA256 vinculado à versão do token do usuário."""
    payload = {
        "sub": user.id,
        "username": user.username,
        "role": user.role,
        "tv": int(getattr(user, "token_version", 1) or 1),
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
    """Garante existência dos usuários padrão (admin, gerente, contador, operador) e cartões iniciais."""
    changed = False
    for username, nome, password, role in DEFAULT_USERS:
        existing = db.query(User).filter(User.username == username).first()
        default_card = DEFAULT_MANAGER_CARDS.get(username)
        if existing is None:
            db.add(
                User(
                    username=username,
                    nome=nome,
                    password_hash=hash_password(password),
                    role=role,
                    ativo=True,
                    manager_card_hash=hash_manager_card(default_card) if default_card else None,
                    manager_card_hint=mask_card_hint(default_card) if default_card else None,
                )
            )
            changed = True
    if changed:
        db.commit()


def authenticate_user(
    db: Session,
    username: str,
    password: str,
    *,
    enforce_lockout: bool = True,
) -> User | None:
    """Autentica um usuário ativo por username e senha, aplicando lockout anti força bruta."""
    clean_user = (username or "").strip()
    if not clean_user:
        return None
    user = db.query(User).filter(User.username == clean_user).first()
    now = datetime.now()
    if enforce_lockout and user is not None and user.locked_until:
        if user.locked_until > now:
            remaining = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
            from app.services.audit_service import log_audit

            log_audit(
                db,
                acao="LOGIN_FALHO",
                detalhes={"username": clean_user, "motivo": "Conta temporariamente bloqueada (força bruta)"},
                user_id=user.id,
                username=clean_user,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Muitas tentativas inválidas. Aguarde {remaining} minuto(s) ou peça ao administrador para desbloquear.",
            )
        user.failed_login_attempts = 0
        user.locked_until = None

    if user is None or not user.ativo or not verify_password(password, user.password_hash):
        if enforce_lockout:
            motivo = "Usuário inexistente" if user is None else ("Conta inativa" if not user.ativo else "Senha incorreta")
            tentativas = 0
            bloqueado_ate = None
            if user is not None and user.ativo:
                user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
                tentativas = user.failed_login_attempts
                if user.failed_login_attempts >= LOGIN_MAX_ATTEMPTS:
                    user.locked_until = now + timedelta(minutes=LOGIN_LOCKOUT_MINUTES)
                    bloqueado_ate = user.locked_until.isoformat()
            from app.services.audit_service import log_audit

            log_audit(
                db,
                acao="LOGIN_FALHO",
                detalhes={
                    "username": clean_user,
                    "motivo": motivo,
                    "tentativas": tentativas,
                    "bloqueado_ate": bloqueado_ate,
                },
                user_id=user.id if user else None,
                username=clean_user,
            )
            db.commit()
            if bloqueado_ate:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Conta bloqueada por {LOGIN_LOCKOUT_MINUTES} minutos após {LOGIN_MAX_ATTEMPTS} tentativas inválidas.",
                )
        return None

    user.failed_login_attempts = 0
    user.locked_until = None
    return user


def authenticate_manager_by_card(
    db: Session,
    card_code: str,
    *,
    requester: User | None = None,
    manager_pin: str | None = None,
) -> User | None:
    """Autentica um gerente/admin ativo pelo código escaneado do seu cartão de autorização (+ PIN se configurado)."""
    _check_and_record_card_failure(db, requester, record_failure=False)
    clean = (card_code or "").strip()
    if len(clean) < 4:
        _check_and_record_card_failure(db, requester, record_failure=True)
        return None
    card_hash = hash_manager_card(clean)
    user = (
        db.query(User)
        .filter(
            User.manager_card_hash == card_hash,
            User.ativo.is_(True),
            User.role.in_([UserRole.GERENTE.value, UserRole.ADMIN.value]),
        )
        .first()
    )
    if user is None:
        _check_and_record_card_failure(db, requester, record_failure=True)
        return None
    now = datetime.now()
    if user.locked_until:
        if user.locked_until > now:
            remaining = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Conta do gerente temporariamente bloqueada. Aguarde {remaining} minuto(s).",
            )
        # Lockout expirado: zera tentativas acumuladas
        user.failed_login_attempts = 0
        user.locked_until = None
        db.commit()
    if user.manager_pin_hash:
        clean_pin = (manager_pin or "").strip()
        if not clean_pin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="PIN do crachá obrigatório: informe o PIN numérico do gerente para confirmar.",
            )
        if not verify_password(clean_pin, user.manager_pin_hash):
            # Persiste falha e locked_until ANTES de levantar HTTP 429 em memória (evita perder lockout na 5ª tentativa)
            user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
            if user.failed_login_attempts >= LOGIN_MAX_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=LOGIN_LOCKOUT_MINUTES)
            db.commit()
            _check_and_record_card_failure(db, requester, record_failure=True)
            if user.locked_until and user.locked_until > now:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Conta do gerente temporariamente bloqueada após {LOGIN_MAX_ATTEMPTS} tentativas inválidas.",
                )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="PIN do crachá do gerente incorreto.",
            )
        if user.failed_login_attempts:
            user.failed_login_attempts = 0
            user.locked_until = None
    _clear_card_failures(requester)
    return user


def create_manager_auth_grant(
    db: Session,
    *,
    requester: User,
    permission: str = "DESCONTO_ACIMA_LIMITE",
    manager_username: str | None = None,
    manager_password: str | None = None,
    manager_card_code: str | None = None,
    manager_pin: str | None = None,
    ttl_minutes: int = 15,
) -> tuple[ManagerAuthGrant, User]:
    """Cria um token de autorização pontual de USO ÚNICO sem alterar a sessão do operador."""
    manager: User | None = None
    metodo = "SENHA"

    if manager_card_code and manager_card_code.strip():
        manager = authenticate_manager_by_card(db, manager_card_code, requester=requester, manager_pin=manager_pin)
        metodo = "CARTAO"
        if manager is None or not user_has_permission(manager, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cartão de gerente inválido, inativo ou sem permissão para autorizar.",
            )
    elif manager_username and manager_password:
        manager = authenticate_user(db, manager_username.strip(), manager_password, enforce_lockout=True)
        metodo = "SENHA"
        if manager is None or not user_has_permission(manager, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Credenciais de gerente inválidas ou sem permissão '{permission}'.",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe o cartão do gerente ou login e senha do gerente para autorizar.",
        )

    now = datetime.now()
    grant = ManagerAuthGrant(
        token=f"mgrant_{secrets.token_urlsafe(24)}",
        manager_user_id=manager.id,
        manager_username=manager.username,
        requested_by_user_id=requester.id,
        permission=permission,
        metodo=metodo,
        usado=False,
        criado_em=now,
        expira_em=now + timedelta(minutes=ttl_minutes),
    )
    db.add(grant)
    db.flush()
    return grant, manager


def consume_manager_auth_tokens(
    db: Session,
    *,
    requester: User,
    permission: str,
    tokens: list[str],
    required_count: int = 1,
) -> list[ManagerAuthGrant]:
    """Valida e consome atomicamente (uso único) tokens de autorização pontual de gerente."""
    unique_tokens = []
    seen = set()
    for t in tokens or []:
        clean = (t or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            unique_tokens.append(clean)

    if len(unique_tokens) < required_count:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Cada desconto exige autorização individual do gerente "
                f"(necessárias {required_count} autorização(ões), recebida(s) {len(unique_tokens)})."
            ),
        )

    now = datetime.now()
    grants: list[ManagerAuthGrant] = []
    for tok in unique_tokens:
        grant = db.query(ManagerAuthGrant).filter(ManagerAuthGrant.token == tok).first()
        if grant is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Autorização do gerente inválida ou inexistente.",
            )
        if grant.usado:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Esta autorização do gerente já foi utilizada. Solicite uma nova autorização para outro desconto.",
            )
        if grant.expira_em < now:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Autorização do gerente expirada. Solicite uma nova autorização.",
            )
        if grant.requested_by_user_id != requester.id or grant.permission != permission:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Autorização do gerente não pertence a esta operação/operador.",
            )
        # Revalida que o gerente autorizador segue ativo, desbloqueado e com a permissão exigida
        mgr = db.query(User).filter(User.id == grant.manager_user_id, User.ativo.is_(True)).first()
        if mgr is None or not user_has_permission(mgr, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="O gerente que emitiu esta autorização não está mais ativo ou perdeu a permissão.",
            )
        if mgr.locked_until and mgr.locked_until > now:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="A conta do gerente autorizador está temporariamente bloqueada.",
            )
        grants.append(grant)

    # Consumo atômico condicional (evita race condition TOCTOU sob requisições simultâneas)
    for grant in grants:
        updated = (
            db.query(ManagerAuthGrant)
            .filter(
                ManagerAuthGrant.id == grant.id,
                ManagerAuthGrant.usado.is_(False),
                ManagerAuthGrant.expira_em >= now,
                ManagerAuthGrant.requested_by_user_id == requester.id,
                ManagerAuthGrant.permission == permission,
            )
            .update({"usado": True, "usado_em": now}, synchronize_session=False)
        )
        if updated != 1:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Esta autorização do gerente já foi consumida em outra operação.",
            )
        grant.usado = True
        grant.usado_em = now

    return grants


def user_has_permission(user: User, permission: str) -> bool:
    """Verifica se o papel do usuário possui a permissão informada."""
    return permission in ROLE_PERMISSIONS.get(user.role, set())


def verify_permission(
    db: Session,
    user: User,
    permission: str,
    manager_username: str | None = None,
    manager_password: str | None = None,
    manager_card_code: str | None = None,
    manager_pin: str | None = None,
) -> str | None:
    """Valida permissão do usuário ou elevação pontual por credenciais ou cartão de gerente/admin.

    Retorna o username do gerente autorizador quando houve elevação, ou None se o próprio usuário já tem permissão.
    """
    if user_has_permission(user, permission):
        return None

    if manager_card_code and manager_card_code.strip():
        manager = authenticate_manager_by_card(db, manager_card_code, requester=user, manager_pin=manager_pin)
        if manager is not None and user_has_permission(manager, permission):
            return manager.username
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Cartão de gerente inválido ou sem permissão '{permission}'.",
        )

    if manager_username and manager_password:
        manager = authenticate_user(db, manager_username, manager_password, enforce_lockout=True)
        if manager is not None and user_has_permission(manager, permission):
            return manager.username
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Credenciais de gerente inválidas ou sem permissão '{permission}'.",
        )

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Permissão '{permission}' negada para perfil '{user.role}'. Informe credenciais ou cartão do gerente para autorizar.",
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
    token_tv = payload.get("tv")
    current_tv = int(getattr(user, "token_version", 1) or 1)
    if token_tv is None or int(token_tv) != current_tv:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão encerrada após alteração de senha ou perfil. Faça login novamente.",
        )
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
    user = db.query(User).filter(User.id == payload.get("sub"), User.ativo.is_(True)).first()
    if user is None:
        return None
    token_tv = payload.get("tv")
    current_tv = int(getattr(user, "token_version", 1) or 1)
    if token_tv is None or int(token_tv) != current_tv:
        return None
    return user


def _extract_manager_credentials(kwargs: dict[str, Any]) -> tuple[str | None, str | None, str | None, str | None]:
    m_user = kwargs.get("manager_username")
    m_pass = kwargs.get("manager_password")
    m_card = kwargs.get("manager_card_code")
    m_pin = kwargs.get("manager_pin")
    if (m_user and m_pass) or m_card:
        return m_user, m_pass, m_card, m_pin

    for val in kwargs.values():
        if hasattr(val, "manager_card_code") and getattr(val, "manager_card_code"):
            return None, None, getattr(val, "manager_card_code"), getattr(val, "manager_pin", None)
        if hasattr(val, "manager_username") and hasattr(val, "manager_password"):
            if val.manager_username and val.manager_password:
                return val.manager_username, val.manager_password, None, None
        elif isinstance(val, dict):
            if val.get("manager_card_code"):
                return None, None, str(val["manager_card_code"]), val.get("manager_pin")
            if val.get("manager_username") and val.get("manager_password"):
                return str(val["manager_username"]), str(val["manager_password"]), None, None
    return None, None, None, None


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
                m_user, m_pass, m_card, m_pin = _extract_manager_credentials(kwargs)
                authorized_by = verify_permission(db, current_user, permission, m_user, m_pass, m_card, m_pin)
                setattr(current_user, "_authorized_by", authorized_by)
                return await func(*args, **kwargs)

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            db: Session | None = kwargs.get("db")
            current_user: User | None = kwargs.get("current_user")
            if db is None or current_user is None:
                raise HTTPException(status_code=500, detail="Dependências de autenticação ausentes na rota.")
            m_user, m_pass, m_card, m_pin = _extract_manager_credentials(kwargs)
            authorized_by = verify_permission(db, current_user, permission, m_user, m_pass, m_card, m_pin)
            setattr(current_user, "_authorized_by", authorized_by)
            return func(*args, **kwargs)

        return sync_wrapper

    return decorator
