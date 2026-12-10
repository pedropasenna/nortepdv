"""Motor de Impostos Próprio (Seção 7): MEI, Simples Nacional (Anexos I-V), Lucro Presumido e Lucro Real."""

from __future__ import annotations

from typing import Any


class TaxCalculator:
    """Calcula estimativas tributárias nos regimes brasileiros para apoio gerencial."""

    AVISO_CONTADOR: str = (
        "AVISO: Cálculo estimativo para apoio gerencial. "
        "Valide obrigatoriamente com um contador habilitado antes de qualquer recolhimento oficial."
    )

    # Salário mínimo de referência para DAS-MEI (5% INSS)
    SALARIO_MINIMO_REF: float = 1518.00
    MEI_LIMITE_ANUAL: float = 81000.00
    SIMPLES_LIMITE_ANUAL: float = 4800000.00

    # Tabelas oficiais do Simples Nacional (LC 123/2006): (teto_rbt12, aliquota_nominal, parcela_deduzir)
    TABELAS_SIMPLES: dict[str, list[tuple[float, float, float]]] = {
        "I": [
            (180_000.0, 0.040, 0.0),
            (360_000.0, 0.073, 5_940.0),
            (720_000.0, 0.095, 13_860.0),
            (1_800_000.0, 0.107, 22_500.0),
            (3_600_000.0, 0.143, 87_300.0),
            (4_800_000.0, 0.190, 378_000.0),
        ],
        "II": [
            (180_000.0, 0.045, 0.0),
            (360_000.0, 0.078, 5_940.0),
            (720_000.0, 0.100, 13_860.0),
            (1_800_000.0, 0.112, 22_500.0),
            (3_600_000.0, 0.147, 85_500.0),
            (4_800_000.0, 0.300, 720_000.0),
        ],
        "III": [
            (180_000.0, 0.060, 0.0),
            (360_000.0, 0.112, 9_360.0),
            (720_000.0, 0.135, 17_640.0),
            (1_800_000.0, 0.160, 35_640.0),
            (3_600_000.0, 0.210, 125_640.0),
            (4_800_000.0, 0.330, 648_000.0),
        ],
        "IV": [
            (180_000.0, 0.045, 0.0),
            (360_000.0, 0.090, 8_100.0),
            (720_000.0, 0.102, 12_420.0),
            (1_800_000.0, 0.140, 39_780.0),
            (3_600_000.0, 0.220, 183_780.0),
            (4_800_000.0, 0.330, 828_000.0),
        ],
        "V": [
            (180_000.0, 0.155, 0.0),
            (360_000.0, 0.180, 4_500.0),
            (720_000.0, 0.195, 9_900.0),
            (1_800_000.0, 0.205, 17_100.0),
            (3_600_000.0, 0.230, 62_100.0),
            (4_800_000.0, 0.305, 540_000.0),
        ],
    }

    def calcular_mei(self, receita_mes: float, atividade: str = "COMERCIO") -> dict[str, Any]:
        """Calcula DAS-MEI fixo mensal conforme atividade (COMERCIO, SERVICOS, COMERCIO_SERVICOS)."""
        ativ = atividade.strip().upper()
        inss = round(self.SALARIO_MINIMO_REF * 0.05, 2)
        icms = 1.00 if ativ in ("COMERCIO", "INDUSTRIA", "COMERCIO_SERVICOS", "AMBOS") else 0.0
        iss = 5.00 if ativ in ("SERVICOS", "SERVICO", "COMERCIO_SERVICOS", "AMBOS") else 0.0
        if icms == 0.0 and iss == 0.0:
            icms = 1.00

        imposto = round(inss + icms + iss, 2)
        aliquota = round((imposto / receita_mes) * 100.0, 4) if receita_mes > 0 else 0.0
        excede_limite = (receita_mes * 12) > self.MEI_LIMITE_ANUAL

        memoria = (
            f"DAS-MEI ({ativ}): INSS (5% de R$ {self.SALARIO_MINIMO_REF:.2f}) = R$ {inss:.2f} "
            f"+ ICMS R$ {icms:.2f} + ISS R$ {iss:.2f} = R$ {imposto:.2f}."
        )
        if excede_limite:
            memoria += f" Atenção: projeção anual R$ {receita_mes * 12:,.2f} excede o teto MEI (R$ {self.MEI_LIMITE_ANUAL:,.2f})."

        return {
            "regime": "MEI",
            "imposto": imposto,
            "detalhamento": {
                "inss": inss,
                "icms": icms,
                "iss": iss,
                "excede_limite_anual": excede_limite,
                "limite_anual": self.MEI_LIMITE_ANUAL,
            },
            "base_calculo": round(receita_mes, 2),
            "aliquota": aliquota,
            "memoria": memoria,
            "aviso_contador": self.AVISO_CONTADOR,
        }

    def calcular_simples(self, faturamento_12m: float, anexo: str, receita_mes: float) -> dict[str, Any]:
        """Calcula DAS do Simples Nacional (Anexos I a V) com alíquota efetiva e parcela a deduzir."""
        anexo_key = anexo.strip().upper().replace("ANEXO ", "")
        if anexo_key not in self.TABELAS_SIMPLES:
            raise ValueError(f"Anexo inválido '{anexo}'. Use I, II, III, IV ou V.")

        tabela = self.TABELAS_SIMPLES[anexo_key]
        rbt12 = max(0.0, float(faturamento_12m))
        receita = max(0.0, float(receita_mes))

        faixa_idx = len(tabela)
        aliq_nominal, parcela_deduzir, teto_faixa = tabela[-1][1], tabela[-1][2], tabela[-1][0]
        for idx, (teto, aliq, pd) in enumerate(tabela, start=1):
            if rbt12 <= teto:
                faixa_idx = idx
                aliq_nominal = aliq
                parcela_deduzir = pd
                teto_faixa = teto
                break

        if rbt12 <= 0:
            aliquota_efetiva = aliq_nominal
        else:
            aliquota_efetiva = max(0.0, ((rbt12 * aliq_nominal) - parcela_deduzir) / rbt12)

        imposto = round(receita * aliquota_efetiva, 2)
        aliq_efetiva_pct = round(aliquota_efetiva * 100.0, 4)

        memoria = (
            f"Simples Nacional Anexo {anexo_key} (Faixa {faixa_idx}, até R$ {teto_faixa:,.2f}): "
            f"RBT12 = R$ {rbt12:,.2f}, Alíquota Nominal = {aliq_nominal * 100:.2f}%, "
            f"Parcela a Deduzir = R$ {parcela_deduzir:,.2f}. "
            f"Alíquota Efetiva = (({rbt12:.2f} * {aliq_nominal:.4f}) - {parcela_deduzir:.2f}) / {max(rbt12, 1):.2f} "
            f"= {aliq_efetiva_pct:.4f}%. DAS = R$ {receita:.2f} * {aliq_efetiva_pct:.4f}% = R$ {imposto:.2f}."
        )
        if rbt12 > self.SIMPLES_LIMITE_ANUAL:
            memoria += f" Atenção: RBT12 excede o teto do Simples Nacional (R$ {self.SIMPLES_LIMITE_ANUAL:,.2f})."

        return {
            "regime": f"SIMPLES_ANEXO_{anexo_key}",
            "imposto": imposto,
            "detalhamento": {
                "anexo": anexo_key,
                "faixa": faixa_idx,
                "rbt12": round(rbt12, 2),
                "aliquota_nominal_pct": round(aliq_nominal * 100.0, 2),
                "parcela_deduzir": parcela_deduzir,
                "aliquota_efetiva_pct": aliq_efetiva_pct,
                "excede_teto_simples": rbt12 > self.SIMPLES_LIMITE_ANUAL,
            },
            "base_calculo": round(receita, 2),
            "aliquota": aliq_efetiva_pct,
            "memoria": memoria,
            "aviso_contador": self.AVISO_CONTADOR,
        }

    def calcular_presumido(self, receita_mes: float, atividade: str = "COMERCIO") -> dict[str, Any]:
        """Calcula tributos federais no Lucro Presumido (IRPJ 15%+10%, CSLL 9%, PIS 0.65%, COFINS 3%)."""
        ativ = atividade.strip().upper()
        receita = max(0.0, float(receita_mes))

        if ativ in ("SERVICOS", "SERVICO"):
            presuncao_irpj = 0.32
            presuncao_csll = 0.32
        else:  # COMERCIO / INDUSTRIA
            presuncao_irpj = 0.08
            presuncao_csll = 0.12

        base_irpj = round(receita * presuncao_irpj, 2)
        base_csll = round(receita * presuncao_csll, 2)

        irpj_normal = round(base_irpj * 0.15, 2)
        excedente_adicional = max(0.0, round(base_irpj - 20_000.0, 2))
        irpj_adicional = round(excedente_adicional * 0.10, 2)
        irpj_total = round(irpj_normal + irpj_adicional, 2)

        csll = round(base_csll * 0.09, 2)
        pis = round(receita * 0.0065, 2)
        cofins = round(receita * 0.03, 2)

        imposto = round(irpj_total + csll + pis + cofins, 2)
        aliquota_efetiva_pct = round((imposto / receita) * 100.0, 4) if receita > 0 else 0.0

        memoria = (
            f"Lucro Presumido ({ativ}): Base IRPJ ({presuncao_irpj * 100:.0f}%) = R$ {base_irpj:.2f} "
            f"-> IRPJ 15% (R$ {irpj_normal:.2f}) + Adicional 10% sobre excedente de R$ 20.000 (R$ {irpj_adicional:.2f}); "
            f"Base CSLL ({presuncao_csll * 100:.0f}%) = R$ {base_csll:.2f} -> CSLL 9% (R$ {csll:.2f}); "
            f"PIS 0,65% = R$ {pis:.2f}; COFINS 3,00% = R$ {cofins:.2f}. Total = R$ {imposto:.2f}."
        )

        return {
            "regime": "LUCRO_PRESUMIDO",
            "imposto": imposto,
            "detalhamento": {
                "atividade": ativ,
                "presuncao_irpj_pct": round(presuncao_irpj * 100.0, 2),
                "presuncao_csll_pct": round(presuncao_csll * 100.0, 2),
                "base_irpj": base_irpj,
                "base_csll": base_csll,
                "irpj_normal": irpj_normal,
                "irpj_adicional": irpj_adicional,
                "irpj_total": irpj_total,
                "csll": csll,
                "pis": pis,
                "cofins": cofins,
            },
            "base_calculo": round(receita, 2),
            "aliquota": aliquota_efetiva_pct,
            "memoria": memoria,
            "aviso_contador": self.AVISO_CONTADOR,
        }

    def calcular_real(
        self,
        receita_mes: float,
        despesas_dedutiveis: float = 0.0,
        creditos_pis_cofins: float = 0.0,
    ) -> dict[str, Any]:
        """Calcula tributos federais no Lucro Real (IRPJ 15%+10%, CSLL 9%, PIS 1.65%, COFINS 7.60% menos créditos)."""
        receita = max(0.0, float(receita_mes))
        despesas = max(0.0, float(despesas_dedutiveis))
        creditos = max(0.0, float(creditos_pis_cofins))

        lucro_real = max(0.0, round(receita - despesas, 2))
        irpj_normal = round(lucro_real * 0.15, 2)
        excedente_adicional = max(0.0, round(lucro_real - 20_000.0, 2))
        irpj_adicional = round(excedente_adicional * 0.10, 2)
        irpj_total = round(irpj_normal + irpj_adicional, 2)

        csll = round(lucro_real * 0.09, 2)

        pis_bruto = round(receita * 0.0165, 2)
        cofins_bruto = round(receita * 0.0760, 2)
        pis_cofins_liquido = max(0.0, round((pis_bruto + cofins_bruto) - creditos, 2))

        imposto = round(irpj_total + csll + pis_cofins_liquido, 2)
        aliquota_efetiva_pct = round((imposto / receita) * 100.0, 4) if receita > 0 else 0.0

        memoria = (
            f"Lucro Real: Lucro Tributável = R$ {receita:.2f} - R$ {despesas:.2f} = R$ {lucro_real:.2f}; "
            f"IRPJ 15% (R$ {irpj_normal:.2f}) + Adicional 10% (R$ {irpj_adicional:.2f}); "
            f"CSLL 9% = R$ {csll:.2f}; PIS 1,65% (R$ {pis_bruto:.2f}) + COFINS 7,60% (R$ {cofins_bruto:.2f}) "
            f"- Créditos (R$ {creditos:.2f}) = R$ {pis_cofins_liquido:.2f}. Total = R$ {imposto:.2f}."
        )

        return {
            "regime": "LUCRO_REAL",
            "imposto": imposto,
            "detalhamento": {
                "lucro_tributavel": lucro_real,
                "despesas_dedutiveis": round(despesas, 2),
                "irpj_normal": irpj_normal,
                "irpj_adicional": irpj_adicional,
                "irpj_total": irpj_total,
                "csll": csll,
                "pis_bruto": pis_bruto,
                "cofins_bruto": cofins_bruto,
                "creditos_pis_cofins": round(creditos, 2),
                "pis_cofins_liquido": pis_cofins_liquido,
            },
            "base_calculo": lucro_real,
            "aliquota": aliquota_efetiva_pct,
            "memoria": memoria,
            "aviso_contador": self.AVISO_CONTADOR,
        }

    def comparar_regimes(
        self,
        *,
        receita_mes: float,
        faturamento_12m: float,
        anexo: str = "I",
        atividade: str = "COMERCIO",
        despesas_dedutiveis: float = 0.0,
        creditos_pis_cofins: float = 0.0,
    ) -> dict[str, Any]:
        """Compara MEI (se elegível), Simples Nacional, Lucro Presumido e Lucro Real."""
        resultados: list[dict[str, Any]] = []

        mei = self.calcular_mei(receita_mes=receita_mes, atividade=atividade)
        mei_elegivel = (faturamento_12m <= self.MEI_LIMITE_ANUAL) and ((receita_mes * 12) <= self.MEI_LIMITE_ANUAL)
        mei["elegivel"] = mei_elegivel
        resultados.append(mei)

        simples = self.calcular_simples(faturamento_12m=faturamento_12m, anexo=anexo, receita_mes=receita_mes)
        simples["elegivel"] = faturamento_12m <= self.SIMPLES_LIMITE_ANUAL
        resultados.append(simples)

        presumido = self.calcular_presumido(receita_mes=receita_mes, atividade=atividade)
        presumido["elegivel"] = True
        resultados.append(presumido)

        real = self.calcular_real(
            receita_mes=receita_mes,
            despesas_dedutiveis=despesas_dedutiveis,
            creditos_pis_cofins=creditos_pis_cofins,
        )
        real["elegivel"] = True
        resultados.append(real)

        elegiveis = [r for r in resultados if r["elegivel"]]
        melhor = min(elegiveis, key=lambda r: r["imposto"])
        pior = max(elegiveis, key=lambda r: r["imposto"])

        return {
            "melhor_regime": melhor["regime"],
            "menor_imposto": melhor["imposto"],
            "economia_maxima_mensal": round(pior["imposto"] - melhor["imposto"], 2),
            "comparativo": sorted(resultados, key=lambda r: (not r["elegivel"], r["imposto"])),
            "aviso_contador": self.AVISO_CONTADOR,
        }
