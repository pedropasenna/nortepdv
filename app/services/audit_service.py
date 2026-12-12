"""Serviço de Auditoria e Backup seguro do SQLite (Seção 9)."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import BACKUPS_DIR, DB_PATH, ensure_directories
from app.models.audit import AuditLog
from app.models.product import Product
from app.models.user import User

ACTION_LABELS: dict[str, str] = {
    "LOGIN": "Login",
    "LOGIN_FALHO": "Falha de login",
    "CRIAR_USUARIO": "Novo usuário",
    "ATUALIZAR_USUARIO": "Usuário atualizado",
    "ATUALIZAR_CARTAO_GERENTE": "Cartão de gerente",
    "CRIAR_CLIENTE": "Novo cliente",
    "CADASTRAR_FUNCIONARIO": "Funcionário cadastrado",
    "ATUALIZAR_FUNCIONARIO": "Funcionário atualizado",
    "ABERTURA_CAIXA": "Abertura de caixa",
    "FECHAMENTO_CAIXA": "Fechamento de caixa",
    "SANGRIA": "Sangria de caixa",
    "SUPRIMENTO": "Suprimento de caixa",
    "SINCRONIZACAO_OFFLINE": "Sincronização offline",
    "CANCELAR_VENDA": "Venda cancelada",
    "CANCELAR_ITEM": "Item cancelado",
    "CANCELAR_ITEM_CARRINHO": "Item cancelado no caixa",
    "CANCELAR_CARRINHO": "Venda cancelada no caixa",
    "DESCONTO_ACIMA_LIMITE": "Desconto especial",
    "AJUSTE_ESTOQUE": "Ajuste de estoque",
    "ALTERACAO_PRECO": "Alteração de preço",
    "AJUSTE_CUSTO": "Ajuste de custo",
    "ATUALIZAR_FISCAL_PRODUTO": "Cadastro fiscal atualizado",
    "DESCARTE_LOTE": "Descarte de lote",
    "APLICAR_PROMOCAO_LOTE": "Promoção de validade",
    "DESATIVAR_PROMOCAO_LOTE": "Promoção encerrada",
    "IMPORTAR_NFE": "Importação de NF-e",
    "IMPORTAR_PLANILHA_ESTOQUE": "Importação de planilha",
    "EMITIR_DOCUMENTO_FISCAL": "Nota fiscal emitida",
    "CANCELAR_DOCUMENTO_FISCAL": "Nota fiscal cancelada",
    "INUTILIZAR_NUMERACAO_FISCAL": "Numeração inutilizada",
    "ATUALIZAR_CONFIG_LOJA": "Configurações alteradas",
    "CRIAR_GRUPO_FISCAL": "Grupo fiscal criado",
    "APLICAR_GRUPO_FISCAL_MASSA": "Grupo fiscal aplicado",
    "FECHAR_MES_CONTABIL": "Mês contábil fechado",
    "FECHAMENTO_CONTABIL_MES": "Mês contábil fechado",
    "REABRIR_MES_CONTABIL": "Mês contábil reaberto",
    "REABERTURA_CONTABIL_MES": "Mês contábil reaberto",
    "BACKUP_SQLITE": "Backup do sistema",
}

ROLE_LABELS: dict[str, str] = {
    "ADMIN": "Administrador",
    "GERENTE": "Gerente",
    "CONTADOR": "Contador",
    "OPERADOR": "Operador de caixa",
}

CONFIG_FIELD_LABELS: dict[str, str] = {
    "nome_fantasia": "nome fantasia",
    "razao_social": "razão social",
    "cnpj": "CNPJ",
    "inscricao_estadual": "inscrição estadual",
    "uf": "UF",
    "municipio": "município",
    "endereco": "endereço",
    "telefone": "telefone",
    "regime_tributario": "regime tributário",
    "anexo_simples": "anexo do Simples",
    "rbt12_inicial": "faturamento 12m inicial",
    "margem_padrao_pct": "margem padrão",
    "dias_aviso_validade": "dias de aviso de validade",
    "fator_piso_promocao": "piso de promoção",
    "emitir_nfce_auto": "emissão automática de NFC-e",
    "imprimir_cupom_auto": "impressão automática",
    "focus_ambiente": "ambiente fiscal",
    "csc_id": "ID do CSC",
    "csc_token": "token CSC",
    "serie_nfce": "série NFC-e",
    "proximo_numero_nfce": "próximo nº NFC-e",
    "certificado_vencimento": "validade do certificado",
}


def _fmt_brl(val: Any) -> str:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return "R$ 0,00"
    neg = num < 0
    s = f"{abs(num):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"-R$ {s}" if neg else f"R$ {s}"


def _fmt_qty(val: Any) -> str:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    if abs(num - round(num)) < 1e-6:
        return str(int(round(num)))
    return f"{num:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def _fmt_pct(val: Any) -> str:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return f"{val}%"
    if abs(num - round(num)) < 1e-6:
        return f"{int(round(num))}%"
    return f"{num:.2f}".rstrip("0").rstrip(".").replace(".", ",") + "%"


def _role_label(role: Any) -> str:
    code = str(role or "").upper()
    return ROLE_LABELS.get(code, code or "usuário")


def _fmt_size_bytes(size: Any) -> str:
    try:
        b = int(size)
    except (TypeError, ValueError):
        return ""
    if b >= 1024 * 1024:
        return f"{b / (1024 * 1024):.1f} MB".replace(".", ",")
    if b >= 1024:
        return f"{max(1, round(b / 1024))} KB"
    return f"{b} bytes"


def format_audit_action(acao: str) -> str:
    code = (acao or "").strip().upper()
    if code in ACTION_LABELS:
        return ACTION_LABELS[code]
    return code.replace("_", " ").capitalize() if code else "Ação"


def format_audit_details(
    acao: str,
    raw_detalhes: str | dict[str, Any] | None,
    *,
    users_by_username: dict[str, str] | None = None,
    products_by_id: dict[int, str] | None = None,
) -> str:
    """Converte o JSON técnico de auditoria em uma frase natural em português."""
    users_map = users_by_username or {}
    products_map = products_by_id or {}

    data: dict[str, Any] | None = None
    if isinstance(raw_detalhes, dict):
        data = raw_detalhes
    elif isinstance(raw_detalhes, str):
        txt = raw_detalhes.strip()
        if not txt:
            return "Sem detalhes adicionais."
        if txt.startswith("{") and txt.endswith("}"):
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    data = parsed
            except (ValueError, TypeError):
                data = None
        if data is None:
            return txt
    else:
        return "Sem detalhes adicionais."

    code = (acao or "").strip().upper()

    if code == "LOGIN":
        uname = data.get("username") or ""
        full_name = users_map.get(uname)
        perfil = _role_label(data.get("role"))
        if full_name:
            return f"{full_name} entrou no sistema ({perfil})."
        return f"Entrou no sistema como {uname or 'usuário'} ({perfil})."

    if code == "CRIAR_USUARIO":
        novo = data.get("novo_usuario") or data.get("username") or ""
        nome_novo = users_map.get(novo)
        perfil = _role_label(data.get("role"))
        ident = f"{nome_novo} (@{novo})" if nome_novo else f"@{novo}"
        return f"Criou o usuário {ident} com perfil {perfil}."

    if code == "ATUALIZAR_USUARIO":
        uname = data.get("target_username") or ""
        nome_alvo = data.get("target_nome") or users_map.get(uname)
        ident = f"{nome_alvo} (@{uname})" if nome_alvo and uname else (nome_alvo or f"@{uname}")
        partes: list[str] = []
        if data.get("username_anterior"):
            partes.append(f"usuário alterado de @{data['username_anterior']} para @{uname}")
        if data.get("nome_anterior"):
            partes.append(f"nome alterado de {data['nome_anterior']} para {nome_alvo}")
        if data.get("role_novo"):
            partes.append(f"perfil alterado para {_role_label(data['role_novo'])}")
        if data.get("senha_alterada"):
            partes.append("senha redefinida")
        if data.get("ativo_novo") is True:
            partes.append("conta reativada")
        elif data.get("ativo_novo") is False:
            partes.append("conta desativada")
        if data.get("cartao_removido_por_perfil"):
            partes.append("cartão de gerente removido")
        resumo = ", ".join(partes) if partes else "dados atualizados"
        return f"Atualizou o cadastro de {ident}: {resumo}."

    if code == "CRIAR_CLIENTE":
        nome = data.get("nome") or "sem nome"
        cid = data.get("customer_id")
        return f"Cadastrou o cliente {nome}" + (f" (#{cid})." if cid else ".")

    if code == "CADASTRAR_FUNCIONARIO":
        nome = data.get("nome") or "funcionário"
        tipo = data.get("tipo") or ""
        sal = data.get("salario_bruto")
        extra = " · ".join(p for p in [tipo, _fmt_brl(sal) if sal is not None else ""] if p)
        return f"Cadastrou {nome}" + (f" ({extra})." if extra else ".")

    if code == "ATUALIZAR_FUNCIONARIO":
        nome = data.get("nome") or f"#{data.get('employee_id', '')}"
        ativo = data.get("ativo")
        status_txt = " (ativado)" if ativo is True else " (desativado)" if ativo is False else ""
        return f"Atualizou o cadastro de {nome}{status_txt}."

    if code == "ABERTURA_CAIXA":
        sid = data.get("sessao_id")
        val = _fmt_brl(data.get("valor_inicial", 0))
        return f"Abriu o caixa #{sid} com troco inicial de {val}."

    if code == "FECHAMENTO_CAIXA":
        sid = data.get("sessao_id")
        contado = _fmt_brl(data.get("valor_contado", 0))
        esperado = _fmt_brl(data.get("valor_esperado", 0))
        dif = float(data.get("diferenca", 0) or 0)
        if abs(dif) < 0.01:
            dif_txt = "caixa batido"
        elif dif < 0:
            dif_txt = f"falta de {_fmt_brl(abs(dif))}"
        else:
            dif_txt = f"sobra de {_fmt_brl(dif)}"
        qtd_v = data.get("quantidade_vendas")
        tot_v = data.get("total_vendas")
        resumo_v = f" · {qtd_v} venda(s) ({_fmt_brl(tot_v)})" if qtd_v is not None else ""
        return f"Fechou o caixa #{sid} — Contado: {contado}, esperado: {esperado} ({dif_txt}){resumo_v}."

    if code == "SANGRIA":
        val = _fmt_brl(data.get("valor", 0))
        sid = data.get("sessao_id")
        motivo = data.get("motivo") or ""
        base = f"Retirada (sangria) de {val} no caixa #{sid}" if sid else f"Retirada (sangria) de {val}"
        return f"{base} — Motivo: {motivo}." if motivo else f"{base}."

    if code == "SUPRIMENTO":
        val = _fmt_brl(data.get("valor", 0))
        sid = data.get("sessao_id")
        motivo = data.get("motivo") or ""
        base = f"Reforço (suprimento) de {val} no caixa #{sid}" if sid else f"Reforço (suprimento) de {val}"
        return f"{base} — Motivo: {motivo}." if motivo else f"{base}."

    if code == "CANCELAR_ITEM":
        pid = data.get("produto_id")
        nome_prod = data.get("produto_nome") or (products_map.get(int(pid)) if pid is not None else None) or f"Produto #{pid}"
        qty = data.get("quantidade")
        valor = data.get("valor_item")
        sale_id = data.get("sale_id")
        motivo = data.get("motivo") or ""
        detalhes_item = []
        if qty is not None and abs(float(qty) - 1.0) > 1e-6:
            detalhes_item.append(f"{_fmt_qty(qty)}x")
        if valor is not None:
            detalhes_item.append(_fmt_brl(valor))
        parenteses = f" ({' · '.join(detalhes_item)})" if detalhes_item else ""
        venda_txt = f" na venda #{sale_id}" if sale_id else ""
        motivo_txt = f" — Motivo: {motivo}" if motivo else ""
        return f"Item {nome_prod}{parenteses} cancelado{venda_txt}{motivo_txt}."

    if code == "CANCELAR_ITEM_CARRINHO":
        pid = data.get("produto_id")
        nome_prod = data.get("produto_nome") or (products_map.get(int(pid)) if pid is not None else None) or "Item"
        qty = data.get("quantidade")
        valor = data.get("valor_item")
        motivo = data.get("motivo") or ""
        detalhes_item = []
        if qty is not None and abs(float(qty) - 1.0) > 1e-6:
            detalhes_item.append(f"{_fmt_qty(qty)}x")
        if valor is not None:
            detalhes_item.append(_fmt_brl(valor))
        parenteses = f" ({' · '.join(detalhes_item)})" if detalhes_item else ""
        motivo_txt = f" — Motivo: {motivo}" if motivo else ""
        return f"Item {nome_prod}{parenteses} cancelado no caixa antes de finalizar{motivo_txt}."

    if code == "CANCELAR_CARRINHO":
        total = _fmt_brl(data.get("total", 0))
        qtd_itens = int(data.get("qtd_itens", 0) or 0)
        motivo = data.get("motivo") or ""
        itens = data.get("itens") or []
        itens_txt = ""
        if isinstance(itens, list) and itens:
            partes = []
            for it in itens[:4]:
                nm = it.get("produto_nome") or "Item"
                q = it.get("quantidade")
                v = it.get("valor")
                q_part = f"{_fmt_qty(q)}x " if q is not None and abs(float(q) - 1.0) > 1e-6 else ""
                v_part = f" ({_fmt_brl(v)})" if v is not None else ""
                partes.append(f"{q_part}{nm}{v_part}")
            if len(itens) > 4:
                partes.append(f"+{len(itens) - 4} item(ns)")
            itens_txt = f" — Itens: {', '.join(partes)}"
        motivo_txt = f" — Motivo: {motivo}" if motivo else ""
        return f"Venda no caixa cancelada ({qtd_itens} item(ns) · {total}){itens_txt}{motivo_txt}."

    if code == "ATUALIZAR_CARTAO_GERENTE":
        alvo = data.get("target_nome") or data.get("target_username") or "gerente"
        op = str(data.get("operacao") or "").upper()
        hint = data.get("card_hint")
        if op == "REMOVIDO":
            return f"Cartão de autorização de {alvo} removido."
        hint_txt = f" ({hint})" if hint else ""
        return f"Cartão de autorização de {alvo} cadastrado/atualizado{hint_txt}."

    if code == "CANCELAR_VENDA":
        sale_id = data.get("sale_id")
        total = _fmt_brl(data.get("total", 0))
        motivo = data.get("motivo") or ""
        itens = data.get("itens") or []
        itens_txt = ""
        if isinstance(itens, list) and itens:
            partes = []
            for it in itens[:4]:
                nm = it.get("produto_nome") or "Item"
                q = it.get("quantidade")
                v = it.get("valor")
                q_part = f"{_fmt_qty(q)}x " if q is not None and abs(float(q) - 1.0) > 1e-6 else ""
                v_part = f" ({_fmt_brl(v)})" if v is not None else ""
                partes.append(f"{q_part}{nm}{v_part}")
            if len(itens) > 4:
                partes.append(f"+{len(itens) - 4} item(ns)")
            itens_txt = f" — Itens: {', '.join(partes)}"
        motivo_txt = f" — Motivo: {motivo}" if motivo else ""
        return f"Venda #{sale_id} ({total}) cancelada{itens_txt}{motivo_txt}."

    if code == "DESCONTO_ACIMA_LIMITE":
        sale_id = data.get("sale_id")
        subtotal = float(data.get("subtotal", 0) or 0)
        total = float(data.get("total", 0) or 0)
        desc_geral_pct = float(data.get("desconto_geral_pct", 0) or 0)
        desc_geral_val = float(data.get("desconto_geral_valor", max(subtotal - total, 0)) or 0)
        itens_desc = data.get("itens_com_desconto") or []
        itens_resumo = data.get("itens_resumo") or []
        partes: list[str] = []

        if isinstance(itens_desc, list) and itens_desc:
            for it in itens_desc[:3]:
                nm = it.get("produto_nome") or "produto"
                dpct = it.get("desconto_pct")
                dval = it.get("desconto_valor")
                if dpct and dval:
                    partes.append(f"Desconto de {_fmt_pct(dpct)} ({_fmt_brl(dval)}) em {nm}")
                elif dval:
                    partes.append(f"Desconto de {_fmt_brl(dval)} em {nm}")
            if len(itens_desc) > 3:
                partes.append(f"+{len(itens_desc) - 3} item(ns) com desconto")

        if desc_geral_pct > 0:
            alvos = ""
            if isinstance(itens_resumo, list) and itens_resumo and not partes:
                if len(itens_resumo) == 1:
                    alvos = f" em {itens_resumo[0]}"
                else:
                    alvos = f" em {', '.join(itens_resumo[:3])}" + (f" (+{len(itens_resumo) - 3})" if len(itens_resumo) > 3 else "")
            partes.append(f"Desconto de {_fmt_pct(desc_geral_pct)} ({_fmt_brl(desc_geral_val)}){alvos}")

        if not partes:
            max_item_pct = float(data.get("max_desconto_item_pct", 0) or 0)
            partes.append(f"Desconto de {_fmt_pct(max_item_pct or desc_geral_pct)} ({_fmt_brl(max(subtotal - total, 0))})")

        venda_txt = f" na venda #{sale_id}" if sale_id else ""
        metodos = data.get("metodos_autorizacao") or []
        metodo_txt = ""
        if isinstance(metodos, list) and metodos:
            labels = []
            if "CARTAO" in metodos:
                labels.append("cartão do gerente")
            if "SENHA" in metodos:
                labels.append("login e senha")
            if labels:
                metodo_txt = f" · via {' e '.join(labels)}"
        return f"{'; '.join(partes)}{venda_txt} (de {_fmt_brl(subtotal)} para {_fmt_brl(total)}){metodo_txt}."

    if code == "ALTERACAO_PRECO":
        nome_prod = data.get("produto_nome") or f"Produto #{data.get('produto_id', '')}"
        ant = data.get("preco_anterior")
        novo = _fmt_brl(data.get("preco_novo", 0))
        custo = _fmt_brl(data.get("custo_atual", 0))
        abaixo = f" (⚠ abaixo do custo de {custo})" if data.get("abaixo_do_custo") else ""
        motivo = f" — Motivo: {data.get('motivo')}" if data.get("motivo") else ""
        if ant is not None:
            return f"Preço de {nome_prod} alterado de {_fmt_brl(ant)} para {novo}{abaixo}{motivo}."
        return f"Preço de {nome_prod} definido em {novo}{abaixo}{motivo}."

    if code == "AJUSTE_CUSTO":
        nome_prod = data.get("produto_nome") or f"Produto #{data.get('produto_id', '')}"
        ant = _fmt_brl(data.get("custo_anterior", 0))
        novo = _fmt_brl(data.get("custo_novo", 0))
        motivo = f" — Motivo: {data.get('motivo')}" if data.get("motivo") else ""
        return f"Custo médio de {nome_prod} ajustado manualmente de {ant} para {novo}{motivo}."

    if code == "ATUALIZAR_FISCAL_PRODUTO":
        nome_prod = data.get("produto_nome") or f"Produto #{data.get('produto_id', '')}"
        campos = ", ".join(data.get("campos") or [])
        depois = data.get("depois") or {}
        detalhe = f" (NCM: {depois.get('ncm') or '-'}, CEST: {depois.get('cest') or '-'})"
        return f"Campos fiscais de {nome_prod} atualizados ({campos}){detalhe}."

    if code == "DESATIVAR_PROMOCAO_LOTE":
        nome_prod = data.get("produto_nome") or f"Produto #{data.get('produto_id', '')}"
        lote = data.get("codigo_lote") or f"#{data.get('batch_id', '')}"
        return f"Promoção do lote {lote} de {nome_prod} encerrada (voltou ao preço normal)."

    if code == "AJUSTE_ESTOQUE":
        pid = data.get("produto_id")
        nome_prod = data.get("produto_nome") or (products_map.get(int(pid)) if pid is not None else None) or f"Produto #{pid}"
        qtd = float(data.get("quantidade_ajuste", 0) or 0)
        sinal = "+" if qtd > 0 else ""
        ant = _fmt_qty(data.get("estoque_anterior", 0))
        novo = _fmt_qty(data.get("estoque_novo", 0))
        motivo = data.get("motivo") or ""
        motivo_txt = f" — Motivo: {motivo}" if motivo else ""
        return f"Estoque de {nome_prod} ajustado em {sinal}{_fmt_qty(qtd)} (de {ant} para {novo}){motivo_txt}."

    if code == "DESCARTE_LOTE":
        nome_prod = data.get("produto_nome") or f"Produto #{data.get('produto_id', '')}"
        lote = data.get("codigo_lote") or f"#{data.get('batch_id', '')}"
        qtd = _fmt_qty(data.get("quantidade_descartada", 0))
        perda = _fmt_brl(data.get("valor_perda_custo", 0))
        motivo = data.get("motivo") or ""
        motivo_txt = f" — Motivo: {motivo}" if motivo else ""
        return f"Descartadas {qtd} un. de {nome_prod} (lote {lote}, perda de {perda}){motivo_txt}."

    if code == "APLICAR_PROMOCAO_LOTE":
        nome_prod = data.get("produto_nome") or f"Produto #{data.get('produto_id', '')}"
        preco = _fmt_brl(data.get("preco_promocional", 0))
        abaixo = " (abaixo do piso)" if data.get("abaixo_piso") else ""
        return f"Promoção aplicada em {nome_prod}: novo preço {preco}{abaixo}."

    if code == "IMPORTAR_NFE":
        num = data.get("numero") or ""
        forn = data.get("fornecedor") or "fornecedor"
        val = _fmt_brl(data.get("valor_total", 0))
        criados = int(data.get("itens_criados", 0) or 0)
        atualizados = int(data.get("itens_atualizados", 0) or 0)
        return f"NF-e #{num} de {forn} importada ({val} · {criados} novo(s), {atualizados} atualizado(s))."

    if code == "IMPORTAR_PLANILHA_ESTOQUE":
        criados = int(data.get("criados", 0) or 0)
        atualizados = int(data.get("atualizados", 0) or 0)
        total_it = int(data.get("total_itens", criados + atualizados) or 0)
        return f"Planilha importada com {total_it} item(ns) ({criados} novo(s), {atualizados} atualizado(s))."

    if code == "EMITIR_DOCUMENTO_FISCAL":
        modelo = "NFC-e" if str(data.get("modelo")) == "65" else "NF-e" if str(data.get("modelo")) == "55" else str(data.get("modelo") or "Nota")
        num = data.get("numero") or ""
        sale_id = data.get("sale_id")
        modo = data.get("modo") or ""
        modo_txt = " (simulador)" if str(modo).upper() == "SIMULADOR" else ""
        return f"{modelo} nº {num} emitida para a venda #{sale_id}{modo_txt}."

    if code == "CANCELAR_DOCUMENTO_FISCAL":
        ref = data.get("ref") or f"#{data.get('fiscal_id', '')}"
        just = data.get("justificativa") or ""
        return f"Nota fiscal {ref} cancelada" + (f" — Justificativa: {just}." if just else ".")

    if code == "INUTILIZAR_NUMERACAO_FISCAL":
        modelo = "NFC-e" if str(data.get("modelo")) == "65" else "NF-e"
        serie = data.get("serie")
        ni = data.get("numero_inicial")
        nf = data.get("numero_final")
        faixa = f"nº {ni}" if ni == nf else f"nº {ni} a {nf}"
        just = data.get("justificativa") or ""
        return f"Numeração {modelo} {faixa} (série {serie}) inutilizada" + (f" — Justificativa: {just}." if just else ".")

    if code == "ATUALIZAR_CONFIG_LOJA":
        campos = [CONFIG_FIELD_LABELS.get(k, k.replace("_", " ")) for k in data.keys()]
        if not campos:
            return "Configurações da loja salvas."
        resumo = ", ".join(campos[:5]) + (f" (+{len(campos) - 5})" if len(campos) > 5 else "")
        return f"Alterou configurações da loja: {resumo}."

    if code == "CRIAR_GRUPO_FISCAL":
        nome = data.get("nome") or "sem nome"
        cst = data.get("csosn_cst") or ""
        mono = " · monofásico" if data.get("monofasico") else ""
        return f"Criou o grupo fiscal \"{nome}\" (CSOSN/CST {cst}{mono})."

    if code == "APLICAR_GRUPO_FISCAL_MASSA":
        nome = data.get("grupo_nome") or f"#{data.get('grupo_id', '')}"
        qtd = data.get("produtos_atualizados", 0)
        return f"Aplicou o grupo fiscal \"{nome}\" em {qtd} produto(s)."

    if code == "LOGIN_FALHO":
        u_alvo = data.get("username") or "desconhecido"
        mot = data.get("motivo") or "Credenciais inválidas"
        tent = data.get("tentativas")
        bloq = " · conta bloqueada temporariamente" if data.get("bloqueado_ate") else ""
        return f"Tentativa de login negada para @{u_alvo} ({mot}" + (f", tentativa #{tent}" if tent else "") + f"){bloq}."

    if code in ("FECHAR_MES_CONTABIL", "REABRIR_MES_CONTABIL", "FECHAMENTO_CONTABIL_MES", "REABERTURA_CONTABIL_MES"):
        mes = int(data.get("mes", 0) or 0)
        ano = data.get("ano", "")
        comp = f"{mes:02d}/{ano}" if mes else str(ano)
        acao_txt = "fechada e travada" if data.get("fechado") else "reaberta"
        ajuste = data.get("ajuste_dre_valor")
        ajuste_txt = f" · ajuste DRE de {_fmt_brl(ajuste)}" if ajuste else ""
        com = data.get("comentario_contador")
        com_txt = f" — Motivo/obs.: {com}" if com else ""
        return f"Competência {comp} {acao_txt}{ajuste_txt}{com_txt}."

    if code == "BACKUP_SQLITE":
        arq = data.get("arquivo") or "backup.db"
        tam = _fmt_size_bytes(data.get("tamanho_bytes"))
        return f"Backup criado: {arq}" + (f" ({tam})." if tam else ".")

    if code == "SINCRONIZACAO_OFFLINE":
        qtd = int(data.get("sincronizadas", 0) or 0)
        tot = _fmt_brl(data.get("valor_total", 0))
        erros = int(data.get("com_erro", 0) or 0)
        err_txt = f" ({erros} com pendência)" if erros else ""
        return f"Sincronizou {qtd} venda(s) registrada(s) offline no caixa · Total: {tot}{err_txt}."

    # Fallback legível para qualquer outro evento estruturado (nunca exibir JSON bruto)
    pares = []
    for k, v in data.items():
        if v is None or v == "":
            continue
        label = k.replace("_", " ").capitalize()
        pares.append(f"{label}: {v}")
    return " · ".join(pares) if pares else "Ação registrada."


def serialize_audit_logs(db: Session, logs: list[AuditLog]) -> list[dict[str, Any]]:
    """Enriquece os registros de auditoria com nome completo dos usuários e texto legível."""
    if not logs:
        return []

    users = db.query(User.id, User.username, User.nome).all()
    users_by_id = {u.id: u.nome for u in users}
    users_by_username = {u.username: u.nome for u in users}

    products = db.query(Product.id, Product.nome).all()
    products_by_id = {p.id: p.nome for p in products}

    enriched: list[dict[str, Any]] = []
    for entry in logs:
        user_full = users_by_id.get(entry.user_id) if entry.user_id is not None else None
        if not user_full and entry.username:
            user_full = users_by_username.get(entry.username)
        auth_full = users_by_username.get(entry.autorizado_por) if entry.autorizado_por else None

        enriched.append(
            {
                "id": entry.id,
                "user_id": entry.user_id,
                "username": entry.username,
                "usuario_nome": user_full,
                "acao": entry.acao,
                "acao_legivel": format_audit_action(entry.acao),
                "detalhes": entry.detalhes,
                "detalhes_legiveis": format_audit_details(
                    entry.acao,
                    entry.detalhes,
                    users_by_username=users_by_username,
                    products_by_id=products_by_id,
                ),
                "autorizado_por": entry.autorizado_por,
                "autorizado_por_nome": auth_full,
                "data": entry.data,
            }
        )
    return enriched


def log_audit(
    db: Session,
    *,
    acao: str,
    detalhes: dict[str, Any] | str,
    user_id: int | None = None,
    username: str | None = None,
    autorizado_por: str | None = None,
) -> AuditLog:
    """Registra um evento imutável na trilha de auditoria."""
    detalhes_str = json.dumps(detalhes, ensure_ascii=False, default=str) if isinstance(detalhes, dict) else str(detalhes)
    entry = AuditLog(
        user_id=user_id,
        username=username,
        acao=acao,
        detalhes=detalhes_str,
        autorizado_por=autorizado_por,
        data=datetime.now(),
    )
    db.add(entry)
    db.flush()
    return entry


def list_audit_logs(
    db: Session,
    *,
    data_inicio: date | None = None,
    data_fim: date | None = None,
    acao: str | None = None,
    user_id: int | None = None,
    limit: int = 500,
) -> list[AuditLog]:
    """Lista registros de auditoria filtrados por período, ação e usuário."""
    query = db.query(AuditLog)
    if data_inicio is not None:
        query = query.filter(AuditLog.data >= datetime.combine(data_inicio, time.min))
    if data_fim is not None:
        query = query.filter(AuditLog.data <= datetime.combine(data_fim, time.max))
    if acao:
        query = query.filter(AuditLog.acao == acao)
    if user_id is not None:
        query = query.filter(AuditLog.user_id == user_id)
    return query.order_by(AuditLog.data.desc(), AuditLog.id.desc()).limit(limit).all()


def create_sqlite_backup(
    db_path: Path | None = None,
    backups_dir: Path | None = None,
) -> dict[str, Any]:
    """Cria cópia segura online do banco SQLite usando sqlite3.Connection.backup."""
    ensure_directories()
    source_path = Path(db_path) if db_path is not None else DB_PATH
    target_dir = Path(backups_dir) if backups_dir is not None else BACKUPS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    filename = f"backup_{timestamp}.db"
    dest_path = target_dir / filename
    counter = 1
    while dest_path.exists():
        filename = f"backup_{timestamp}_{counter}.db"
        dest_path = target_dir / filename
        counter += 1

    src_conn = sqlite3.connect(str(source_path))
    dst_conn = sqlite3.connect(str(dest_path))
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    return {
        "arquivo": filename,
        "caminho": str(dest_path),
        "tamanho_bytes": dest_path.stat().st_size,
        "data": datetime.now().isoformat(),
    }
