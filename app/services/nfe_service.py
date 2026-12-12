"""Serviço de Importação de NF-e XML para Estoque, Custo Médio Ponderado e Contas a Pagar (Seção 6)."""

from __future__ import annotations

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import XML_DIR, ensure_directories
from app.models.finance import Expense, Payable, PayableStatus, Supplier
from app.models.nfe import ImportedNFe, ProductSupplierMapping
from app.models.product import (
    Batch,
    BatchStatus,
    Product,
    ProductStatus,
    ProductType,
    StockMovement,
    StockMovementType,
)
from app.models.user import User
from app.services.payroll_service import assert_period_open
from app.services.audit_service import log_audit
from app.services.finance_service import normalize_cnpj
from app.services.settings_service import get_or_create_store_settings
from app.services.stock_service import calculate_margin


CUF_TO_UF: dict[str, str] = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO",
    "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA",
    "31": "MG", "32": "ES", "33": "RJ", "35": "SP",
    "41": "PR", "42": "SC", "43": "RS",
    "50": "MS", "51": "MT", "52": "GO", "53": "DF",
}


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _find_child(elem: ET.Element | None, name: str) -> ET.Element | None:
    if elem is None:
        return None
    for child in elem:
        if _strip_ns(child.tag) == name:
            return child
    return None


def _find_all_descendants(root: ET.Element, name: str) -> list[ET.Element]:
    return [el for el in root.iter() if _strip_ns(el.tag) == name]


def _find_first_descendant(root: ET.Element, name: str) -> ET.Element | None:
    for el in root.iter():
        if _strip_ns(el.tag) == name:
            return el
    return None


def _text(elem: ET.Element | None, child_name: str, default: str = "") -> str:
    child = _find_child(elem, child_name)
    if child is not None and child.text is not None:
        return child.text.strip()
    return default


def _safe_xml_float(raw: str | None, field_name: str, *, default: float = 0.0, allow_negative: bool = False) -> float:
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip().replace(",", "."))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Valor numérico inválido no XML da NF-e para o campo '{field_name}': {raw!r}.",
        ) from exc
    if not math.isfinite(val):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Valor não finito (NaN/Infinity) rejeitado no campo '{field_name}' da NF-e.",
        )
    if not allow_negative and val < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Valor negativo não permitido no campo '{field_name}' da NF-e ({val}).",
        )
    return val


def _apply_stock_entry_with_batch_integrity(
    db: Session,
    product: Product,
    *,
    estoque_ant: float,
    custo_ant: float,
    qty_total: float,
    custo_novo: float,
    rastros: list[dict[str, Any]],
    fallback_lot_code: str,
    motivo: str,
    referencia: str,
) -> float:
    """Garante integridade total entre Product.estoque_atual, Batch e StockMovement nas importações NF-e/CSV."""
    existing_batches = db.query(Batch).filter(Batch.produto_id == product.id).count()
    has_rastros = bool(rastros)

    # 1. Se o produto já tinha saldo sem lote e agora entra com lote, migra o saldo pré-existente para LOTE-INICIAL
    if has_rastros and existing_batches == 0 and estoque_ant > 1e-9:
        init_batch = Batch(
            produto_id=product.id,
            codigo_lote=f"LOTE-INICIAL-{product.id}",
            quantidade=round(estoque_ant, 4),
            data_validade=date.today() + timedelta(days=365),
            custo_unitario=custo_ant,
            status=BatchStatus.ATIVO.value,
        )
        db.add(init_batch)
        db.flush()
        existing_batches = 1

    now_dt = datetime.now()
    if has_rastros:
        # Se há exatamente 1 <rastro> com qLote == 0 e dVal preenchido, assume qLote = qty_total preservando dVal
        norm_rastros = [dict(r) for r in rastros]
        if len(norm_rastros) == 1 and float(norm_rastros[0].get("qLote") or 0.0) <= 0:
            norm_rastros[0]["qLote"] = qty_total
        soma_preview = round(sum(float(r.get("qLote") or 0.0) for r in norm_rastros if float(r.get("qLote") or 0.0) > 0), 4)
        if soma_preview > qty_total + 1e-4:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Inconsistência na NF-e para '{product.nome}': soma dos lotes (<rastro>={soma_preview:.4f}) "
                    f"excede a quantidade da nota (qCom={qty_total:.4f})."
                ),
            )
        total_rastros = 0.0
        for idx_r, r in enumerate(norm_rastros, start=1):
            q_lote = float(r.get("qLote") or 0.0)
            if q_lote <= 0:
                continue
            try:
                d_val = date.fromisoformat(str(r.get("dVal") or "")[:10]) if r.get("dVal") else date.today() + timedelta(days=365)
            except ValueError:
                d_val = date.today() + timedelta(days=365)
            batch = Batch(
                produto_id=product.id,
                codigo_lote=(r.get("nLote") or f"{fallback_lot_code}-L{idx_r}")[:80],
                quantidade=round(q_lote, 4),
                data_validade=d_val,
                custo_unitario=custo_novo,
                status=BatchStatus.ATIVO.value,
            )
            db.add(batch)
            db.flush()
            db.add(
                StockMovement(
                    produto_id=product.id,
                    batch_id=batch.id,
                    tipo=StockMovementType.ENTRADA.value,
                    quantidade=round(q_lote, 4),
                    custo_unitario=custo_novo,
                    motivo=motivo,
                    referencia=referencia,
                    data=now_dt,
                )
            )
            total_rastros = round(total_rastros + q_lote, 4)

        if total_rastros + 1e-6 < qty_total:
            diff = round(qty_total - total_rastros, 4)
            rem_batch = Batch(
                produto_id=product.id,
                codigo_lote=f"{fallback_lot_code}-RESTO"[:80],
                quantidade=diff,
                data_validade=date.today() + timedelta(days=365),
                custo_unitario=custo_novo,
                status=BatchStatus.ATIVO.value,
            )
            db.add(rem_batch)
            db.flush()
            db.add(
                StockMovement(
                    produto_id=product.id,
                    batch_id=rem_batch.id,
                    tipo=StockMovementType.ENTRADA.value,
                    quantidade=diff,
                    custo_unitario=custo_novo,
                    motivo=motivo,
                    referencia=referencia,
                    data=now_dt,
                )
            )
            return qty_total
        return total_rastros if total_rastros > 0 else qty_total

    if existing_batches > 0:
        auto_batch = Batch(
            produto_id=product.id,
            codigo_lote=fallback_lot_code[:80],
            quantidade=round(qty_total, 4),
            data_validade=date.today() + timedelta(days=365),
            custo_unitario=custo_novo,
            status=BatchStatus.ATIVO.value,
        )
        db.add(auto_batch)
        db.flush()
        db.add(
            StockMovement(
                produto_id=product.id,
                batch_id=auto_batch.id,
                tipo=StockMovementType.ENTRADA.value,
                quantidade=round(qty_total, 4),
                custo_unitario=custo_novo,
                motivo=motivo,
                referencia=referencia,
                data=now_dt,
            )
        )
        return qty_total

    db.add(
        StockMovement(
            produto_id=product.id,
            batch_id=None,
            tipo=StockMovementType.ENTRADA.value,
            quantidade=round(qty_total, 4),
            custo_unitario=custo_novo,
            motivo=motivo,
            referencia=referencia,
            data=now_dt,
        )
    )
    return qty_total


def parse_nfe_xml(xml_bytes: bytes | str) -> dict[str, Any]:
    """Faz parse seguro de XML NF-e bloqueando DTD/XXE/Billion Laughs e validando chave de 44 dígitos."""
    raw_bytes = xml_bytes.encode("utf-8") if isinstance(xml_bytes, str) else xml_bytes
    if len(raw_bytes) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="XML da NF-e excede o tamanho máximo permitido (5 MB).",
        )
    decoded_scan = ""
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            decoded_scan = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    upper_scan = decoded_scan.upper()
    if "<!DOCTYPE" in upper_scan or "<!ENTITY" in upper_scan:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="XML rejeitado por segurança: declarações DTD/ENTITY não são permitidas em NF-e.",
        )
    try:
        try:
            import defusedxml.ElementTree as SafeET  # type: ignore

            root = SafeET.fromstring(raw_bytes)
        except ImportError:
            root = ET.fromstring(raw_bytes)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"XML de NF-e inválido: {exc}",
        ) from exc

    inf_nfe = _find_first_descendant(root, "infNFe")
    if inf_nfe is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="XML não contém tag <infNFe> válida.",
        )

    # Chave de acesso: <chNFe> (protNFe) ou atributo Id="NFe..."
    ch_elem = _find_first_descendant(root, "chNFe")
    chave = (ch_elem.text or "").strip() if ch_elem is not None else ""
    if not chave:
        raw_id = inf_nfe.attrib.get("Id", "").strip()
        chave = raw_id[3:] if raw_id.upper().startswith("NFE") else raw_id
    if not chave or not re.fullmatch(r"\d{44}", chave):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Chave de acesso da NF-e inválida (deve conter exatamente 44 dígitos numéricos).",
        )

    ide = _find_child(inf_nfe, "ide")
    numero = _text(ide, "nNF")
    serie = _text(ide, "serie")
    data_emissao = _text(ide, "dhEmi") or _text(ide, "dEmi")

    emit = _find_child(inf_nfe, "emit")
    cnpj_emitente = normalize_cnpj(_text(emit, "CNPJ") or _text(emit, "CPF"))
    nome_emitente = _text(emit, "xNome") or _text(emit, "xFant")
    ender_emit = _find_child(emit, "enderEmit")
    contato_emitente = _text(ender_emit, "fone") or _text(ender_emit, "xMun")
    uf_emitente = _text(ender_emit, "UF").upper()
    if not uf_emitente:
        c_uf = _text(ide, "cUF") or (chave[:2] if len(chave) >= 2 else "")
        uf_emitente = CUF_TO_UF.get(c_uf, "")
    if not cnpj_emitente or not nome_emitente:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="XML não possui CNPJ ou razão social do emitente (<emit>).",
        )

    # Itens (<det>/<prod>) + lote/validade (<rastro>) se presente
    itens: list[dict[str, Any]] = []
    for det in _find_all_descendants(inf_nfe, "det"):
        prod = _find_child(det, "prod")
        if prod is None:
            continue
        c_prod = _text(prod, "cProd")
        c_ean = _text(prod, "cEAN")
        if c_ean.upper() in ("", "SEM GTIN"):
            c_ean = ""
        x_prod = _text(prod, "xProd")
        ncm = _text(prod, "NCM")
        cfop = _text(prod, "CFOP")
        u_com = _text(prod, "uCom") or "UN"
        q_com = _safe_xml_float(_text(prod, "qCom", "0"), "qCom")
        if q_com <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Item '{x_prod or c_prod}' possui quantidade (qCom) inválida ou zerada na NF-e.",
            )
        v_un_com = _safe_xml_float(_text(prod, "vUnCom", "0"), "vUnCom")
        v_prod = _safe_xml_float(_text(prod, "vProd", str(round(q_com * v_un_com, 2))), "vProd")
        v_frete = _safe_xml_float(_text(prod, "vFrete", "0"), "vFrete")
        v_desc = _safe_xml_float(_text(prod, "vDesc", "0"), "vDesc")
        v_outro = _safe_xml_float(_text(prod, "vOutro", "0"), "vOutro")

        imposto_el = _find_child(det, "imposto")
        v_ipi = 0.0
        v_icms_st = 0.0
        v_icms = 0.0
        cst_pis_fornecedor = ""
        if imposto_el is not None:
            ipi_val_el = _find_first_descendant(imposto_el, "vIPI")
            if ipi_val_el is not None and ipi_val_el.text:
                v_ipi = _safe_xml_float(ipi_val_el.text, "vIPI")
            st_val_el = _find_first_descendant(imposto_el, "vICMSST")
            if st_val_el is not None and st_val_el.text:
                v_icms_st = _safe_xml_float(st_val_el.text, "vICMSST")
            icms_val_el = _find_first_descendant(imposto_el, "vICMS")
            if icms_val_el is not None and icms_val_el.text:
                v_icms = _safe_xml_float(icms_val_el.text, "vICMS")
            pis_el = _find_child(imposto_el, "PIS")
            if pis_el is not None:
                cst_el = _find_first_descendant(pis_el, "CST")
                if cst_el is not None and cst_el.text:
                    cst_pis_fornecedor = cst_el.text.strip()

        custo_total_real = max(0.0, v_prod + v_ipi + v_icms_st + v_frete + v_outro - v_desc)
        custo_real_unit = round(custo_total_real / q_com, 4) if q_com > 0 else v_un_com

        rastros: list[dict[str, Any]] = []
        for rastro in [c for c in prod if _strip_ns(c.tag) == "rastro"]:
            n_lote = _text(rastro, "nLote")
            q_lote = _safe_xml_float(_text(rastro, "qLote", str(q_com)), "qLote")
            d_val = _text(rastro, "dVal")
            if n_lote or d_val:
                rastros.append({"nLote": n_lote, "qLote": q_lote, "dVal": d_val})

        itens.append(
            {
                "cProd": c_prod,
                "cEAN": c_ean or None,
                "xProd": x_prod,
                "NCM": ncm or None,
                "CFOP": cfop or None,
                "uCom": u_com,
                "qCom": q_com,
                "vUnCom": v_un_com,
                "vIPI": round(v_ipi, 2),
                "vICMSST": round(v_icms_st, 2),
                "vICMS": round(v_icms, 2),
                "cst_pis_fornecedor": cst_pis_fornecedor or None,
                "vFrete": round(v_frete, 2),
                "vDesc": round(v_desc, 2),
                "vOutro": round(v_outro, 2),
                "custo_real_unitario": custo_real_unit,
                "rastros": rastros,
            }
        )

    if not itens:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="NF-e não contém itens (<det>/<prod>).")

    # Total da NF-e
    icms_tot = _find_first_descendant(inf_nfe, "ICMSTot")
    v_nf_str = _text(icms_tot, "vNF")
    valor_total = (
        _safe_xml_float(v_nf_str, "vNF")
        if v_nf_str
        else round(sum(i["qCom"] * i["vUnCom"] for i in itens), 2)
    )

    # Duplicatas (<cobr>/<dup>)
    duplicatas: list[dict[str, Any]] = []
    for dup in _find_all_descendants(inf_nfe, "dup"):
        n_dup = _text(dup, "nDup") or f"{numero}-{len(duplicatas) + 1}"
        d_venc_str = _text(dup, "dVenc")
        v_dup_str = _text(dup, "vDup", "0")
        v_dup = _safe_xml_float(v_dup_str, "vDup")
        if d_venc_str and v_dup > 0:
            try:
                d_venc = date.fromisoformat(d_venc_str[:10])
            except ValueError:
                d_venc = date.today()
            duplicatas.append({"nDup": n_dup, "dVenc": d_venc, "vDup": round(v_dup, 2)})

    return {
        "chave_acesso": chave,
        "numero": numero,
        "serie": serie,
        "data_emissao": data_emissao,
        "cnpj_emitente": cnpj_emitente,
        "nome_emitente": nome_emitente,
        "contato_emitente": contato_emitente,
        "uf_emitente": uf_emitente or None,
        "valor_total": round(valor_total, 2),
        "itens": itens,
        "duplicatas": duplicatas,
    }


def preview_nfe_xml(db: Session, xml_bytes: bytes) -> dict[str, Any]:
    """Faz pré-visualização da NF-e SEM gravar: custo real (IPI+ST+frete-desc[-crédito ICMS no Normal]),
    divergência NCM x CST do fornecedor, aviso por regime real e lista de produtos para vincular.
    """
    from sqlalchemy import or_
    from app.services.tax_intelligence_service import (
        check_supplier_cst_divergence,
        find_matching_fiscal_group_for_ncm,
        is_normal_regime,
    )

    parsed = parse_nfe_xml(xml_bytes)
    chave = parsed["chave_acesso"]
    ja_importada = db.query(ImportedNFe).filter(ImportedNFe.chave_acesso == chave).first() is not None
    supplier = db.query(Supplier).filter(Supplier.cnpj == parsed["cnpj_emitente"]).first()
    st = get_or_create_store_settings(db)
    margem_padrao = max(0.0, float(st.margem_padrao_pct or 35.0))
    normal = is_normal_regime(st.regime_tributario)

    # Aviso condicionado ao regime real da loja (Corrige Erro #5 do Relatório 1)
    uf_emit = (parsed.get("uf_emitente") or "").upper()
    uf_loja = (st.uf or "SP").upper()
    interestadual = bool(uf_emit and uf_emit != uf_loja)
    if interestadual:
        if normal:
            aviso_regime = (
                f"Compra interestadual ({uf_emit} → {uf_loja}) no {st.regime_tributario}: "
                "verifique antecipação/ST estadual; crédito de ICMS destacado na nota descontado do custo real (sem ST)."
            )
        else:
            aviso_regime = (
                f"Compra interestadual ({uf_emit} → {uf_loja}) no {st.regime_tributario}: "
                f"em {uf_loja}, empresas do Simples podem ter DIFAL / antecipação de ICMS na entrada."
            )
    else:
        aviso_regime = f"Operação interna ({uf_loja}) · Regime da loja: {st.regime_tributario}."

    itens_preview: list[dict[str, Any]] = []
    alertas_prejuizo = 0
    alertas_divergencia_fiscal = 0
    for item in parsed["itens"]:
        c_prod = item["cProd"]
        q_nova = float(item["qCom"])
        # No Regime Normal, quando não há ST, o crédito de ICMS destacado reduz o custo efetivo do estoque
        credito_icms_unit = (
            round(float(item.get("vICMS", 0.0)) / q_nova, 4)
            if (normal and float(item.get("vICMSST", 0.0)) <= 0 and q_nova > 0)
            else 0.0
        )
        custo_real = round(max(0.0, float(item["custo_real_unitario"]) - credito_icms_unit), 4)

        mapping = (
            db.query(ProductSupplierMapping)
            .filter(
                ProductSupplierMapping.fornecedor_cnpj == parsed["cnpj_emitente"],
                ProductSupplierMapping.codigo_fornecedor == c_prod,
            )
            .first()
        )
        product: Product | None = None
        if mapping is not None:
            product = db.query(Product).filter(Product.id == mapping.produto_id).first()
        if product is None and item["cEAN"]:
            product = db.query(Product).filter(Product.ean == item["cEAN"]).first()

        # Análise fiscal por NCM independente do CST do fornecedor (Erros #3 e #4)
        tax_check = check_supplier_cst_divergence(
            item["NCM"],
            item.get("cst_pis_fornecedor"),
            regime=st.regime_tributario,
            uf=st.uf,
        )
        if tax_check["divergencia_detectada"]:
            alertas_divergencia_fiscal += 1
        grp_sug = find_matching_fiscal_group_for_ncm(db, item["NCM"], st.regime_tributario, st.uf)

        # Preço sugerido pela margem padrão sobre custo + preço mínimo cobrindo impostos básicos
        preco_sugerido = round(custo_real * (1.0 + margem_padrao / 100.0), 2)
        carga_minima = 0.14 if normal else 0.06
        preco_minimo_equilibrio = round(custo_real / max(0.5, 1.0 - carga_minima), 2)

        if product is not None:
            estoque_ant = max(0.0, float(product.estoque_atual))
            custo_medio_proj = (
                round(((estoque_ant * product.custo_atual) + (q_nova * custo_real)) / (estoque_ant + q_nova), 4)
                if (estoque_ant + q_nova) > 0
                else custo_real
            )
            preco_atual = round(product.preco_venda, 2)
            preco_final_sug = preco_atual if preco_atual >= custo_real else preco_sugerido
            alerta_prejuizo = preco_atual < preco_minimo_equilibrio
        else:
            custo_medio_proj = custo_real
            preco_atual = None
            preco_final_sug = preco_sugerido
            alerta_prejuizo = False

        if alerta_prejuizo:
            alertas_prejuizo += 1

        margem_proj = calculate_margin(preco_final_sug, custo_real)
        itens_preview.append(
            {
                "cProd": c_prod,
                "cEAN": item["cEAN"],
                "xProd": item["xProd"],
                "NCM": item["NCM"],
                "uCom": item["uCom"],
                "qCom": q_nova,
                "vUnCom": item["vUnCom"],
                "vIPI": item["vIPI"],
                "vICMSST": item.get("vICMSST", 0.0),
                "vICMS": item.get("vICMS", 0.0),
                "credito_icms_unitario": credito_icms_unit,
                "cst_pis_fornecedor": item.get("cst_pis_fornecedor"),
                "vFrete": item["vFrete"],
                "vDesc": item["vDesc"],
                "custo_real_unitario": custo_real,
                "custo_medio_projetado": custo_medio_proj,
                "preco_minimo_equilibrio": preco_minimo_equilibrio,
                "produto_existente_id": product.id if product else None,
                "produto_existente_nome": product.nome if product else None,
                "preco_atual": preco_atual,
                "preco_sugerido": preco_final_sug,
                "margem_projetada_pct": margem_proj,
                "alerta_prejuizo": alerta_prejuizo,
                "divergencia_fiscal": tax_check["divergencia_detectada"],
                "alertas_fiscais": tax_check["alertas_fiscais"],
                "ncm_classificacao": tax_check["ncm_classificacao"],
                "grupo_fiscal_sugerido_id": grp_sug.id if grp_sug else None,
                "grupo_fiscal_sugerido_nome": grp_sug.nome if grp_sug else None,
                "rastros": [
                    {
                        "codigo_lote": r.get("nLote"),
                        "quantidade": r.get("qLote"),
                        "data_validade": r["dVal"].isoformat() if hasattr(r.get("dVal"), "isoformat") else r.get("dVal"),
                    }
                    for r in (item.get("rastros") or [])
                ],
                "codigo_lote_sugerido": (item["rastros"][0].get("nLote") if item.get("rastros") else f"NFE-{parsed['numero']}-{c_prod}"),
                "data_validade_sugerida": (
                    item["rastros"][0]["dVal"].isoformat()
                    if (item.get("rastros") and hasattr(item["rastros"][0].get("dVal"), "isoformat"))
                    else None
                ),
                "acao": "ATUALIZAR" if product else "NOVO_PRODUTO",
            }
        )

    produtos_existentes = (
        db.query(Product)
        .filter(or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"))
        .order_by(Product.nome.asc())
        .limit(300)
        .all()
    )

    return {
        "chave_acesso": chave,
        "ja_importada": ja_importada,
        "numero": parsed["numero"],
        "serie": parsed["serie"],
        "data_emissao": parsed["data_emissao"],
        "valor_total": parsed["valor_total"],
        "regime_loja": st.regime_tributario,
        "uf_loja": uf_loja,
        "uf_emitente": uf_emit or None,
        "interestadual": interestadual,
        "aviso_regime": aviso_regime,
        "fornecedor": {
            "cnpj": parsed["cnpj_emitente"],
            "nome": parsed["nome_emitente"],
            "ja_cadastrado": supplier is not None,
        },
        "margem_padrao_loja_pct": margem_padrao,
        "alertas_prejuizo": alertas_prejuizo,
        "alertas_divergencia_fiscal": alertas_divergencia_fiscal,
        "itens": itens_preview,
        "produtos_para_vincular": [
            {"id": p.id, "nome": p.nome, "ean": p.ean, "preco_venda": p.preco_venda}
            for p in produtos_existentes
        ],
        "duplicatas": [
            {"nDup": d["nDup"], "dVenc": d["dVenc"].isoformat(), "vDup": d["vDup"]}
            for d in parsed["duplicatas"]
        ],
    }


def import_nfe_xml(
    db: Session,
    xml_bytes: bytes,
    user: User,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Importa XML da NF-e: bloqueia duplicata (409), cadastra fornecedor/produtos, calcula custo médio ponderado e gera contas a pagar."""
    from app.services.payroll_service import assert_period_open
    from app.services.tax_intelligence_service import find_matching_fiscal_group_for_ncm, is_normal_regime

    assert_period_open(db, date.today(), "importação de NF-e")
    parsed = parse_nfe_xml(xml_bytes)
    chave = parsed["chave_acesso"]
    ov_map = overrides or {}
    st = get_or_create_store_settings(db)
    normal = is_normal_regime(st.regime_tributario)

    # 1. Bloqueio de chave duplicada (HTTP 409)
    if db.query(ImportedNFe).filter(ImportedNFe.chave_acesso == chave).first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"NF-e com chave '{chave}' já foi importada anteriormente.",
        )

    # 2. Cadastra/recupera fornecedor pelo emitente
    supplier = db.query(Supplier).filter(Supplier.cnpj == parsed["cnpj_emitente"]).first()
    fornecedor_criado = False
    if supplier is None:
        supplier = Supplier(
            cnpj=parsed["cnpj_emitente"],
            nome=parsed["nome_emitente"],
            contato=parsed["contato_emitente"] or None,
            prazo_pagamento=30,
        )
        db.add(supplier)
        db.flush()
        fornecedor_criado = True

    # 3. Processa itens: de/para -> produto -> custo médio ponderado -> estoque/lote
    produtos_criados: list[dict[str, Any]] = []
    produtos_atualizados: list[dict[str, Any]] = []

    for item in parsed["itens"]:
        c_prod = item["cProd"]
        q_nova = float(item["qCom"])
        credito_icms_unit = (
            round(float(item.get("vICMS", 0.0)) / q_nova, 4)
            if (normal and float(item.get("vICMSST", 0.0)) <= 0 and q_nova > 0)
            else 0.0
        )
        custo_novo = round(max(0.0, float(item.get("custo_real_unitario", item["vUnCom"])) - credito_icms_unit), 4)
        item_ov = ov_map.get(c_prod, {})

        mapping = (
            db.query(ProductSupplierMapping)
            .filter(
                ProductSupplierMapping.fornecedor_cnpj == parsed["cnpj_emitente"],
                ProductSupplierMapping.codigo_fornecedor == c_prod,
            )
            .first()
        )
        product: Product | None = None
        # Permite vincular manualmente a um produto já cadastrado (Relatório 2 #6) e salva de/para!
        if item_ov.get("vincular_produto_id"):
            linked_id = int(item_ov["vincular_produto_id"])
            product = db.query(Product).filter(Product.id == linked_id).first()
            if product is not None:
                if mapping is not None:
                    mapping.produto_id = product.id
                else:
                    db.add(
                        ProductSupplierMapping(
                            fornecedor_cnpj=parsed["cnpj_emitente"],
                            codigo_fornecedor=c_prod,
                            produto_id=product.id,
                        )
                    )
        if product is None and mapping is not None:
            product = db.query(Product).filter(Product.id == mapping.produto_id).first()

        if product is None and item["cEAN"]:
            product = db.query(Product).filter(Product.ean == item["cEAN"]).first()
            if product is not None:
                db.add(
                    ProductSupplierMapping(
                        fornecedor_cnpj=parsed["cnpj_emitente"],
                        codigo_fornecedor=c_prod,
                        produto_id=product.id,
                    )
                )

        criado_agora = False
        if product is None:
            default_price = round(custo_novo * (1.0 + max(0.0, st.margem_padrao_pct) / 100.0), 2)
            chosen_price = float(item_ov["preco_venda"]) if item_ov.get("preco_venda") is not None else default_price
            chosen_name = str(item_ov["nome"]).strip() if item_ov.get("nome") else item["xProd"]
            chosen_type = item_ov.get("tipo_produto") or ProductType.CONSUMO_IMEDIATO.value
            chosen_status = ProductStatus.ATIVO.value if item_ov else ProductStatus.PENDENTE_REVISAO.value
            grp_sug = find_matching_fiscal_group_for_ncm(db, item["NCM"], st.regime_tributario, st.uf)
            u_com_up = (item["uCom"] or "UN").upper()
            product = Product(
                nome=chosen_name,
                ean=item["cEAN"],
                ncm=item["NCM"],
                custo_atual=custo_novo,
                preco_venda=round(chosen_price, 2),
                fator_piso=0.7,
                margem=calculate_margin(round(chosen_price, 2), custo_novo),
                categoria=str(item_ov.get("categoria") or "Importado NF-e"),
                unidade=u_com_up,
                vendido_por_peso=u_com_up in ("KG", "G"),
                estoque_minimo=0.0,
                estoque_atual=0.0,
                tipo_produto=chosen_type,
                status=chosen_status,
                fiscal_group_id=grp_sug.id if grp_sug else None,
            )
            db.add(product)
            db.flush()
            db.add(
                ProductSupplierMapping(
                    fornecedor_cnpj=parsed["cnpj_emitente"],
                    codigo_fornecedor=c_prod,
                    produto_id=product.id,
                )
            )
            criado_agora = True
        elif item_ov.get("preco_venda") is not None:
            product.preco_venda = round(float(item_ov["preco_venda"]), 2)

        # Custo médio ponderado + integridade estrita de lotes/Kardex
        estoque_ant = max(0.0, float(product.estoque_atual))
        custo_ant = float(product.custo_atual)
        rastros_eff = list(item.get("rastros") or [])
        ov_val_str = str(item_ov.get("data_validade") or "").strip() if item_ov else ""
        ov_lote_str = str(item_ov.get("codigo_lote") or "").strip() if item_ov else ""
        if not rastros_eff and ov_val_str:
            try:
                ov_dval = date.fromisoformat(ov_val_str[:10])
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Data de validade inválida ('{ov_val_str}') para o item '{item['xProd']}'. Use AAAA-MM-DD.",
                ) from exc
            rastros_eff = [
                {
                    "nLote": ov_lote_str or f"NFE-{parsed['numero']}-{c_prod}",
                    "qLote": q_nova,
                    "dVal": ov_dval,
                }
            ]
        elif rastros_eff and (ov_lote_str or ov_val_str):
            first_r = dict(rastros_eff[0])
            if ov_lote_str:
                first_r["nLote"] = ov_lote_str
            if ov_val_str:
                try:
                    first_r["dVal"] = date.fromisoformat(ov_val_str[:10])
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Data de validade inválida ('{ov_val_str}') para o item '{item['xProd']}'. Use AAAA-MM-DD.",
                    ) from exc
            rastros_eff[0] = first_r

        q_efetiva = _apply_stock_entry_with_batch_integrity(
            db,
            product,
            estoque_ant=estoque_ant,
            custo_ant=custo_ant,
            qty_total=q_nova,
            custo_novo=custo_novo,
            rastros=rastros_eff,
            fallback_lot_code=ov_lote_str or f"NFE-{parsed['numero']}-{c_prod}",
            motivo=f"Importação NF-e {parsed['numero']} (CFOP {item['CFOP'] or '-'})",
            referencia=chave,
        )
        novo_estoque = round(estoque_ant + q_efetiva, 4)
        if novo_estoque > 0:
            novo_custo_medio = round(((estoque_ant * custo_ant) + (q_efetiva * custo_novo)) / novo_estoque, 4)
        else:
            novo_custo_medio = custo_novo

        product.custo_atual = novo_custo_medio
        product.estoque_atual = round(product.estoque_atual + q_efetiva, 4)
        product.margem = calculate_margin(product.preco_venda, product.custo_atual)
        if item["NCM"] and not product.ncm:
            product.ncm = item["NCM"]

        resumo_item = {
            "produto_id": product.id,
            "nome": product.nome,
            "status": product.status,
            "quantidade_entrada": q_efetiva,
            "custo_unitario_nfe": custo_novo,
            "custo_medio_ponderado": product.custo_atual,
            "estoque_atual": product.estoque_atual,
        }
        if criado_agora:
            produtos_criados.append(resumo_item)
        else:
            produtos_atualizados.append(resumo_item)

    # 4. Gera contas a pagar a partir das duplicatas (validando trava mensal em cada vencimento)
    contas_geradas: list[dict[str, Any]] = []
    for dup in parsed["duplicatas"]:
        assert_period_open(db, dup["dVenc"], f"duplicata NF-e {parsed['numero']}")
        expense = Expense(
            descricao=f"Compra NF-e {parsed['numero']} - {supplier.nome} (Dup {dup['nDup']})",
            categoria="Compras / Mercadorias",
            valor=dup["vDup"],
            data_vencimento=dup["dVenc"],
            fornecedor_id=supplier.id,
            recorrente=False,
        )
        db.add(expense)
        db.flush()
        payable = Payable(
            expense_id=expense.id,
            fornecedor_id=supplier.id,
            numero_documento=f"NFE-{parsed['numero']}-{dup['nDup']}",
            valor_original=dup["vDup"],
            valor_pago=0.0,
            data_vencimento=dup["dVenc"],
            status=PayableStatus.ABERTO.value,
        )
        db.add(payable)
        db.flush()
        contas_geradas.append(
            {
                "payable_id": payable.id,
                "numero_documento": payable.numero_documento,
                "valor": payable.valor_original,
                "data_vencimento": payable.data_vencimento.isoformat(),
            }
        )

    # 5. Salva cópia local do XML com verificação de path traversal e registra ImportedNFe
    ensure_directories()
    xml_file = (XML_DIR / f"entrada_nfe_{chave}.xml").resolve()
    if not xml_file.is_relative_to(XML_DIR.resolve()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Caminho de arquivo XML inválido.")
    xml_file.write_bytes(xml_bytes)

    imported = ImportedNFe(
        chave_acesso=chave,
        numero=parsed["numero"],
        serie=parsed["serie"],
        fornecedor_id=supplier.id,
        cnpj_emitente=parsed["cnpj_emitente"],
        nome_emitente=parsed["nome_emitente"],
        valor_total=parsed["valor_total"],
        data_emissao=parsed["data_emissao"],
        xml_path=str(xml_file),
    )
    db.add(imported)
    db.flush()

    log_audit(
        db,
        acao="IMPORTAR_NFE",
        detalhes={
            "chave_acesso": chave,
            "numero": parsed["numero"],
            "fornecedor": supplier.nome,
            "valor_total": parsed["valor_total"],
            "itens_criados": len(produtos_criados),
            "itens_atualizados": len(produtos_atualizados),
            "duplicatas": len(contas_geradas),
        },
        user_id=user.id,
        username=user.username,
    )
    db.commit()

    return {
        "nfe_id": imported.id,
        "chave_acesso": chave,
        "numero": parsed["numero"],
        "serie": parsed["serie"],
        "valor_total": parsed["valor_total"],
        "fornecedor": {
            "id": supplier.id,
            "cnpj": supplier.cnpj,
            "nome": supplier.nome,
            "criado_agora": fornecedor_criado,
        },
        "produtos_criados": produtos_criados,
        "produtos_atualizados": produtos_atualizados,
        "contas_pagar_geradas": contas_geradas,
    }


def build_spreadsheet_template_csv() -> bytes:
    """Gera planilha CSV modelo para entrada de mercadorias sem NF-e (compatível com Excel)."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["codigo", "ean", "nome", "ncm", "unidade", "quantidade", "custo_unitario", "preco_venda", "categoria", "validade", "lote"])
    writer.writerow(["ARZ-001", "7891000100103", "Arroz Tipo 1 5kg", "10063021", "UN", "20", "21.50", "28.90", "Mercearia", "", ""])
    writer.writerow(["IOG-170", "7891000200201", "Iogurte Natural 170g", "04032000", "UN", "12", "2.40", "4.90", "Laticinios", "2026-12-30", "L-DEC26"])
    return buf.getvalue().encode("utf-8-sig")


def import_spreadsheet_csv(db: Session, csv_bytes: bytes, user: User) -> dict[str, Any]:
    """Importa entrada de mercadoria via planilha CSV (compra sem nota), atualizando custo médio e estoque."""
    import math

    assert_period_open(db, date.today(), "importação de planilha CSV")
    try:
        text = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = csv_bytes.decode("latin-1", errors="ignore")

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Planilha vazia ou sem linhas de dados.")

    delim = ";" if lines[0].count(";") >= lines[0].count(",") else ","
    reader = csv.DictReader(io.StringIO("\n".join(lines)), delimiter=delim)
    st = get_or_create_store_settings(db)

    criados = 0
    atualizados = 0
    itens_resumo: list[dict[str, Any]] = []

    for idx, row in enumerate(reader, start=2):
        norm = {
            str(k).strip().lower(): (str(v[0]).strip() if isinstance(v, list) and v else (str(v).strip() if v is not None else ""))
            for k, v in row.items()
            if k is not None
        }
        nome = norm.get("nome") or norm.get("produto") or ""
        if not nome:
            continue
        ean = norm.get("ean") or None
        codigo = norm.get("codigo") or norm.get("codigo_interno") or None
        ncm = norm.get("ncm") or None
        unidade = norm.get("unidade") or "UN"
        categoria = norm.get("categoria") or "Planilha"
        try:
            qtd = float((norm.get("quantidade") or "0").replace(",", "."))
            custo = float((norm.get("custo_unitario") or norm.get("custo") or "0").replace(",", "."))
            preco_str = norm.get("preco_venda") or norm.get("preco") or ""
            preco = (
                float(preco_str.replace(",", "."))
                if preco_str
                else round(custo * (1.0 + max(0.0, st.margem_padrao_pct) / 100.0), 2)
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Linha {idx} da planilha contém valor numérico inválido (quantidade, custo ou preço).",
            ) from exc
        if any(math.isnan(v) or math.isinf(v) for v in (qtd, custo, preco)):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Linha {idx} da planilha contém número inválido (NaN/Inf).",
            )
        if custo < 0 or preco < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Linha {idx} da planilha possui custo ou preço de venda negativo.",
            )
        validade_str = norm.get("validade") or ""
        lote_str = norm.get("lote") or ""

        if qtd <= 0:
            continue

        product = None
        if ean:
            product = db.query(Product).filter(Product.ean == ean).first()
        if product is None and codigo:
            product = db.query(Product).filter(Product.codigo_interno == codigo).first()
        if product is None:
            product = db.query(Product).filter(Product.nome == nome).first()

        if product is None:
            product = Product(
                nome=nome,
                ean=ean,
                codigo_interno=codigo,
                ncm=ncm,
                custo_atual=custo,
                preco_venda=round(preco, 2),
                margem=calculate_margin(round(preco, 2), custo),
                categoria=categoria,
                unidade=unidade,
                estoque_minimo=0.0,
                estoque_atual=0.0,
                tipo_produto=ProductType.CONSUMO_IMEDIATO.value,
                status=ProductStatus.ATIVO.value,
            )
            db.add(product)
            db.flush()
            criados += 1
        else:
            if preco_str:
                product.preco_venda = round(preco, 2)
            atualizados += 1

        est_ant = max(0.0, float(product.estoque_atual))
        custo_ant = float(product.custo_atual)
        rastros_csv: list[dict[str, Any]] = []
        if validade_str:
            try:
                d_val_ok = date.fromisoformat(validade_str[:10])
                rastros_csv.append({"nLote": lote_str or f"PLAN-{idx}", "qLote": qtd, "dVal": d_val_ok.isoformat()})
            except ValueError:
                pass
        q_efetiva = _apply_stock_entry_with_batch_integrity(
            db,
            product,
            estoque_ant=est_ant,
            custo_ant=custo_ant,
            qty_total=qtd,
            custo_novo=custo,
            rastros=rastros_csv,
            fallback_lot_code=lote_str or f"PLAN-{idx}",
            motivo="Entrada via Planilha CSV (compra sem NF-e)",
            referencia=f"PLANILHA-{datetime.now().strftime('%Y%m%d%H%M')}",
        )
        novo_est = round(est_ant + q_efetiva, 4)
        if novo_est > 0:
            product.custo_atual = round(((est_ant * custo_ant) + (q_efetiva * custo)) / novo_est, 4)
        product.estoque_atual = round(product.estoque_atual + q_efetiva, 4)
        product.margem = calculate_margin(product.preco_venda, product.custo_atual)
        itens_resumo.append(
            {
                "produto_id": product.id,
                "nome": product.nome,
                "quantidade": qtd,
                "custo_medio": product.custo_atual,
                "preco_venda": product.preco_venda,
                "estoque_atual": product.estoque_atual,
            }
        )

    log_audit(
        db,
        acao="IMPORTAR_PLANILHA_ESTOQUE",
        detalhes={"criados": criados, "atualizados": atualizados, "total_itens": len(itens_resumo)},
        user_id=user.id,
        username=user.username,
    )
    db.commit()
    return {
        "criados": criados,
        "atualizados": atualizados,
        "total_itens": len(itens_resumo),
        "itens": itens_resumo,
    }
