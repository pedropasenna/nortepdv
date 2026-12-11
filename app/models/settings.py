"""Modelos ORM de Configurações da Loja, Empresa/Fiscal e Grupos Fiscais (Tributação)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.config import (
    EMPRESA_ANEXO_PADRAO,
    EMPRESA_CNPJ,
    EMPRESA_ENDERECO,
    EMPRESA_NOME,
    EMPRESA_REGIME_PADRAO,
    FOCUS_NFE_ENV,
)
from app.database import Base


class StoreSettings(Base):
    """Configuração persistida da loja e parâmetros fiscais/operacionais (registro único id=1)."""

    __tablename__ = "store_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    nome_fantasia: Mapped[str] = mapped_column(String(200), nullable=False, default="NortePDV Mercado")
    razao_social: Mapped[str] = mapped_column(String(200), nullable=False, default=EMPRESA_NOME)
    cnpj: Mapped[str] = mapped_column(String(20), nullable=False, default=EMPRESA_CNPJ)
    inscricao_estadual: Mapped[str | None] = mapped_column(String(30), nullable=True)
    endereco: Mapped[str] = mapped_column(String(255), nullable=False, default=EMPRESA_ENDERECO)
    cidade_uf: Mapped[str] = mapped_column(String(100), nullable=False, default="São Paulo/SP")
    uf: Mapped[str] = mapped_column(String(2), nullable=False, default="SP")
    telefone: Mapped[str] = mapped_column(String(40), nullable=False, default="(11) 90000-0000")

    # Fiscal & Tributário
    regime_tributario: Mapped[str] = mapped_column(String(30), nullable=False, default=EMPRESA_REGIME_PADRAO)
    anexo_padrao: Mapped[str] = mapped_column(String(10), nullable=False, default=EMPRESA_ANEXO_PADRAO)
    focus_ambiente: Mapped[str] = mapped_column(String(20), nullable=False, default=FOCUS_NFE_ENV)
    serie_nfce: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    serie_nfe: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    faturamento_anterior_12m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    certificado_tipo: Mapped[str] = mapped_column(String(20), nullable=False, default="SIMULADOR")
    certificado_validade: Mapped[str | None] = mapped_column(String(30), nullable=True)

    # Regras operacionais da loja
    margem_padrao_pct: Mapped[float] = mapped_column(Float, nullable=False, default=35.0)
    dias_aviso_validade: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    juros_fiado_mensal_pct: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    prazo_fiado_padrao_dias: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    emitir_nfce_ao_cobrar: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    imprimir_automatico: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now, onupdate=datetime.now
    )


class FiscalGroup(Base):
    """Grupo fiscal reutilizável atribuído a produtos (CSOSN/CST, ST, PIS/COFINS Monofásico)."""

    __tablename__ = "fiscal_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    nome: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    descricao: Mapped[str | None] = mapped_column(String(400), nullable=True)
    ramo: Mapped[str] = mapped_column(String(60), nullable=False, default="Geral")
    csosn_cst: Mapped[str] = mapped_column(String(10), nullable=False, default="102")
    cfop_padrao: Mapped[str] = mapped_column(String(10), nullable=False, default="5102")
    pis_cofins_cst: Mapped[str] = mapped_column(String(10), nullable=False, default="49")
    st_recolhida: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    monofasico: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    aliquota_zero_pis_cofins: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    aliquota_icms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    reducao_base_icms_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    regime_alvo: Mapped[str] = mapped_column(String(30), nullable=False, default="SIMPLES")
    ibs_cbs_beneficio: Mapped[str] = mapped_column(String(40), nullable=False, default="PADRAO")
    conferido_contador: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    padrao: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
