"""Modelos ORM de Folha de Pagamento Individual (Funcionários/Pró-Labore) e Fechamento Mensal Contábil."""

from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class EmployeeType(str, enum.Enum):
    CLT = "CLT"
    PRO_LABORE = "PRO_LABORE"


class Employee(Base):
    """Cadastro individual de funcionários CLT e sócios com pró-labore (custo real com encargos e provisões)."""

    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    nome: Mapped[str] = mapped_column(String(160), nullable=False)
    cargo: Mapped[str] = mapped_column(String(120), nullable=False, default="Operador")
    tipo: Mapped[str] = mapped_column(String(20), nullable=False, default=EmployeeType.CLT.value, index=True)
    salario_bruto: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    vale_transporte: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_admissao: Mapped[date | None] = mapped_column(Date, nullable=True)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)


class AccountingPeriodClose(Base):
    """Fechamento contábil mensal com trava contra alterações retroativas + notas/ajustes do contador no DRE."""

    __tablename__ = "accounting_period_closes"
    __table_args__ = (UniqueConstraint("ano", "mes", name="uq_accounting_close_ano_mes"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ano: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    mes: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    fechado: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    fechado_por: Mapped[str] = mapped_column(String(80), nullable=False, default="admin")
    fechado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    comentario_contador: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    ajuste_dre_valor: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ajuste_dre_descricao: Mapped[str | None] = mapped_column(String(300), nullable=True)


class AccountingPeriodHistory(Base):
    """Histórico imutável de fechamentos e reaberturas mensais contábeis."""

    __tablename__ = "accounting_period_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ano: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    mes: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    acao: Mapped[str] = mapped_column(String(20), nullable=False)  # FECHAR | REABRIR
    usuario: Mapped[str] = mapped_column(String(80), nullable=False)
    motivo: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ajuste_dre_valor: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)
