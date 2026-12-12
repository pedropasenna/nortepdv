"""Rotas de autenticação e gestão de usuários (Seção 9)."""

from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fpdf import FPDF
from sqlalchemy.orm import Session

from app.auth import (
    ROLE_PERMISSIONS,
    authenticate_user,
    create_access_token,
    create_manager_auth_grant,
    get_current_user,
    hash_manager_card,
    hash_password,
    invalidate_manager_grants,
    mask_card_hint,
    require_permission,
    validate_manager_card_code,
    verify_password,
)
from app.config import LOGIN_LOCKOUT_MINUTES, LOGIN_MAX_ATTEMPTS
from app.database import get_db
from app.models.settings import StoreSettings
from app.models.user import User, UserRole
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    ManagerAuthorizeRequest,
    ManagerAuthorizeResponse,
    ManagerCardPdfRequest,
    ManagerCardUpdateRequest,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.services.audit_service import log_audit

router = APIRouter(prefix="/auth", tags=["Segurança & Autenticação"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    now = datetime.now()
    clean_user = payload.username.strip()
    candidate = db.query(User).filter(User.username == clean_user).first()

    if candidate is not None and candidate.locked_until:
        if candidate.locked_until > now:
            remaining = max(1, int((candidate.locked_until - now).total_seconds() // 60) + 1)
            log_audit(
                db,
                acao="LOGIN_FALHO",
                detalhes={"username": clean_user, "motivo": "Conta temporariamente bloqueada por excesso de tentativas"},
                user_id=candidate.id,
                username=candidate.username,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Muitas tentativas inválidas. Aguarde {remaining} minuto(s) ou peça ao administrador para desbloquear.",
            )
        # Lockout expirou: reinicia contador para não bloquear de novo na 1ª tentativa
        candidate.failed_login_attempts = 0
        candidate.locked_until = None

    if candidate is None or not candidate.ativo or not verify_password(payload.password, candidate.password_hash):
        motivo = "Usuário inexistente" if candidate is None else ("Conta inativa" if not candidate.ativo else "Senha incorreta")
        tentativas = 0
        bloqueado_ate = None
        if candidate is not None and candidate.ativo:
            candidate.failed_login_attempts = int(candidate.failed_login_attempts or 0) + 1
            tentativas = candidate.failed_login_attempts
            if candidate.failed_login_attempts >= LOGIN_MAX_ATTEMPTS:
                candidate.locked_until = now + timedelta(minutes=LOGIN_LOCKOUT_MINUTES)
                bloqueado_ate = candidate.locked_until.isoformat()
        log_audit(
            db,
            acao="LOGIN_FALHO",
            detalhes={
                "username": clean_user,
                "motivo": motivo,
                "tentativas": tentativas,
                "bloqueado_ate": bloqueado_ate,
            },
            user_id=candidate.id if candidate else None,
            username=clean_user,
        )
        db.commit()
        if bloqueado_ate:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Conta bloqueada por {LOGIN_LOCKOUT_MINUTES} minutos após {LOGIN_MAX_ATTEMPTS} tentativas inválidas.",
            )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuário ou senha inválidos.")

    # Login bem-sucedido: zera contador de falhas e desbloqueio
    candidate.failed_login_attempts = 0
    candidate.locked_until = None
    token = create_access_token(candidate)
    log_audit(
        db,
        acao="LOGIN",
        detalhes={"username": candidate.username, "role": candidate.role},
        user_id=candidate.id,
        username=candidate.username,
    )
    db.commit()
    return LoginResponse(
        access_token=token,
        user=UserOut.model_validate(candidate),
        permissoes=sorted(ROLE_PERMISSIONS.get(candidate.role, set())),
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
        manager_pin=payload.manager_pin,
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
    clean_username = payload.username.strip()
    if len(clean_username) < 3 or any(ch.isspace() for ch in clean_username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O usuário deve ter ao menos 3 caracteres e não pode conter espaços.",
        )
    if db.query(User).filter(User.username == clean_username).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username já cadastrado.")

    card_hash = None
    card_hint = None
    if payload.manager_card_code and payload.manager_card_code.strip():
        if payload.role not in (UserRole.GERENTE.value, UserRole.ADMIN.value):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cartão de autorização é permitido apenas para perfis GERENTE ou ADMIN.",
            )
        clean_card = validate_manager_card_code(payload.manager_card_code)
        card_hash = hash_manager_card(clean_card)
        if db.query(User).filter(User.manager_card_hash == card_hash).first():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este código de cartão já está vinculado a outro gerente.")
        card_hint = mask_card_hint(clean_card)

    user = User(
        username=clean_username,
        nome=payload.nome.strip(),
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


@router.put("/usuarios/{user_id}", response_model=UserOut)
@require_permission("GERENCIAR_USUARIOS")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Permite ao Admin editar cadastro (nome, usuário, nova senha, perfil e status) de qualquer usuário."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuário não encontrado.")

    old_username = user.username
    old_nome = user.nome
    old_role = user.role
    old_ativo = bool(user.ativo)

    campos_alterados: list[str] = []
    senha_alterada = False
    cartao_removido_por_perfil = False

    if payload.username is not None:
        new_username = payload.username.strip()
        if len(new_username) < 3 or any(ch.isspace() for ch in new_username):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="O usuário deve ter ao menos 3 caracteres e não pode conter espaços.",
            )
        if new_username != user.username:
            dup = db.query(User).filter(User.username == new_username, User.id != user.id).first()
            if dup is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este nome de usuário já está em uso.")
            user.username = new_username
            campos_alterados.append("username")

    if payload.nome is not None:
        new_nome = payload.nome.strip()
        if not new_nome:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="O nome não pode ficar vazio.")
        if new_nome != user.nome:
            user.nome = new_nome
            campos_alterados.append("nome")

    if payload.role is not None and payload.role != user.role:
        if user.role == UserRole.ADMIN.value and payload.role != UserRole.ADMIN.value:
            if user.id == current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Você não pode remover o seu próprio perfil de Administrador.",
                )
            other_admins = (
                db.query(User)
                .filter(User.role == UserRole.ADMIN.value, User.ativo.is_(True), User.id != user.id)
                .count()
            )
            if other_admins == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Não é possível alterar o perfil do único Administrador ativo do sistema.",
                )
        user.role = payload.role
        campos_alterados.append("role")
        if user.role not in (UserRole.GERENTE.value, UserRole.ADMIN.value) and (user.manager_card_hash or user.manager_pin_hash):
            user.manager_card_hash = None
            user.manager_card_hint = None
            user.manager_pin_hash = None
            cartao_removido_por_perfil = True

    if payload.ativo is not None and bool(payload.ativo) != bool(user.ativo):
        if payload.ativo is False:
            if user.id == current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Você não pode desativar a sua própria conta conectada.",
                )
            if user.role == UserRole.ADMIN.value:
                other_admins = (
                    db.query(User)
                    .filter(User.role == UserRole.ADMIN.value, User.ativo.is_(True), User.id != user.id)
                    .count()
                )
                if other_admins == 0:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Não é possível desativar o único Administrador ativo do sistema.",
                    )
        user.ativo = bool(payload.ativo)
        campos_alterados.append("ativo")

    if payload.password is not None and payload.password != "":
        if len(payload.password) < 8:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A nova senha deve ter ao menos 8 caracteres.",
            )
        user.password_hash = hash_password(payload.password)
        user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
        user.failed_login_attempts = 0
        user.locked_until = None
        senha_alterada = True
        campos_alterados.append("senha")

    if "role" in campos_alterados or ("ativo" in campos_alterados and not user.ativo) or senha_alterada:
        invalidate_manager_grants(db, user.id)
    if "role" in campos_alterados or ("ativo" in campos_alterados and not user.ativo):
        user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
    if "ativo" in campos_alterados and user.ativo:
        user.failed_login_attempts = 0
        user.locked_until = None

    if campos_alterados:
        log_audit(
            db,
            acao="ATUALIZAR_USUARIO",
            detalhes={
                "target_user_id": user.id,
                "target_username": user.username,
                "target_nome": user.nome,
                "username_anterior": old_username if old_username != user.username else None,
                "nome_anterior": old_nome if old_nome != user.nome else None,
                "role_anterior": old_role if old_role != user.role else None,
                "role_novo": user.role if old_role != user.role else None,
                "ativo_novo": user.ativo if old_ativo != user.ativo else None,
                "senha_alterada": senha_alterada,
                "cartao_removido_por_perfil": cartao_removido_por_perfil,
                "campos_alterados": campos_alterados,
            },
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
    if not payload.remover_cartao:
        if payload.gerar_automatico:
            plain_code = f"NP-{secrets.token_hex(6).upper()}"
        elif payload.card_code is not None and payload.card_code.strip():
            plain_code = validate_manager_card_code(payload.card_code)

    pin_alterado = False
    if payload.remover_pin:
        user.manager_pin_hash = None
        pin_alterado = True
    elif payload.manager_pin is not None and payload.manager_pin.strip():
        clean_pin = payload.manager_pin.strip()
        if not clean_pin.isdigit() or not (4 <= len(clean_pin) <= 6):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PIN do crachá deve conter de 4 a 6 dígitos numéricos.",
            )
        user.manager_pin_hash = hash_password(clean_pin)
        pin_alterado = True

    if plain_code and not payload.remover_cartao:
        card_hash = hash_manager_card(plain_code)
        dup = db.query(User).filter(User.manager_card_hash == card_hash, User.id != user.id).first()
        if dup is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este código de cartão já pertence a outro usuário.")
        user.manager_card_hash = card_hash
        user.manager_card_hint = mask_card_hint(plain_code)
        acao_detalhe = "CADASTRADO"
    elif pin_alterado and user.manager_card_hash and not payload.remover_cartao:
        acao_detalhe = "PIN_ATUALIZADO"
    elif pin_alterado and not user.manager_card_hash and not payload.remover_cartao:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cadastre ou gere um crachá antes de configurar o PIN.",
        )
    else:
        user.manager_card_hash = None
        user.manager_card_hint = None
        user.manager_pin_hash = None
        acao_detalhe = "REMOVIDO"

    invalidate_manager_grants(db, user.id)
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


_CODE39_MAP: dict[str, str] = {
    "0": "nnnwwnwnn", "1": "wnnwnnnnw", "2": "nnwwnnnnw", "3": "wnwwnnnnn",
    "4": "nnnwwnnnw", "5": "wnnwwnnnn", "6": "nnwwwnnnn", "7": "nnnwnnwnw",
    "8": "wnnwnnwnn", "9": "nnwwnnwnn", "A": "wnnnnwnnw", "B": "nnwnnwnnw",
    "C": "wnwnnwnnn", "D": "nnnnwwnnw", "E": "wnnnwwnnn", "F": "nnwnwwnnn",
    "G": "nnnnnwwnw", "H": "wnnnnwwnn", "I": "nnwnnwwnn", "J": "nnnnwwwnn",
    "K": "wnnnnnnww", "L": "nnwnnnnww", "M": "wnwnnnnwn", "N": "nnnnwnnww",
    "O": "wnnnwnnwn", "P": "nnwnwnnwn", "Q": "nnnnnnwww", "R": "wnnnnnwwn",
    "S": "nnwnnnwwn", "T": "nnnnwnwwn", "U": "wwnnnnnnw", "V": "nwwnnnnnw",
    "W": "wwwnnnnnn", "X": "nwnnwnnnw", "Y": "wwnnwnnnn", "Z": "nwwnwnnnn",
    "-": "nwnnnnwnw", ".": "wwnnnnwnn", " ": "nwwnnnwnn", "*": "nwnnwnwnn",
}


def _pdf_safe_text(text: str) -> str:
    """Converte texto UTF-8 para Latin-1 seguro nas fontes nativas do fpdf2."""
    raw = str(text or "")
    try:
        raw.encode("latin-1")
        return raw
    except UnicodeEncodeError:
        normalized = unicodedata.normalize("NFKD", raw)
        return normalized.encode("latin-1", errors="ignore").decode("latin-1")


def _draw_cr80_manager_badge(
    pdf: FPDF,
    *,
    x: float,
    y: float,
    store_name: str,
    user_nome: str,
    username: str,
    role_label: str,
    card_code: str,
    copy_caption: str,
) -> None:
    """Desenha um crachá vetorial no tamanho padrão CR80 (85,6 × 54,0 mm) com marcas de corte."""
    w = 85.6
    h = 54.0

    # Marcas de corte sutis externas
    pdf.set_draw_color(148, 163, 184)
    pdf.set_line_width(0.2)
    mark = 3.0
    gap = 1.2
    # Superior esquerdo
    pdf.line(x - gap - mark, y, x - gap, y)
    pdf.line(x, y - gap - mark, x, y - gap)
    # Superior direito
    pdf.line(x + w + gap, y, x + w + gap + mark, y)
    pdf.line(x + w, y - gap - mark, x + w, y - gap)
    # Inferior esquerdo
    pdf.line(x - gap - mark, y + h, x - gap, y + h)
    pdf.line(x, y + h + gap, x, y + h + gap + mark)
    # Inferior direito
    pdf.line(x + w + gap, y + h, x + w + gap + mark, y + h)
    pdf.line(x + w, y + h + gap, x + w, y + h + gap + mark)

    # Fundo branco + borda fina do cartão
    pdf.set_fill_color(255, 255, 255)
    pdf.set_draw_color(203, 213, 225)
    pdf.set_line_width(0.3)
    pdf.rect(x, y, w, h, style="DF")

    # Faixa superior esmeralda NortePDV
    header_h = 13.0
    pdf.set_fill_color(0, 59, 47)
    pdf.rect(x, y, w, header_h, style="F")

    # Ícone bússola minimalista vetorial (círculo + losango norte)
    cx = x + 6.8
    cy = y + header_h / 2.0
    pdf.set_draw_color(200, 242, 228)
    pdf.set_line_width(0.4)
    pdf.ellipse(cx - 3.3, cy - 3.3, 6.6, 6.6, style="D")
    pdf.set_fill_color(200, 242, 228)
    pdf.polygon([(cx, cy - 2.4), (cx + 1.1, cy), (cx, cy + 0.5), (cx - 1.1, cy)], style="F")
    pdf.set_fill_color(110, 231, 183)
    pdf.polygon([(cx, cy + 2.4), (cx + 0.9, cy), (cx, cy + 0.5), (cx - 0.9, cy)], style="F")

    # Título NortePDV + nome da loja no cabeçalho
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_xy(x + 12.0, y + 2.4)
    pdf.cell(44.0, 4.2, _pdf_safe_text("NortePDV"), align="L")
    pdf.set_text_color(200, 242, 228)
    pdf.set_font("Helvetica", "", 6.8)
    pdf.set_xy(x + 12.0, y + 6.9)
    pdf.cell(44.0, 3.6, _pdf_safe_text(store_name[:34]), align="L")

    # Selo do perfil à direita no cabeçalho
    pill_w = 25.5
    pill_h = 5.4
    pill_x = x + w - pill_w - 3.2
    pill_y = y + (header_h - pill_h) / 2.0
    pdf.set_fill_color(16, 185, 129)
    pdf.rect(pill_x, pill_y, pill_w, pill_h, style="F")
    pdf.set_text_color(0, 42, 33)
    pdf.set_font("Helvetica", "B", 6.5)
    pdf.set_xy(pill_x, pill_y + 0.8)
    pdf.cell(pill_w, 3.8, _pdf_safe_text(role_label), align="C")

    # Nome do gerente + @usuário
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 10.5)
    pdf.set_xy(x + 3.5, y + 15.2)
    pdf.cell(w - 7.0, 4.8, _pdf_safe_text(user_nome[:36]), align="C")

    pdf.set_text_color(71, 85, 105)
    pdf.set_font("Helvetica", "", 7.2)
    pdf.set_xy(x + 3.5, y + 19.8)
    pdf.cell(w - 7.0, 3.6, _pdf_safe_text(f"@{username}  |  Autorização de Desconto no Caixa"), align="C")

    # Código de barras Code 39 100% vetorial com quiet zones generosas
    clean = f"*{re.sub(r'[^0-9A-Z. -]', '', card_code.upper())}*"
    units = 0
    for ch in clean:
        pat = _CODE39_MAP.get(ch)
        if not pat:
            continue
        for c in pat:
            units += 2.5 if c == "w" else 1.0
        units += 1.0
    units = max(units - 1.0, 1.0)

    quiet_mm = 6.0
    avail_w = w - 2 * quiet_mm
    narrow_mm = min(0.46, avail_w / units)
    wide_mm = narrow_mm * 2.5
    barcode_w = units * narrow_mm
    bx = x + (w - barcode_w) / 2.0
    by = y + 25.0
    bh = 15.2

    pdf.set_fill_color(17, 24, 39)
    cur_x = bx
    for ch in clean:
        pat = _CODE39_MAP.get(ch)
        if not pat:
            continue
        for idx, c in enumerate(pat):
            bw = wide_mm if c == "w" else narrow_mm
            if idx % 2 == 0:
                pdf.rect(cur_x, by, bw, bh, style="F")
            cur_x += bw
        cur_x += narrow_mm

    # Código legível abaixo das barras
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Courier", "B", 9.5)
    pdf.set_xy(x + 3.5, y + 41.4)
    pdf.cell(w - 7.0, 4.4, _pdf_safe_text(card_code.upper()), align="C")

    # Rodapé de segurança do crachá
    pdf.set_draw_color(226, 232, 240)
    pdf.set_line_width(0.2)
    pdf.line(x + 4.0, y + 47.4, x + w - 4.0, y + 47.4)
    pdf.set_text_color(100, 116, 139)
    pdf.set_font("Helvetica", "", 6.2)
    pdf.set_xy(x + 3.5, y + 48.3)
    pdf.cell(w - 7.0, 3.6, _pdf_safe_text("Uso pessoal e intransferível · Libera 1 desconto por leitura no Caixa"), align="C")

    # Legenda discreta fora do corte
    pdf.set_text_color(100, 116, 139)
    pdf.set_font("Helvetica", "", 7.5)
    pdf.set_xy(x, y + h + 4.2)
    pdf.cell(w, 4.0, _pdf_safe_text(copy_caption), align="C")


@router.post("/usuarios/{user_id}/cartao-gerente/pdf")
@require_permission("GERENCIAR_USUARIOS")
def download_manager_card_pdf(
    user_id: int,
    payload: ManagerCardPdfRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Gera PDF vetorial pronto para impressão (A4 com crachá em tamanho real CR80: 85,6 × 54 mm)."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuário não encontrado.")
    if user.role not in (UserRole.GERENTE.value, UserRole.ADMIN.value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Somente usuários GERENTE ou ADMIN possuem crachá de autorização.",
        )

    clean_code = payload.card_code.strip()
    if not user.manager_card_hash or hash_manager_card(clean_code) != user.manager_card_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O código informado não corresponde ao cartão vinculado a este usuário.",
        )

    settings = db.query(StoreSettings).first()
    store_name = (settings.nome_fantasia if settings and settings.nome_fantasia else "NortePDV").strip()
    role_label = "CARTÃO ADMIN" if user.role == UserRole.ADMIN.value else "CARTÃO GERENTE"

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    pdf.add_page()

    # Cabeçalho da folha A4
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_xy(15, 16)
    pdf.cell(180, 7, _pdf_safe_text(f"NortePDV — Crachá de Autorização ({user.nome or user.username})"), align="L")

    pdf.set_text_color(71, 85, 105)
    pdf.set_font("Helvetica", "", 9.2)
    pdf.set_xy(15, 24)
    pdf.multi_cell(
        180,
        4.8,
        _pdf_safe_text(
            "Imprima esta folha em escala 100% (tamanho real) em papel grosso ou leve à gráfica para cartão PVC.\n"
            "Tamanho padrão CR80 (85,6 × 54 mm — mesmo tamanho de cartão de crédito). Código de barras Code 39 vetorial."
        ),
    )

    # 2 cópias (Principal + Reserva) centralizadas na folha A4
    card_x = (210.0 - 85.6) / 2.0
    _draw_cr80_manager_badge(
        pdf,
        x=card_x,
        y=46.0,
        store_name=store_name,
        user_nome=user.nome or user.username,
        username=user.username,
        role_label=role_label,
        card_code=clean_code,
        copy_caption="Via 1 — Crachá principal (85,6 × 54 mm · recorte nas marcas)",
    )
    _draw_cr80_manager_badge(
        pdf,
        x=card_x,
        y=124.0,
        store_name=store_name,
        user_nome=user.nome or user.username,
        username=user.username,
        role_label=role_label,
        card_code=clean_code,
        copy_caption="Via 2 — Cópia reserva para plastificar ou guardar no cofre",
    )

    # Dica de uso na parte inferior
    pdf.set_draw_color(226, 232, 240)
    pdf.line(15, 206, 195, 206)
    pdf.set_text_color(71, 85, 105)
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_xy(15, 211)
    pdf.cell(180, 5, _pdf_safe_text("Como usar no Caixa:"), align="L")
    pdf.set_font("Helvetica", "", 8.6)
    pdf.set_xy(15, 217)
    pdf.multi_cell(
        180,
        4.6,
        _pdf_safe_text(
            "1. Passe este crachá no mesmo leitor de código de barras usado nos produtos (no leitor principal ou na tela de desconto).\n"
            "2. A leitura autoriza 1 único desconto sem desconectar o operador do caixa.\n"
            "3. Caso perca o crachá, gere um novo em A Loja > Equipe & Usuários para invalidar este imediatamente."
        ),
    )

    pdf_bytes = bytes(pdf.output())
    safe_user = re.sub(r"[^a-zA-Z0-9_-]", "_", user.username or "gerente")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="cracha_{safe_user}.pdf"'},
    )
