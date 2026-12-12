"""Motor de Impostos Próprio (Seção 7): MEI, Simples Nacional (Anexos I-V), Lucro Presumido e Lucro Real."""

from __future__ import annotations

from datetime import date
from typing import Any


class TaxCalculator:
    """Calcula estimativas tributárias nos regimes brasileiros para apoio gerencial."""

    AVISO_CONTADOR: str = (
        "AVISO: Cálculo estimativo para apoio gerencial. "
        "Valide obrigatoriamente com um contador habilitado antes de qualquer recolhimento oficial."
    )

    # Tabela anual de salário mínimo oficial para DAS-MEI (5% INSS)
    SALARIO_MINIMO_POR_ANO: dict[int, float] = {
        2024: 1412.00,
        2025: 1518.00,
        2026: 1621.00,
        2027: 1710.00,
    }
    SALARIO_MINIMO_REF: float = 1621.00
    MEI_LIMITE_ANUAL: float = 81000.00
    SIMPLES_LIMITE_ANUAL: float = 4800000.00

    # Repartição oficial de tributos do Simples Nacional (LC 123/2006) por Anexo e Faixa (1..6)
    # Chaves: irpj, csll, cofins, pis, cpp, icms, ipi, iss (em fração decimal, soma = 1.0)
    REPARTICAO_SIMPLES: dict[str, list[dict[str, float]]] = {
        "I": [
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1274, "pis": 0.0276, "cpp": 0.415, "icms": 0.340},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1274, "pis": 0.0276, "cpp": 0.415, "icms": 0.340},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1274, "pis": 0.0276, "cpp": 0.420, "icms": 0.335},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1274, "pis": 0.0276, "cpp": 0.420, "icms": 0.335},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1274, "pis": 0.0276, "cpp": 0.420, "icms": 0.335},
            {"irpj": 0.135, "csll": 0.100, "cofins": 0.2827, "pis": 0.0613, "cpp": 0.421, "icms": 0.000},
        ],
        "II": [
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1151, "pis": 0.0249, "cpp": 0.375, "ipi": 0.075, "icms": 0.320},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1151, "pis": 0.0249, "cpp": 0.375, "ipi": 0.075, "icms": 0.320},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1151, "pis": 0.0249, "cpp": 0.375, "ipi": 0.075, "icms": 0.320},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1151, "pis": 0.0249, "cpp": 0.375, "ipi": 0.075, "icms": 0.320},
            {"irpj": 0.055, "csll": 0.035, "cofins": 0.1151, "pis": 0.0249, "cpp": 0.375, "ipi": 0.075, "icms": 0.320},
            {"irpj": 0.085, "csll": 0.075, "cofins": 0.2096, "pis": 0.0454, "cpp": 0.235, "ipi": 0.350, "icms": 0.000},
        ],
        "III": [
            {"irpj": 0.040, "csll": 0.035, "cofins": 0.1282, "pis": 0.0278, "cpp": 0.434, "iss": 0.335},
            {"irpj": 0.040, "csll": 0.035, "cofins": 0.1405, "pis": 0.0305, "cpp": 0.434, "iss": 0.320},
            {"irpj": 0.040, "csll": 0.035, "cofins": 0.1364, "pis": 0.0296, "cpp": 0.434, "iss": 0.325},
            {"irpj": 0.040, "csll": 0.035, "cofins": 0.1364, "pis": 0.0296, "cpp": 0.434, "iss": 0.325},
            {"irpj": 0.040, "csll": 0.035, "cofins": 0.1282, "pis": 0.0278, "cpp": 0.434, "iss": 0.335},
            {"irpj": 0.350, "csll": 0.150, "cofins": 0.1603, "pis": 0.0347, "cpp": 0.305, "iss": 0.000},
        ],
        "IV": [
            {"irpj": 0.188, "csll": 0.152, "cofins": 0.1767, "pis": 0.0383, "cpp": 0.000, "iss": 0.445},
            {"irpj": 0.198, "csll": 0.152, "cofins": 0.2055, "pis": 0.0445, "cpp": 0.000, "iss": 0.400},
            {"irpj": 0.208, "csll": 0.152, "cofins": 0.1973, "pis": 0.0427, "cpp": 0.000, "iss": 0.400},
            {"irpj": 0.178, "csll": 0.192, "cofins": 0.1890, "pis": 0.0410, "cpp": 0.000, "iss": 0.400},
            {"irpj": 0.188, "csll": 0.192, "cofins": 0.1808, "pis": 0.0392, "cpp": 0.000, "iss": 0.400},
            {"irpj": 0.535, "csll": 0.215, "cofins": 0.2055, "pis": 0.0445, "cpp": 0.000, "iss": 0.000},
        ],
        "V": [
            {"irpj": 0.250, "csll": 0.150, "cofins": 0.1410, "pis": 0.0305, "cpp": 0.2885, "iss": 0.140},
            {"irpj": 0.230, "csll": 0.150, "cofins": 0.1410, "pis": 0.0305, "cpp": 0.2785, "iss": 0.170},
            {"irpj": 0.240, "csll": 0.150, "cofins": 0.1492, "pis": 0.0323, "cpp": 0.2385, "iss": 0.190},
            {"irpj": 0.210, "csll": 0.150, "cofins": 0.1574, "pis": 0.0341, "cpp": 0.2385, "iss": 0.210},
            {"irpj": 0.230, "csll": 0.125, "cofins": 0.1410, "pis": 0.0305, "cpp": 0.2385, "iss": 0.235},
            {"irpj": 0.350, "csll": 0.155, "cofins": 0.1644, "pis": 0.0356, "cpp": 0.2950, "iss": 0.000},
        ],
    }

    @classmethod
    def get_salario_minimo(cls, ano: int | None = None) -> float:
        target = ano or date.today().year
        if target in cls.SALARIO_MINIMO_POR_ANO:
            return cls.SALARIO_MINIMO_POR_ANO[target]
        max_ano = max(cls.SALARIO_MINIMO_POR_ANO.keys())
        min_ano = min(cls.SALARIO_MINIMO_POR_ANO.keys())
        return cls.SALARIO_MINIMO_POR_ANO[max_ano if target > max_ano else min_ano]

    @classmethod
    def get_simples_reparticao(cls, anexo: str, faixa: int) -> dict[str, float]:
        anexo_key = anexo.strip().upper().replace("ANEXO ", "")
        faixas = cls.REPARTICAO_SIMPLES.get(anexo_key) or cls.REPARTICAO_SIMPLES["I"]
        idx = max(0, min(len(faixas) - 1, int(faixa) - 1))
        return dict(faixas[idx])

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

    def calcular_mei(self, receita_mes: float, atividade: str = "COMERCIO", ano: int | None = None) -> dict[str, Any]:
        """Calcula DAS-MEI fixo mensal usando a tabela anual do salário mínimo."""
        ativ = atividade.strip().upper()
        ano_ref = ano or date.today().year
        sal_min = self.get_salario_minimo(ano_ref)
        inss = round(sal_min * 0.05, 2)
        icms = 1.00 if ativ in ("COMERCIO", "INDUSTRIA", "COMERCIO_SERVICOS", "AMBOS") else 0.0
        iss = 5.00 if ativ in ("SERVICOS", "SERVICO", "COMERCIO_SERVICOS", "AMBOS") else 0.0
        if icms == 0.0 and iss == 0.0:
            icms = 1.00

        imposto = round(inss + icms + iss, 2)
        aliquota = round((imposto / receita_mes) * 100.0, 4) if receita_mes > 0 else 0.0
        excede_limite = (receita_mes * 12) > self.MEI_LIMITE_ANUAL

        memoria = (
            f"DAS-MEI {ano_ref} ({ativ}): INSS (5% de R$ {sal_min:.2f}) = R$ {inss:.2f} "
            f"+ ICMS R$ {icms:.2f} + ISS R$ {iss:.2f} = R$ {imposto:.2f}."
        )
        if excede_limite:
            memoria += f" Atenção: projeção anual R$ {receita_mes * 12:,.2f} excede o teto MEI (R$ {self.MEI_LIMITE_ANUAL:,.2f})."

        return {
            "regime": "MEI",
            "imposto": imposto,
            "detalhamento": {
                "ano_referencia": ano_ref,
                "salario_minimo": sal_min,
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

    def calcular_presumido(
        self,
        receita_mes: float,
        atividade: str = "COMERCIO",
        *,
        incluir_icms_e_inss: bool = False,
        folha_mensal: float = 0.0,
        aliquota_icms_liquida_pct: float = 6.0,
        pct_monofasico_zero: float = 0.0,
        pct_st: float = 0.0,
    ) -> dict[str, Any]:
        """Calcula tributos no Lucro Presumido (IRPJ 15%+10% trimestral/equiv., CSLL 9%, PIS 0.65%, COFINS 3% + opcional ICMS e INSS patronal)."""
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
        # Adicional 10% incide sobre lucro presumido > R$ 60.000/trimestre (equivalente mensal R$ 20.000)
        excedente_adicional = max(0.0, round(base_irpj - 20_000.0, 2))
        irpj_adicional = round(excedente_adicional * 0.10, 2)
        irpj_total = round(irpj_normal + irpj_adicional, 2)

        icms_est = 0.0
        inss_patronal_est = 0.0
        if incluir_icms_e_inss:
            if ativ not in ("SERVICOS", "SERVICO"):
                fator_icms = max(0.0, 1.0 - max(0.0, min(1.0, pct_st)))
                icms_est = round(receita * fator_icms * (max(0.0, aliquota_icms_liquida_pct) / 100.0), 2)
            # INSS Patronal 20% + RAT 2% + Terceiros 5,8% = 27,8% sobre folha (incluído no DAS no Simples)
            inss_patronal_est = round(max(0.0, folha_mensal) * 0.278, 2)

        csll = round(base_csll * 0.09, 2)
        fator_pis_cofins = max(0.0, 1.0 - max(0.0, min(1.0, pct_monofasico_zero)))
        # Tema 69 STF (RE 574.706 / IN RFB 2.121/2022): exclui ICMS destacado proporcional à parcela tributada de PIS/COFINS
        fator_icms_tema69 = max(0.0, 1.0 - max(0.0, min(1.0, pct_st))) if ativ not in ("SERVICOS", "SERVICO") else 0.0
        icms_exclusao_tema69 = round(receita * fator_pis_cofins * fator_icms_tema69 * (max(0.0, aliquota_icms_liquida_pct) / 100.0), 2) if incluir_icms_e_inss else 0.0
        base_pis_cofins = round(max(0.0, receita * fator_pis_cofins - icms_exclusao_tema69), 2)
        pis = round(base_pis_cofins * 0.0065, 2)
        cofins = round(base_pis_cofins * 0.03, 2)

        imposto = round(irpj_total + csll + pis + cofins + icms_est + inss_patronal_est, 2)
        aliquota_efetiva_pct = round((imposto / receita) * 100.0, 4) if receita > 0 else 0.0

        extras_txt = ""
        if incluir_icms_e_inss:
            extras_txt = (
                f" + ICMS líquido est. ({aliquota_icms_liquida_pct:.1f}% s/ parcela sem ST) = R$ {icms_est:.2f}"
                f" + INSS Patronal/RAT/Terceiros (27,8% s/ folha R$ {folha_mensal:.2f}) = R$ {inss_patronal_est:.2f}"
            )

        memoria = (
            f"Lucro Presumido ({ativ}): Base IRPJ ({presuncao_irpj * 100:.0f}%) = R$ {base_irpj:.2f} "
            f"-> IRPJ 15% (R$ {irpj_normal:.2f}) + Adicional 10% (limite R$ 60.000/trimestre · R$ 20.000/mês) = R$ {irpj_adicional:.2f}; "
            f"Base CSLL ({presuncao_csll * 100:.0f}%) = R$ {base_csll:.2f} -> CSLL 9% (R$ {csll:.2f}); "
            f"PIS 0,65% = R$ {pis:.2f}; COFINS 3,00% = R$ {cofins:.2f}{extras_txt}. Total = R$ {imposto:.2f}."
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
                "base_pis_cofins": base_pis_cofins,
                "irpj_normal": irpj_normal,
                "irpj_adicional": irpj_adicional,
                "irpj_total": irpj_total,
                "csll": csll,
                "pis": pis,
                "cofins": cofins,
                "icms_estimado": icms_est,
                "inss_patronal_rat_terceiros": inss_patronal_est,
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
        *,
        base_compras_creditaveis: float | None = None,
        incluir_icms_e_inss: bool = False,
        folha_mensal: float = 0.0,
        aliquota_icms_liquida_pct: float = 6.0,
        pct_monofasico_zero: float = 0.0,
        pct_st: float = 0.0,
    ) -> dict[str, Any]:
        """Calcula tributos no Lucro Real (IRPJ 15%+10%, CSLL 9%, PIS 1.65%, COFINS 7.60% menos créditos + opcional ICMS/INSS patronal)."""
        receita = max(0.0, float(receita_mes))
        despesas = max(0.0, float(despesas_dedutiveis))

        # Se informada a base de compras com crédito, calcula 9,25% sobre ela (1,65% PIS + 7,60% COFINS)
        if base_compras_creditaveis is not None:
            creditos = round(max(0.0, float(base_compras_creditaveis)) * 0.0925, 2)
        else:
            creditos = max(0.0, float(creditos_pis_cofins))

        icms_est = 0.0
        inss_patronal_est = 0.0
        if incluir_icms_e_inss:
            fator_icms = max(0.0, 1.0 - max(0.0, min(1.0, pct_st)))
            icms_est = round(receita * fator_icms * (max(0.0, aliquota_icms_liquida_pct) / 100.0), 2)
            inss_patronal_est = round(max(0.0, folha_mensal) * 0.278, 2)

        # INSS patronal e ICMS são dedutíveis na apuração do Lucro Real
        despesas_totais = round(despesas + (inss_patronal_est if incluir_icms_e_inss else 0.0) + (icms_est if incluir_icms_e_inss else 0.0), 2)
        lucro_real = max(0.0, round(receita - despesas_totais, 2))
        irpj_normal = round(lucro_real * 0.15, 2)
        excedente_adicional = max(0.0, round(lucro_real - 20_000.0, 2))
        irpj_adicional = round(excedente_adicional * 0.10, 2)
        irpj_total = round(irpj_normal + irpj_adicional, 2)

        csll = round(lucro_real * 0.09, 2)

        fator_pis_cofins = max(0.0, 1.0 - max(0.0, min(1.0, pct_monofasico_zero)))
        fator_icms_tema69 = max(0.0, 1.0 - max(0.0, min(1.0, pct_st)))
        icms_exclusao_tema69 = round(receita * fator_pis_cofins * fator_icms_tema69 * (max(0.0, aliquota_icms_liquida_pct) / 100.0), 2) if incluir_icms_e_inss else 0.0
        base_pis_cofins = round(max(0.0, receita * fator_pis_cofins - icms_exclusao_tema69), 2)
        pis_bruto = round(base_pis_cofins * 0.0165, 2)
        cofins_bruto = round(base_pis_cofins * 0.0760, 2)
        pis_cofins_liquido = max(0.0, round((pis_bruto + cofins_bruto) - creditos, 2))

        imposto = round(irpj_total + csll + pis_cofins_liquido + icms_est + inss_patronal_est, 2)
        aliquota_efetiva_pct = round((imposto / receita) * 100.0, 4) if receita > 0 else 0.0

        extras_txt = ""
        if incluir_icms_e_inss:
            extras_txt = (
                f" + ICMS líquido est. = R$ {icms_est:.2f} + INSS Patronal/RAT/Terceiros (27,8%) = R$ {inss_patronal_est:.2f}"
            )
        cred_txt = (
            f"Créditos 9,25% s/ R$ {float(base_compras_creditaveis):.2f} = R$ {creditos:.2f}"
            if base_compras_creditaveis is not None
            else f"Créditos = R$ {creditos:.2f}"
        )

        memoria = (
            f"Lucro Real: Lucro Tributável = R$ {receita:.2f} - R$ {despesas_totais:.2f} = R$ {lucro_real:.2f}; "
            f"IRPJ 15% (R$ {irpj_normal:.2f}) + Adicional 10% (R$ {irpj_adicional:.2f}); "
            f"CSLL 9% = R$ {csll:.2f}; PIS 1,65% (R$ {pis_bruto:.2f}) + COFINS 7,60% (R$ {cofins_bruto:.2f}) "
            f"- {cred_txt} = R$ {pis_cofins_liquido:.2f}{extras_txt}. Total = R$ {imposto:.2f}."
        )

        return {
            "regime": "LUCRO_REAL",
            "imposto": imposto,
            "detalhamento": {
                "lucro_tributavel": lucro_real,
                "despesas_dedutiveis": round(despesas_totais, 2),
                "irpj_normal": irpj_normal,
                "irpj_adicional": irpj_adicional,
                "irpj_total": irpj_total,
                "csll": csll,
                "pis_bruto": pis_bruto,
                "cofins_bruto": cofins_bruto,
                "creditos_pis_cofins": round(creditos, 2),
                "base_compras_creditaveis": round(float(base_compras_creditaveis), 2) if base_compras_creditaveis is not None else None,
                "pis_cofins_liquido": pis_cofins_liquido,
                "icms_estimado": icms_est,
                "inss_patronal_rat_terceiros": inss_patronal_est,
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
        base_compras_creditaveis: float | None = None,
        folha_mensal: float = 0.0,
        aliquota_icms_liquida_pct: float = 6.0,
        pct_monofasico_zero: float = 0.0,
        pct_st: float = 0.0,
        ano: int | None = None,
    ) -> dict[str, Any]:
        """Compara MEI, Simples Nacional, Lucro Presumido e Lucro Real em base equivalente (incluindo ICMS + INSS Patronal + mix)."""
        resultados: list[dict[str, Any]] = []

        mei = self.calcular_mei(receita_mes=receita_mes, atividade=atividade, ano=ano)
        mei_elegivel = (faturamento_12m <= self.MEI_LIMITE_ANUAL) and ((receita_mes * 12) <= self.MEI_LIMITE_ANUAL)
        mei["elegivel"] = mei_elegivel
        resultados.append(mei)

        simples = self.calcular_simples(faturamento_12m=faturamento_12m, anexo=anexo, receita_mes=receita_mes)
        # Se houver mix de ST/monofásico, aplica a segregação pela repartição real da faixa
        if (pct_st > 0 or pct_monofasico_zero > 0) and simples["imposto"] > 0:
            faixa = int(simples["detalhamento"]["faixa"])
            rep = self.get_simples_reparticao(anexo, faixa)
            aliq_ef = simples["aliquota"] / 100.0
            red_st = round(receita_mes * max(0.0, min(1.0, pct_st)) * aliq_ef * rep.get("icms", 0.0), 2)
            red_pc = round(receita_mes * max(0.0, min(1.0, pct_monofasico_zero)) * aliq_ef * (rep.get("pis", 0.0) + rep.get("cofins", 0.0)), 2)
            simples["imposto"] = round(max(0.0, simples["imposto"] - red_st - red_pc), 2)
            simples["aliquota"] = round((simples["imposto"] / receita_mes) * 100.0, 4) if receita_mes > 0 else 0.0
            simples["detalhamento"]["segregacao_st"] = red_st
            simples["detalhamento"]["segregacao_monofasico_zero"] = red_pc
        simples["elegivel"] = faturamento_12m <= self.SIMPLES_LIMITE_ANUAL
        resultados.append(simples)

        presumido = self.calcular_presumido(
            receita_mes=receita_mes,
            atividade=atividade,
            incluir_icms_e_inss=True,
            folha_mensal=folha_mensal,
            aliquota_icms_liquida_pct=aliquota_icms_liquida_pct,
            pct_monofasico_zero=pct_monofasico_zero,
            pct_st=pct_st,
        )
        presumido["elegivel"] = True
        resultados.append(presumido)

        real = self.calcular_real(
            receita_mes=receita_mes,
            despesas_dedutiveis=despesas_dedutiveis,
            creditos_pis_cofins=creditos_pis_cofins,
            base_compras_creditaveis=base_compras_creditaveis,
            incluir_icms_e_inss=True,
            folha_mensal=folha_mensal,
            aliquota_icms_liquida_pct=aliquota_icms_liquida_pct,
            pct_monofasico_zero=pct_monofasico_zero,
            pct_st=pct_st,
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
            "premissas": {
                "folha_mensal_considerada": round(folha_mensal, 2),
                "aliquota_icms_liquida_pct": aliquota_icms_liquida_pct,
                "pct_monofasico_zero": round(pct_monofasico_zero * 100.0, 1),
                "pct_st": round(pct_st * 100.0, 1),
                "observacao": "Presumido e Real incluem ICMS líquido estimado e INSS Patronal/RAT/Terceiros (27,8%) para comparação justa com o Simples Nacional.",
            },
            "aviso_contador": self.AVISO_CONTADOR,
        }
