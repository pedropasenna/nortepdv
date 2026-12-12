"""Validadores oficiais brasileiros: CPF, CNPJ, NCM e CEST."""

from __future__ import annotations

import re


def only_digits(value: str | None) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def is_valid_cpf(cpf: str | None) -> bool:
    """Valida CPF com dígitos verificadores reais (módulo 11)."""
    digits = only_digits(cpf)
    if len(digits) != 11 or digits == digits[0] * 11:
        return False
    # 1º dígito
    soma1 = sum(int(digits[i]) * (10 - i) for i in range(9))
    d1 = (soma1 * 10) % 11
    d1 = 0 if d1 == 10 else d1
    if d1 != int(digits[9]):
        return False
    # 2º dígito
    soma2 = sum(int(digits[i]) * (11 - i) for i in range(10))
    d2 = (soma2 * 10) % 11
    d2 = 0 if d2 == 10 else d2
    return d2 == int(digits[10])


def is_valid_cnpj(cnpj: str | None) -> bool:
    """Valida CNPJ com dígitos verificadores reais (módulo 11)."""
    digits = only_digits(cnpj)
    if len(digits) != 14 or digits == digits[0] * 14:
        return False
    weights1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma1 = sum(int(digits[i]) * weights1[i] for i in range(12))
    r1 = soma1 % 11
    d1 = 0 if r1 < 2 else 11 - r1
    if d1 != int(digits[12]):
        return False
    weights2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma2 = sum(int(digits[i]) * weights2[i] for i in range(13))
    r2 = soma2 % 11
    d2 = 0 if r2 < 2 else 11 - r2
    return d2 == int(digits[13])


def is_valid_cpf_or_cnpj(doc: str | None) -> bool:
    digits = only_digits(doc)
    if len(digits) == 11:
        return is_valid_cpf(digits)
    if len(digits) == 14:
        return is_valid_cnpj(digits)
    return False


def format_cpf_cnpj(doc: str | None) -> str | None:
    digits = only_digits(doc)
    if not digits:
        return None
    if len(digits) == 11:
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
    if len(digits) == 14:
        return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"
    return doc.strip() if doc else None


def is_valid_ncm(ncm: str | None) -> bool:
    """Valida NCM: exatamente 8 dígitos numéricos, capítulo válido (01 a 97, exceto 77 reservado) e não repetitivo."""
    raw = (ncm or "").strip()
    if not raw:
        return False
    # Rejeita caracteres alfabéticos (ex.: "abc")
    if re.search(r"[A-Za-z]", raw):
        return False
    digits = only_digits(raw)
    if len(digits) != 8:
        return False
    if digits == "00000000" or digits == digits[0] * 8:
        return False
    cap = int(digits[:2])
    if cap < 1 or cap > 97 or cap == 77:
        return False
    return True


def is_valid_cest(cest: str | None) -> bool:
    raw = (cest or "").strip()
    if not raw:
        return False
    if re.search(r"[A-Za-z]", raw):
        return False
    digits = only_digits(raw)
    return len(digits) == 7 and digits != "0000000"


def reject_null_for_not_null_columns(model_cls, updates: dict) -> None:
    """Rejeita com HTTP 422 qualquer coluna NOT NULL enviada explicitamente como None em rotas PUT."""
    from fastapi import HTTPException

    for col in model_cls.__table__.columns:
        if not col.nullable and not col.primary_key:
            if col.name in updates and updates[col.name] is None:
                raise HTTPException(
                    status_code=422,
                    detail=f"O campo '{col.name}' é obrigatório e não pode ser nulo.",
                )
