"""Reconhecedores Presidio para documentos brasileiros.

Cada reconhecedor combina regex + validação de dígito verificador (quando o
documento possui) + palavras de contexto em português, que aumentam o score
quando aparecem perto do valor encontrado (ex.: "CPF", "RG", "CEP").
"""

from __future__ import annotations

import re
from typing import List, Optional

from presidio_analyzer import Pattern, PatternRecognizer


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _all_same(value: str) -> bool:
    return len(set(value)) == 1


# --------------------------------------------------------------------------- #
# Validadores (dígitos verificadores)
# --------------------------------------------------------------------------- #
def validate_cpf(value: str) -> bool:
    d = _digits(value)
    if len(d) != 11 or _all_same(d):
        return False
    nums = [int(c) for c in d]
    for size in (9, 10):
        total = sum(n * w for n, w in zip(nums[:size], range(size + 1, 1, -1)))
        dv = (total * 10) % 11 % 10
        if dv != nums[size]:
            return False
    return True


def validate_cnpj(value: str) -> bool:
    """Valida CNPJ numérico e o novo CNPJ alfanumérico (IN RFB 2.229/2024).

    No formato alfanumérico, cada caractere vale ``ord(c) - 48``
    (0-9 -> 0-9, A -> 17, B -> 18, ...). Os dois DVs continuam numéricos.
    """
    v = re.sub(r"[^0-9A-Za-z]", "", value).upper()
    if len(v) != 14 or not v[12:].isdigit() or _all_same(v):
        return False
    vals = [ord(c) - 48 for c in v]
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6] + w1
    for weights, pos in ((w1, 12), (w2, 13)):
        r = sum(a * b for a, b in zip(vals[:pos], weights)) % 11
        dv = 0 if r < 2 else 11 - r
        if dv != vals[pos]:
            return False
    return True


def validate_pis(value: str) -> bool:
    d = _digits(value)
    if len(d) != 11 or _all_same(d):
        return False
    weights = [3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    r = sum(int(a) * b for a, b in zip(d[:10], weights)) % 11
    dv = 11 - r
    if dv in (10, 11):
        dv = 0
    return dv == int(d[10])


def validate_titulo_eleitor(value: str) -> bool:
    d = _digits(value)
    if len(d) != 12 or _all_same(d):
        return False
    nums = [int(c) for c in d]
    uf = int(d[8:10])
    if not 1 <= uf <= 28:
        return False
    sp_mg = uf in (1, 2)

    def _dv(total: int) -> int:
        r = total % 11
        if r == 10:
            return 0
        if r == 0 and sp_mg:
            return 1
        return r

    dv1 = _dv(sum(n * w for n, w in zip(nums[:8], range(2, 10))))
    dv2 = _dv(nums[8] * 7 + nums[9] * 8 + dv1 * 9)
    return dv1 == nums[10] and dv2 == nums[11]


def validate_cns(value: str) -> bool:
    """Cartão Nacional de Saúde (SUS): soma ponderada (15..1) múltipla de 11."""
    d = _digits(value)
    if len(d) != 15 or d[0] not in "12789":
        return False
    return sum(int(c) * w for c, w in zip(d, range(15, 0, -1))) % 11 == 0


# --------------------------------------------------------------------------- #
# Reconhecedores
# --------------------------------------------------------------------------- #
class _ValidatedRecognizer(PatternRecognizer):
    """PatternRecognizer cujo validate_result delega para uma função."""

    VALIDATOR = None

    def validate_result(self, pattern_text: str) -> Optional[bool]:
        if self.VALIDATOR is None:
            return None
        return type(self).VALIDATOR(pattern_text)


class BrCpfRecognizer(_ValidatedRecognizer):
    VALIDATOR = staticmethod(validate_cpf)
    PATTERNS = [
        Pattern("CPF formatado", r"(?<![\d.])\d{3}\.\d{3}\.\d{3}-\d{2}(?![\d-])", 0.85),
        Pattern("CPF sem formatação", r"(?<![\w.\-/])\d{11}(?![\w\-/])", 0.4),
    ]
    CONTEXT = ["cpf", "cadastro de pessoa física", "cadastro de pessoas físicas", "contribuinte", "documento"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_CPF",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrCpfRecognizer_{supported_language}",
        )


class BrCnpjRecognizer(_ValidatedRecognizer):
    VALIDATOR = staticmethod(validate_cnpj)
    PATTERNS = [
        Pattern(
            "CNPJ formatado (numérico ou alfanumérico)",
            r"(?<![\w.])[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}(?!\d)",
            0.85,
        ),
        Pattern("CNPJ sem formatação", r"(?<![\w.\-/])[0-9A-Z]{12}\d{2}(?![\w\-/])", 0.4),
    ]
    CONTEXT = ["cnpj", "empresa", "razão social", "pessoa jurídica", "inscrição"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_CNPJ",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrCnpjRecognizer_{supported_language}",
        )


class BrPisRecognizer(_ValidatedRecognizer):
    VALIDATOR = staticmethod(validate_pis)
    PATTERNS = [Pattern("PIS formatado", r"(?<![\d.])\d{3}\.\d{5}\.\d{2}-\d(?![\d-])", 0.85)]
    CONTEXT = ["pis", "pasep", "nit", "nis", "inss"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_PIS",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrPisRecognizer_{supported_language}",
        )


class BrTituloEleitorRecognizer(_ValidatedRecognizer):
    VALIDATOR = staticmethod(validate_titulo_eleitor)
    PATTERNS = [
        Pattern("Título de eleitor", r"(?<![\d.])\d{4}\s?\d{4}\s?\d{4}(?![\d-])", 0.3),
    ]
    CONTEXT = ["título", "titulo", "eleitor", "eleitoral", "zona", "seção"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_TITULO_ELEITOR",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrTituloEleitorRecognizer_{supported_language}",
        )


class BrCnsRecognizer(_ValidatedRecognizer):
    VALIDATOR = staticmethod(validate_cns)
    PATTERNS = [
        Pattern("CNS", r"(?<![\d.])[12789]\d{2}\s?\d{4}\s?\d{4}\s?\d{4}(?![\d-])", 0.5),
    ]
    CONTEXT = ["cns", "sus", "cartão sus", "cartão nacional de saúde", "saúde"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_CNS",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrCnsRecognizer_{supported_language}",
        )


class BrCnhRecognizer(PatternRecognizer):
    """CNH: 11 dígitos sem formatação. Muito ambíguo -> depende de contexto."""

    PATTERNS = [Pattern("CNH", r"(?<![\w.\-/])\d{11}(?![\w\-/])", 0.2)]
    CONTEXT = ["cnh", "habilitação", "habilitacao", "carteira de motorista", "registro nacional", "renach"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_CNH",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrCnhRecognizer_{supported_language}",
        )


class BrRgRecognizer(PatternRecognizer):
    """RG: formato varia por estado e não há DV universal -> depende de contexto."""

    PATTERNS = [
        Pattern("RG formatado", r"(?<![\d.])\d{1,2}\.\d{3}\.\d{3}-?[\dXx](?![\d-])", 0.35),
        Pattern("RG sem formatação", r"(?<![\w.\-/])\d{7,9}[\dXx]?(?![\w\-/])", 0.05),
    ]
    CONTEXT = ["rg", "identidade", "registro geral", "carteira de identidade", "ssp", "órgão emissor", "cin"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_RG",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrRgRecognizer_{supported_language}",
        )


class BrCepRecognizer(PatternRecognizer):
    PATTERNS = [
        Pattern("CEP formatado", r"(?<![\d.\-])\d{2}\.?\d{3}-\d{3}(?![\d-])", 0.5),
        Pattern("CEP sem formatação", r"(?<![\w.\-/])\d{8}(?![\w\-/])", 0.05),
    ]
    CONTEXT = ["cep", "código postal", "endereço", "endereco", "residente", "rua", "avenida"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_CEP",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrCepRecognizer_{supported_language}",
        )


class BrPlacaRecognizer(PatternRecognizer):
    PATTERNS = [
        Pattern("Placa Mercosul", r"\b[A-Z]{3}-?\d[A-Z]\d{2}\b", 0.5),
        Pattern("Placa antiga", r"\b[A-Z]{3}-\d{4}\b", 0.4),
        Pattern("Placa antiga sem hífen", r"\b[A-Z]{3}\d{4}\b", 0.2),
    ]
    CONTEXT = ["placa", "veículo", "veiculo", "carro", "moto", "automóvel", "renavam"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="BR_PLACA",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrPlacaRecognizer_{supported_language}",
        )


class BrTelefoneRecognizer(PatternRecognizer):
    """Telefones brasileiros (fixo e celular), com ou sem +55 e DDD."""

    PATTERNS = [
        Pattern(
            "Telefone BR com DDD",
            r"(?<![\w])(?:\+?55[\s.-]?)?\(?[1-9]{2}\)?[\s.-]?(?:9[\s.]?\d{4}|[2-5]\d{3})[\s.-]?\d{4}(?!\d)",
            0.6,
        ),
        Pattern("Telefone BR sem DDD", r"(?<![\w\-])(?:9\d{4}|[2-5]\d{3})-\d{4}(?![\d-])", 0.35),
    ]
    CONTEXT = ["telefone", "tel", "celular", "cel", "whatsapp", "fone", "contato", "ligar"]

    def __init__(self, supported_language: str = "pt"):
        super().__init__(
            supported_entity="PHONE_NUMBER",
            patterns=self.PATTERNS,
            context=self.CONTEXT,
            supported_language=supported_language,
            name=f"BrTelefoneRecognizer_{supported_language}",
        )


BR_RECOGNIZER_CLASSES = [
    BrCpfRecognizer,
    BrCnpjRecognizer,
    BrPisRecognizer,
    BrTituloEleitorRecognizer,
    BrCnsRecognizer,
    BrCnhRecognizer,
    BrRgRecognizer,
    BrCepRecognizer,
    BrPlacaRecognizer,
    BrTelefoneRecognizer,
]


def build_br_recognizers(language: str) -> List[PatternRecognizer]:
    return [cls(supported_language=language) for cls in BR_RECOGNIZER_CLASSES]
