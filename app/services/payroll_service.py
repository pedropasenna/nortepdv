"""Serviço de Folha de Pagamento Individual (CLT + Pró-Labore com encargos/provisões)
e Fechamento Contábil Mensal com trava contra edições retroativas (Relatórios 1 e 2).
"""

from __future__ import annotations

import calendar
import calendar
from datetime import date, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.payroll import AccountingPeriodClose, AccountingPeriodHistory, Employee, EmployeeType
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.settings_service import get_or_create_store_settings
from app.services.tax_intelligence_service import is_normal_regime


def compute_employee_monthly_cost(emp: Employee, regime: str, anexo: str = "I") -> dict[str, Any]:
    """Calcula custo real mensal de cada funcionário CLT ou sócio (Pró-Labore).

    - CLT:
      * INSS Patronal (20% no Presumido/Real ou Simples Anexo IV; 0% no Simples Anexos I/II/III/V; 3% no MEI)
      * RAT (2%) + Terceiros (5,8%) no Regime Normal
      * FGTS (8%)
      * Provisão 13º (8,33% = 1/12) e Férias + 1/3 (11,11% = 4/3 / 12) + encargos sobre provisões
      * Vale-transporte (custo empresa líquido descontando até 6% do salário)
    - PRO_LABORE:
      * INSS Patronal (20% no Regime Normal ou Simples Anexo IV; 0% no Simples Anexos I-III/V)
      * INSS Retido do sócio (11%, informativo para guia DCTFWeb)
    """
    reg = (regime or "SIMPLES").strip().upper()
    anx = (anexo or "I").strip().upper().replace("ANEXO ", "")
    normal = is_normal_regime(reg)
    salario = round(max(0.0, float(emp.salario_bruto)), 2)
    vt_bruto = round(max(0.0, float(emp.vale_transporte)), 2)

    if emp.tipo == EmployeeType.PRO_LABORE.value:
        inss_patronal = round(salario * 0.20, 2) if (normal or (reg == "SIMPLES" and anx == "IV")) else 0.0
        inss_retido_socio = round(salario * 0.11, 2)
        custo_total_empresa = round(salario + inss_patronal, 2)
        return {
            "id": emp.id,
            "nome": emp.nome,
            "cargo": emp.cargo,
            "tipo": emp.tipo,
            "salario_bruto": salario,
            "vale_transporte": 0.0,
            "vale_transporte_empresa": 0.0,
            "inss_patronal": inss_patronal,
            "rat": 0.0,
            "terceiros": 0.0,
            "fgts": 0.0,
            "inss_retido_socio": inss_retido_socio,
            "provisao_13": 0.0,
            "provisao_ferias_terco": 0.0,
            "encargos_sobre_provisoes": 0.0,
            "total_encargos": inss_patronal,
            "total_provisoes": 0.0,
            "custo_real_mensal": custo_total_empresa,
            "ativo": emp.ativo,
            "data_admissao": emp.data_admissao.isoformat() if emp.data_admissao else None,
        }

    # CLT
    if reg == "MEI":
        taxa_inss_pat = 0.03
        taxa_rat = 0.0
        taxa_terc = 0.0
    elif normal or (reg == "SIMPLES" and anx == "IV"):
        taxa_inss_pat = 0.20
        taxa_rat = 0.02 if normal else 0.0
        taxa_terc = 0.058 if normal else 0.0
    else:
        taxa_inss_pat = 0.0
        taxa_rat = 0.0
        taxa_terc = 0.0

    taxa_fgts = 0.08
    taxa_encargos_folha = taxa_inss_pat + taxa_rat + taxa_terc + taxa_fgts

    inss_patronal = round(salario * taxa_inss_pat, 2)
    rat = round(salario * taxa_rat, 2)
    terceiros = round(salario * taxa_terc, 2)
    fgts = round(salario * taxa_fgts, 2)
    total_encargos = round(inss_patronal + rat + terceiros + fgts, 2)

    # Provisão mensal de 13º (8,33%) + Férias e 1/3 constitucional (11,11%) + encargos incidentes (Erro #9)
    provisao_13 = round(salario * (1.0 / 12.0), 2)
    provisao_ferias = round(salario * ((4.0 / 3.0) / 12.0), 2)
    encargos_provisoes = round((provisao_13 + provisao_ferias) * taxa_encargos_folha, 2)
    total_provisoes = round(provisao_13 + provisao_ferias + encargos_provisoes, 2)

    # Vale-transporte: empresa paga o que exceder 6% do salário bruto
    desconto_vt_func = round(salario * 0.06, 2)
    vt_empresa = round(max(0.0, vt_bruto - desconto_vt_func), 2) if vt_bruto > 0 else 0.0

    custo_real_mensal = round(salario + total_encargos + total_provisoes + vt_empresa, 2)

    return {
        "id": emp.id,
        "nome": emp.nome,
        "cargo": emp.cargo,
        "tipo": emp.tipo,
        "salario_bruto": salario,
        "vale_transporte": vt_bruto,
        "vale_transporte_empresa": vt_empresa,
        "inss_patronal": inss_patronal,
        "rat": rat,
        "terceiros": terceiros,
        "fgts": fgts,
        "inss_retido_socio": 0.0,
        "provisao_13": provisao_13,
        "provisao_ferias_terco": provisao_ferias,
        "encargos_sobre_provisoes": encargos_provisoes,
        "total_encargos": total_encargos,
        "total_provisoes": total_provisoes,
        "custo_real_mensal": custo_real_mensal,
        "ativo": emp.ativo,
        "data_admissao": emp.data_admissao.isoformat() if emp.data_admissao else None,
    }


def get_payroll_summary(
    db: Session,
    include_inactive: bool = False,
    *,
    competencia_ano: int | None = None,
    competencia_mes: int | None = None,
) -> dict[str, Any]:
    """Resumo completo da folha (funcionários um a um, pró-labore, encargos, provisões férias/13º e alertas)."""
    st = get_or_create_store_settings(db)
    query = db.query(Employee).order_by(Employee.ativo.desc(), Employee.tipo.asc(), Employee.nome.asc())
    if not include_inactive:
        query = query.filter(Employee.ativo.is_(True))
    rows = query.all()
    if competencia_ano is not None and competencia_mes is not None:
        fim_comp = date(competencia_ano, competencia_mes, calendar.monthrange(competencia_ano, competencia_mes)[1])
        rows = [e for e in rows if e.data_admissao is None or e.data_admissao <= fim_comp]

    itens = [compute_employee_monthly_cost(e, st.regime_tributario, st.anexo_padrao) for e in rows]
    ativos = [it for it in itens if it["ativo"]]

    clt_ativos = [it for it in ativos if it["tipo"] == EmployeeType.CLT.value]
    socios_ativos = [it for it in ativos if it["tipo"] == EmployeeType.PRO_LABORE.value]

    total_salarios_clt = round(sum(it["salario_bruto"] for it in clt_ativos), 2)
    total_pro_labore = round(sum(it["salario_bruto"] for it in socios_ativos), 2)
    total_encargos = round(sum(it["total_encargos"] for it in ativos), 2)
    total_provisoes = round(sum(it["total_provisoes"] for it in ativos), 2)
    total_vt = round(sum(it["vale_transporte_empresa"] for it in ativos), 2)
    total_inss_retido = round(sum(it["inss_retido_socio"] for it in ativos), 2)
    custo_total_folha = round(sum(it["custo_real_mensal"] for it in ativos), 2)

    alertas: list[dict[str, str]] = []
    regime = (st.regime_tributario or "SIMPLES").strip().upper()
    if regime == "MEI" and len(clt_ativos) > 1:
        alertas.append({
            "nivel": "CRITICO",
            "titulo": "Limite de funcionários do MEI excedido",
            "mensagem": f"MEI permite no máximo 1 empregado CLT. Há {len(clt_ativos)} ativos cadastrados.",
        })
    if regime != "MEI" and total_pro_labore <= 0:
        alertas.append({
            "nivel": "ATENCAO",
            "titulo": "Pró-labore dos sócios está zerado (R$ 0,00)",
            "mensagem": "Sócio administrador atuante deve retirar pró-labore (ao menos 1 salário mínimo) com recolhimento de INSS (11% retido + 20% patronal no Regime Normal).",
        })

    return {
        "regime": st.regime_tributario,
        "anexo": st.anexo_padrao,
        "qtd_clt_ativos": len(clt_ativos),
        "qtd_socios_ativos": len(socios_ativos),
        "total_salarios_clt": total_salarios_clt,
        "total_pro_labore": total_pro_labore,
        "total_encargos": total_encargos,
        "total_provisoes_ferias_13": total_provisoes,
        "total_vale_transporte": total_vt,
        "total_inss_retido_socios": total_inss_retido,
        "custo_total_folha": custo_total_folha,
        "custo_total_empresa": custo_total_folha,
        "alertas": alertas,
        "funcionarios": itens,
    }


def is_period_closed(db: Session, target_date: date | datetime) -> AccountingPeriodClose | None:
    """Verifica se a competência (ano/mês) está fechada/travada pelo contador."""
    d = target_date.date() if isinstance(target_date, datetime) else target_date
    return (
        db.query(AccountingPeriodClose)
        .filter(
            AccountingPeriodClose.ano == d.year,
            AccountingPeriodClose.mes == d.month,
            AccountingPeriodClose.fechado.is_(True),
        )
        .first()
    )


def assert_period_open(db: Session, target_date: date | datetime, operacao: str = "lançamento") -> None:
    """Lança HTTP 423 Locked se o mês contábil já estiver fechado pelo contador."""
    closed = is_period_closed(db, target_date)
    if closed is not None:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=(
                f"Competência {closed.mes:02d}/{closed.ano} está FECHADA pelo contador "
                f"({closed.fechado_por}). Reabra o mês na Área do Contador para alterar {operacao}."
            ),
        )


def close_or_update_accounting_period(
    db: Session,
    *,
    ano: int,
    mes: int,
    fechado: bool,
    comentario_contador: str | None = None,
    ajuste_dre_valor: float | None = None,
    ajuste_dre_descricao: str | None = None,
    user: User,
) -> dict[str, Any]:
    """Fecha/reabre competência mensal com trava e registra comentário/ajuste contábil no DRE."""
    if mes < 1 or mes > 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Mês deve estar entre 1 e 12.")

    hoje = date.today()
    if fechado and (ano, mes) >= (hoje.year, hoje.month):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Não é possível fechar a competência {mes:02d}/{ano} antes do encerramento do mês "
                f"(hoje é {hoje.strftime('%d/%m/%Y')}). Fechar o mês corrente bloquearia as vendas da loja."
            ),
        )

    rec = (
        db.query(AccountingPeriodClose)
        .filter(AccountingPeriodClose.ano == ano, AccountingPeriodClose.mes == mes)
        .first()
    )
    if rec is None:
        rec = AccountingPeriodClose(
            ano=ano,
            mes=mes,
            fechado=fechado,
            fechado_por=user.username,
            fechado_em=datetime.now(),
            comentario_contador=comentario_contador.strip() if comentario_contador else None,
            ajuste_dre_valor=round(float(ajuste_dre_valor or 0.0), 2),
            ajuste_dre_descricao=ajuste_dre_descricao.strip() if ajuste_dre_descricao else None,
        )
        db.add(rec)
    else:
        rec.fechado = fechado
        if fechado:
            rec.fechado_por = user.username
            rec.fechado_em = datetime.now()
        if comentario_contador is not None:
            rec.comentario_contador = comentario_contador.strip() or None
        if ajuste_dre_valor is not None:
            rec.ajuste_dre_valor = round(float(ajuste_dre_valor), 2)
        if ajuste_dre_descricao is not None:
            rec.ajuste_dre_descricao = ajuste_dre_descricao.strip() or None

    db.add(
        AccountingPeriodHistory(
            ano=ano,
            mes=mes,
            acao="FECHAR" if fechado else "REABRIR",
            usuario=user.username,
            motivo=(comentario_contador or ajuste_dre_descricao or ("Fechamento mensal contábil" if fechado else "Reabertura de competência")).strip(),
            ajuste_dre_valor=rec.ajuste_dre_valor,
            data=datetime.now(),
        )
    )

    log_audit(
        db,
        acao="FECHAMENTO_CONTABIL_MES" if fechado else "REABERTURA_CONTABIL_MES",
        detalhes={
            "ano": ano,
            "mes": mes,
            "fechado": fechado,
            "comentario_contador": rec.comentario_contador,
            "ajuste_dre_valor": rec.ajuste_dre_valor,
            "ajuste_dre_descricao": rec.ajuste_dre_descricao,
        },
        user_id=user.id,
        username=user.username,
    )
    db.commit()
    db.refresh(rec)
    return serialize_period_close(rec, ano=ano, mes=mes, db=db)


def serialize_period_close(
    rec: AccountingPeriodClose | None,
    ano: int | None = None,
    mes: int | None = None,
    db: Session | None = None,
) -> dict[str, Any]:
    hist_list: list[dict[str, Any]] = []
    target_ano = rec.ano if rec else ano
    target_mes = rec.mes if rec else mes
    if db is not None and target_ano is not None and target_mes is not None:
        h_rows = (
            db.query(AccountingPeriodHistory)
            .filter(AccountingPeriodHistory.ano == target_ano, AccountingPeriodHistory.mes == target_mes)
            .order_by(AccountingPeriodHistory.data.desc(), AccountingPeriodHistory.id.desc())
            .all()
        )
        hist_list = [
            {
                "id": h.id,
                "acao": h.acao,
                "usuario": h.usuario,
                "motivo": h.motivo,
                "ajuste_dre_valor": h.ajuste_dre_valor,
                "data": h.data.isoformat(),
            }
            for h in h_rows
        ]
    if rec is None:
        return {
            "ano": ano,
            "mes": mes,
            "fechado": False,
            "fechado_por": None,
            "fechado_em": None,
            "ultimo_evento": hist_list[0] if hist_list else None,
            "historico": hist_list,
            "comentario_contador": None,
            "ajuste_dre_valor": 0.0,
            "ajuste_dre_descricao": None,
        }
    return {
        "id": rec.id,
        "ano": rec.ano,
        "mes": rec.mes,
        "fechado": rec.fechado,
        "fechado_por": rec.fechado_por if rec.fechado else None,
        "fechado_em": rec.fechado_em.isoformat() if (rec.fechado and rec.fechado_em) else None,
        "ultimo_evento": hist_list[0] if hist_list else None,
        "historico": hist_list,
        "comentario_contador": rec.comentario_contador,
        "ajuste_dre_valor": round(rec.ajuste_dre_valor, 2),
        "ajuste_dre_descricao": rec.ajuste_dre_descricao,
    }
