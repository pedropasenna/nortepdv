"""Rotas do Motor de Impostos (Seção 7)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.user import User
from app.schemas.tax import TaxCalculateRequest, TaxCompareRequest
from app.services.tax_service import TaxCalculator

router = APIRouter(prefix="/impostos", tags=["Motor de Impostos"])
calculator = TaxCalculator()


@router.post("/calcular")
@require_permission("TRIBUTACAO")
def calcular_imposto(
    payload: TaxCalculateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        if payload.regime == "MEI":
            return calculator.calcular_mei(receita_mes=payload.receita_mes, atividade=payload.atividade, ano=payload.ano)
        if payload.regime == "SIMPLES":
            return calculator.calcular_simples(
                faturamento_12m=payload.faturamento_12m,
                anexo=payload.anexo,
                receita_mes=payload.receita_mes,
            )
        if payload.regime == "PRESUMIDO":
            return calculator.calcular_presumido(receita_mes=payload.receita_mes, atividade=payload.atividade)
        if payload.regime == "REAL":
            return calculator.calcular_real(
                receita_mes=payload.receita_mes,
                despesas_dedutiveis=payload.despesas_dedutiveis,
                creditos_pis_cofins=payload.creditos_pis_cofins,
                base_compras_creditaveis=payload.base_compras_creditaveis,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Regime tributário inválido.")


@router.post("/comparar")
@require_permission("TRIBUTACAO")
def comparar_regimes(
    payload: TaxCompareRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from datetime import date
    from app.models.payroll import Employee
    from app.services.tax_intelligence_service import get_monthly_tax_apuration

    # Se folha_mensal não informada, usa salários brutos ativos da loja (base de INSS patronal)
    folha_base = payload.folha_mensal
    if folha_base is None:
        emps = db.query(Employee).filter(Employee.ativo.is_(True)).all()
        folha_base = round(sum(float(e.salario_bruto or 0.0) for e in emps), 2)

    # Se mix não informado, tenta inferir do mês corrente da loja
    pct_mono = (payload.pct_monofasico_zero / 100.0) if payload.pct_monofasico_zero is not None else 0.0
    pct_st = (payload.pct_st / 100.0) if payload.pct_st is not None else 0.0
    if payload.pct_monofasico_zero is None and payload.pct_st is None:
        try:
            hoje = date.today()
            ap = get_monthly_tax_apuration(db, ano=hoje.year, mes=hoje.month)
            rec_ap = float(ap.get("receita_bruta") or 0.0)
            if rec_ap > 0:
                seg = ap.get("segregacao_cst") or {}
                # No Simples Nacional, somente monofásico (CST 04) reduz PIS/COFINS no DAS (LC 123/2006 + SC COSIT 173/2017)
                pct_mono = min(1.0, float(seg.get("vendas_monofasicas_cst04") or 0.0) / rec_ap)
                pct_st = min(1.0, float(seg.get("vendas_icms_st") or 0.0) / rec_ap)
        except Exception:
            pass

    # Se usuário enviou apenas creditos_pis_cofins > 0 sem base_compras_creditaveis e o valor parece base de compras (> 9,25% da receita),
    # trata como base de compras para evitar zerar indevidamente PIS/COFINS no Lucro Real
    base_compras = payload.base_compras_creditaveis
    creditos_diretos = payload.creditos_pis_cofins
    if base_compras is None and creditos_diretos > 0 and payload.receita_mes > 0 and creditos_diretos > (payload.receita_mes * 0.0925):
        base_compras = creditos_diretos
        creditos_diretos = 0.0

    return calculator.comparar_regimes(
        receita_mes=payload.receita_mes,
        faturamento_12m=payload.faturamento_12m,
        anexo=payload.anexo,
        atividade=payload.atividade,
        despesas_dedutiveis=payload.despesas_dedutiveis,
        creditos_pis_cofins=creditos_diretos,
        base_compras_creditaveis=base_compras,
        folha_mensal=folha_base,
        aliquota_icms_liquida_pct=payload.aliquota_icms_liquida_pct,
        pct_monofasico_zero=pct_mono,
        pct_st=pct_st,
        ano=payload.ano,
    )
