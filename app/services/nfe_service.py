"""Serviço de Importação de NF-e XML para Estoque, Custo Médio Ponderado e Contas a Pagar (Seção 6)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, datetime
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
from app.services.audit_service import log_audit
from app.services.finance_service import normalize_cnpj
from app.services.stock_service import calculate_margin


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


def parse_nfe_xml(xml_bytes: bytes | str) -> dict[str, Any]:
    """Faz parse de XML NF-e (com ou sem namespace) via xml.etree.ElementTree."""
    try:
        if isinstance(xml_bytes, str):
            root = ET.fromstring(xml_bytes.encode("utf-8"))
        else:
            root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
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
    if not chave:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Não foi possível extrair a chave de acesso da NF-e.",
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
        q_com = float(_text(prod, "qCom", "0").replace(",", "."))
        v_un_com = float(_text(prod, "vUnCom", "0").replace(",", "."))

        rastros: list[dict[str, Any]] = []
        for rastro in [c for c in prod if _strip_ns(c.tag) == "rastro"]:
            n_lote = _text(rastro, "nLote")
            q_lote = float(_text(rastro, "qLote", str(q_com)).replace(",", "."))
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
                "rastros": rastros,
            }
        )

    if not itens:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="NF-e não contém itens (<det>/<prod>).")

    # Total da NF-e
    icms_tot = _find_first_descendant(inf_nfe, "ICMSTot")
    v_nf_str = _text(icms_tot, "vNF")
    valor_total = (
        float(v_nf_str.replace(",", "."))
        if v_nf_str
        else round(sum(i["qCom"] * i["vUnCom"] for i in itens), 2)
    )

    # Duplicatas (<cobr>/<dup>)
    duplicatas: list[dict[str, Any]] = []
    for dup in _find_all_descendants(inf_nfe, "dup"):
        n_dup = _text(dup, "nDup") or f"{numero}-{len(duplicatas) + 1}"
        d_venc_str = _text(dup, "dVenc")
        v_dup_str = _text(dup, "vDup", "0")
        v_dup = float(v_dup_str.replace(",", "."))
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
        "valor_total": round(valor_total, 2),
        "itens": itens,
        "duplicatas": duplicatas,
    }


def import_nfe_xml(db: Session, xml_bytes: bytes, user: User) -> dict[str, Any]:
    """Importa XML da NF-e: bloqueia duplicata (409), cadastra fornecedor/produtos, calcula custo médio ponderado e gera contas a pagar."""
    parsed = parse_nfe_xml(xml_bytes)
    chave = parsed["chave_acesso"]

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
        custo_novo = float(item["vUnCom"])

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
            product = Product(
                nome=item["xProd"],
                ean=item["cEAN"],
                ncm=item["NCM"],
                custo_atual=custo_novo,
                preco_venda=round(custo_novo * 1.4, 2),
                fator_piso=0.7,
                margem=calculate_margin(round(custo_novo * 1.4, 2), custo_novo),
                categoria="Importado NF-e",
                unidade=item["uCom"],
                estoque_minimo=0.0,
                estoque_atual=0.0,
                tipo_produto=ProductType.CONSUMO_IMEDIATO.value,
                status=ProductStatus.PENDENTE_REVISAO.value,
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

        # Custo médio ponderado: (estoque_atual * custo_atual + qtd_nova * custo_novo) / (estoque_atual + qtd_nova)
        estoque_ant = max(0.0, float(product.estoque_atual))
        custo_ant = float(product.custo_atual)
        novo_estoque = round(estoque_ant + q_nova, 4)
        if novo_estoque > 0:
            novo_custo_medio = round(((estoque_ant * custo_ant) + (q_nova * custo_novo)) / novo_estoque, 4)
        else:
            novo_custo_medio = custo_novo

        product.custo_atual = novo_custo_medio
        product.estoque_atual = round(product.estoque_atual + q_nova, 4)
        product.margem = calculate_margin(product.preco_venda, product.custo_atual)
        if item["NCM"] and not product.ncm:
            product.ncm = item["NCM"]

        # Cria lotes se houver tags <rastro> com data de validade
        if item["rastros"]:
            for r in item["rastros"]:
                try:
                    d_val = date.fromisoformat(r["dVal"][:10]) if r["dVal"] else date(date.today().year + 1, 12, 31)
                except ValueError:
                    d_val = date(date.today().year + 1, 12, 31)
                batch = Batch(
                    produto_id=product.id,
                    codigo_lote=r["nLote"] or f"NFE-{parsed['numero']}-{c_prod}",
                    quantidade=r["qLote"],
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
                        quantidade=r["qLote"],
                        custo_unitario=custo_novo,
                        motivo=f"Importação NF-e {parsed['numero']} (CFOP {item['CFOP'] or '-'})",
                        referencia=chave,
                        data=datetime.now(),
                    )
                )
        else:
            db.add(
                StockMovement(
                    produto_id=product.id,
                    batch_id=None,
                    tipo=StockMovementType.ENTRADA.value,
                    quantidade=q_nova,
                    custo_unitario=custo_novo,
                    motivo=f"Importação NF-e {parsed['numero']} (CFOP {item['CFOP'] or '-'})",
                    referencia=chave,
                    data=datetime.now(),
                )
            )

        resumo_item = {
            "produto_id": product.id,
            "nome": product.nome,
            "status": product.status,
            "quantidade_entrada": q_nova,
            "custo_unitario_nfe": custo_novo,
            "custo_medio_ponderado": product.custo_atual,
            "estoque_atual": product.estoque_atual,
        }
        if criado_agora:
            produtos_criados.append(resumo_item)
        else:
            produtos_atualizados.append(resumo_item)

    # 4. Gera contas a pagar a partir das duplicatas
    contas_geradas: list[dict[str, Any]] = []
    for dup in parsed["duplicatas"]:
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

    # 5. Salva cópia local do XML e registra ImportedNFe
    ensure_directories()
    xml_file = XML_DIR / f"entrada_nfe_{chave}.xml"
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
