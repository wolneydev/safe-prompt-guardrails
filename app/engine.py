"""Motor de detecção/anonimização baseado no Microsoft Presidio.

- NLP: spaCy em português (pt_core_news_*) e inglês (en_core_web_*)
- Reconhecedores brasileiros próprios (CPF, CNPJ, RG, CNH, PIS, ...)
- Reconhecedores internacionais do Presidio (e-mail, cartão, IBAN, SSN, NHS, ...)
  registrados para os dois idiomas, pois o Presidio os registra apenas em inglês.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from faker import Faker
from langdetect import DetectorFactory, LangDetectException, detect
from presidio_analyzer import AnalyzerEngine, PatternRecognizer, RecognizerRegistry, RecognizerResult
from presidio_analyzer import predefined_recognizers as pr
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

from . import config
from .recognizers import build_br_recognizers

log = logging.getLogger(__name__)
DetectorFactory.seed = 0

LANGUAGES = ["pt", "en"]
NER_ENTITIES = ["PERSON", "LOCATION", "ORGANIZATION", "NRP", "DATE_TIME"]

# Reconhecedores internacionais do Presidio que vamos habilitar
INTERNATIONAL_RECOGNIZERS = [
    "EmailRecognizer", "CreditCardRecognizer", "IbanRecognizer", "IpRecognizer",
    "MacAddressRecognizer", "CryptoRecognizer", "UrlRecognizer", "MedicalLicenseRecognizer",
    # EUA
    "UsSsnRecognizer", "UsPassportRecognizer", "UsItinRecognizer", "UsBankRecognizer",
    "UsLicenseRecognizer",
    # Reino Unido / Europa
    "NhsRecognizer", "UkNinoRecognizer", "UkPassportRecognizer", "EsNifRecognizer",
    "EsNieRecognizer", "ItFiscalCodeRecognizer", "PlPeselRecognizer",
    "FiPersonalIdentityCodeRecognizer", "DeTaxIdRecognizer",
    # Ásia / Oceania / outros
    "InPanRecognizer", "InAadhaarRecognizer", "SgFinRecognizer", "AuTfnRecognizer",
    "AuMedicareRecognizer", "CaSinRecognizer",
]

# Desligados por padrão (mais ruído do que proteção na maioria dos casos)
DISABLED_BY_DEFAULT = {
    "URL", "ORGANIZATION", "NRP", "DATE_TIME", "US_DRIVER_LICENSE", "US_BANK_NUMBER",
}

ENTITY_LABELS = {
    "BR_CPF": "CPF", "BR_CNPJ": "CNPJ", "BR_RG": "RG", "BR_CNH": "CNH",
    "BR_PIS": "PIS/PASEP/NIT", "BR_TITULO_ELEITOR": "Título de eleitor",
    "BR_CNS": "Cartão SUS (CNS)", "BR_CEP": "CEP", "BR_PLACA": "Placa de veículo",
    "PHONE_NUMBER": "Telefone", "PERSON": "Nome de pessoa", "LOCATION": "Local / endereço",
    "ORGANIZATION": "Organização", "NRP": "Nacionalidade / religião / política",
    "DATE_TIME": "Data / hora", "EMAIL_ADDRESS": "E-mail", "CREDIT_CARD": "Cartão de crédito",
    "IBAN_CODE": "IBAN", "IP_ADDRESS": "Endereço IP", "MAC_ADDRESS": "Endereço MAC",
    "CRYPTO": "Carteira cripto", "URL": "URL", "MEDICAL_LICENSE": "Registro médico (EUA)",
    "US_SSN": "SSN (EUA)", "US_PASSPORT": "Passaporte (EUA)", "US_ITIN": "ITIN (EUA)",
    "US_BANK_NUMBER": "Conta bancária (EUA)", "US_DRIVER_LICENSE": "Carteira de motorista (EUA)",
    "UK_NHS": "NHS (Reino Unido)", "UK_NINO": "NINO (Reino Unido)",
    "UK_PASSPORT": "Passaporte (Reino Unido)", "ES_NIF": "NIF (Espanha)", "ES_NIE": "NIE (Espanha)",
    "IT_FISCAL_CODE": "Codice fiscale (Itália)", "PL_PESEL": "PESEL (Polônia)",
    "FI_PERSONAL_IDENTITY_CODE": "HETU (Finlândia)", "DE_TAX_ID": "Steuer-ID (Alemanha)",
    "IN_PAN": "PAN (Índia)", "IN_AADHAAR": "Aadhaar (Índia)", "SG_NRIC_FIN": "NRIC/FIN (Singapura)",
    "AU_TFN": "TFN (Austrália)", "AU_MEDICARE": "Medicare (Austrália)", "CA_SIN": "SIN (Canadá)",
    "CUSTOM_TERM": "Termo personalizado",
}

OPERATORS = ["replace", "mask", "redact", "hash", "fake"]


# --------------------------------------------------------------------------- #
# Estruturas
# --------------------------------------------------------------------------- #
@dataclass
class AnonymizationOptions:
    language: str = "auto"  # auto | pt | en
    operator: str = "replace"
    score_threshold: float = config.DEFAULT_SCORE_THRESHOLD
    entities: Optional[List[str]] = None  # None = padrão
    allow_list: List[str] = field(default_factory=list)
    deny_list: List[str] = field(default_factory=list)


@dataclass
class DetectedEntity:
    entity_type: str
    start: int
    end: int
    score: float
    original: str
    replacement: str

    def as_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class AnonymizedText:
    text: str
    language: str
    items: List[DetectedEntity]


def _normalize(entity: str, value: str) -> str:
    value = value.strip()
    if entity.startswith("BR_") or entity in {"PHONE_NUMBER", "CREDIT_CARD", "US_SSN", "IBAN_CODE"}:
        compact = re.sub(r"[\W_]", "", value)
        return compact.upper() or value
    return value.casefold()


def _shape_fake(value: str, fake: Faker) -> str:
    """Gera um valor aleatório com o mesmo formato (dígito->dígito, letra->letra)."""
    out = []
    for c in value:
        if c.isdigit():
            out.append(str(fake.random_digit()))
        elif c.isalpha():
            ch = fake.random_uppercase_letter()
            out.append(ch if c.isupper() else ch.lower())
        else:
            out.append(c)
    return "".join(out)


class AnonymizationSession:
    """Guarda o mapeamento original -> substituto durante uma requisição.

    Assim o mesmo valor recebe sempre o mesmo substituto (ex.: o mesmo CPF vira
    sempre <BR_CPF_1>), inclusive entre páginas/parágrafos de um arquivo.
    """

    def __init__(self, options: AnonymizationOptions):
        self.options = options
        self._salt = secrets.token_hex(8)
        self._faker = Faker("pt_BR")
        self._map: Dict[Tuple[str, str], str] = {}
        self._counters: Dict[str, int] = {}
        self.languages: set[str] = set()

    @property
    def mapping(self) -> List[dict]:
        return [
            {"entity_type": e, "original": o, "replacement": r}
            for (e, o), r in self._map.items()
        ]

    def stats(self) -> Dict[str, int]:
        return dict(sorted(self._counters.items()))

    def replacement_for(self, entity: str, original: str) -> str:
        key = (entity, _normalize(entity, original))
        if key not in self._map:
            self._counters[entity] = self._counters.get(entity, 0) + 1
            self._map[key] = self._build(entity, original, self._counters[entity])
        return self._map[key]

    def _build(self, entity: str, original: str, n: int) -> str:
        op = self.options.operator
        if op == "mask":
            return re.sub(r"\w", "*", original)
        if op == "redact":
            return "[REMOVIDO]"
        if op == "hash":
            digest = hashlib.sha256((self._salt + _normalize(entity, original)).encode()).hexdigest()
            return f"<{entity}:{digest[:12]}>"
        if op == "fake":
            return self._fake(entity, original)
        return f"<{entity}_{n}>"

    def _fake(self, entity: str, original: str) -> str:
        f = self._faker
        generators = {
            "PERSON": f.name, "LOCATION": f.city, "ORGANIZATION": f.company,
            "EMAIL_ADDRESS": f.free_email, "PHONE_NUMBER": f.phone_number,
            "BR_CPF": f.cpf, "BR_CNPJ": f.cnpj, "BR_RG": f.rg, "BR_CEP": f.postcode,
            "BR_PLACA": f.license_plate, "CREDIT_CARD": f.credit_card_number,
            "IBAN_CODE": f.iban, "IP_ADDRESS": f.ipv4, "URL": f.url,
            "DATE_TIME": lambda: f.date(pattern="%d/%m/%Y"), "NRP": lambda: "[NRP]",
        }
        gen = generators.get(entity)
        return gen() if gen else _shape_fake(original, f)


# --------------------------------------------------------------------------- #
# Motor
# --------------------------------------------------------------------------- #
class PIIEngine:
    def __init__(self) -> None:
        self.nlp_engine = NlpEngineProvider(nlp_configuration=self._nlp_configuration()).create_engine()
        self.registry = RecognizerRegistry(supported_languages=LANGUAGES)
        self.entity_groups: Dict[str, List[str]] = {"Brasil": [], "Internacional": [], "NER (spaCy)": NER_ENTITIES}

        for lang in LANGUAGES:
            self.registry.add_recognizer(
                pr.SpacyRecognizer(supported_language=lang, supported_entities=NER_ENTITIES)
            )
            for rec in build_br_recognizers(lang):
                self.registry.add_recognizer(rec)
                self._add_to_group("Brasil", rec.supported_entities)
            self.registry.add_recognizer(
                pr.PhoneRecognizer(supported_language=lang, supported_regions=config.PHONE_REGIONS)
            )
            self._add_to_group("Internacional", ["PHONE_NUMBER"])
            for name in INTERNATIONAL_RECOGNIZERS:
                cls = getattr(pr, name, None)
                if cls is None:
                    log.warning("Reconhecedor %s não existe nesta versão do Presidio", name)
                    continue
                try:
                    rec = cls(supported_language=lang)
                except TypeError:
                    log.warning("Reconhecedor %s não aceita supported_language", name)
                    continue
                self.registry.add_recognizer(rec)
                self._add_to_group("Internacional", rec.supported_entities)

        # PHONE_NUMBER aparece nos dois grupos; mantém só em Brasil
        self.entity_groups["Internacional"] = [
            e for e in self.entity_groups["Internacional"] if e not in self.entity_groups["Brasil"]
        ]
        self.analyzer = AnalyzerEngine(
            registry=self.registry, nlp_engine=self.nlp_engine, supported_languages=LANGUAGES
        )
        self.anonymizer = AnonymizerEngine()

    # ------------------------------------------------------------------ #
    @staticmethod
    def _nlp_configuration() -> dict:
        return {
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": lang, "model_name": config.SPACY_MODELS[lang]} for lang in LANGUAGES],
            "ner_model_configuration": {
                "model_to_presidio_entity_mapping": {
                    "PER": "PERSON", "PERSON": "PERSON", "LOC": "LOCATION", "GPE": "LOCATION",
                    "FAC": "LOCATION", "LOCATION": "LOCATION", "ORG": "ORGANIZATION",
                    "ORGANIZATION": "ORGANIZATION", "NORP": "NRP", "DATE": "DATE_TIME", "TIME": "DATE_TIME",
                },
                "low_confidence_score_multiplier": 0.4,
                "low_score_entity_names": ["ORG", "ORGANIZATION"],
                "labels_to_ignore": [
                    "MISC", "CARDINAL", "EVENT", "LANGUAGE", "LAW", "MONEY", "ORDINAL",
                    "PERCENT", "PRODUCT", "QUANTITY", "WORK_OF_ART",
                ],
            },
        }

    def _add_to_group(self, group: str, entities: List[str]) -> None:
        for e in entities:
            if e not in self.entity_groups[group]:
                self.entity_groups[group].append(e)

    def catalog(self) -> List[dict]:
        return [
            {
                "group": group,
                "entity": e,
                "label": ENTITY_LABELS.get(e, e),
                "default": e not in DISABLED_BY_DEFAULT,
            }
            for group, entities in self.entity_groups.items()
            for e in entities
        ]

    def default_entities(self) -> List[str]:
        return [c["entity"] for c in self.catalog() if c["default"]]

    # ------------------------------------------------------------------ #
    @staticmethod
    def detect_language(text: str) -> str:
        try:
            lang = detect(text[:5000])
        except LangDetectException:
            return "pt"
        if lang in LANGUAGES:
            return lang
        # Línguas latinas funcionam melhor com o modelo em português
        return "pt" if lang in {"es", "it", "gl", "ca", "fr", "ro"} else "en"

    @staticmethod
    def _merge_overlaps(results: List[RecognizerResult]) -> List[RecognizerResult]:
        """Funde resultados sobrepostos (une os spans, mantém o tipo de maior score).

        Unir é mais seguro do que descartar: nada detectado fica exposto.
        """
        merged: List[RecognizerResult] = []
        for r in sorted(results, key=lambda x: (x.start, -x.end)):
            if merged and r.start < merged[-1].end:
                last = merged[-1]
                best = last if last.score >= r.score else r
                merged[-1] = RecognizerResult(
                    best.entity_type, last.start, max(last.end, r.end), max(last.score, r.score)
                )
            else:
                merged.append(r)
        return merged

    def analyze(self, text: str, session: AnonymizationSession) -> Tuple[str, List[RecognizerResult]]:
        opts = session.options
        lang = opts.language if opts.language in LANGUAGES else self.detect_language(text)
        session.languages.add(lang)
        entities = list(opts.entities) if opts.entities else self.default_entities()

        ad_hoc = []
        deny = [t.strip() for t in opts.deny_list if t.strip()]
        if deny:
            ad_hoc.append(
                PatternRecognizer(supported_entity="CUSTOM_TERM", deny_list=deny, supported_language=lang)
            )
            entities.append("CUSTOM_TERM")

        results = self.analyzer.analyze(
            text=text,
            language=lang,
            entities=entities,
            score_threshold=opts.score_threshold,
            allow_list=[t.strip() for t in opts.allow_list if t.strip()] or None,
            ad_hoc_recognizers=ad_hoc or None,
        )
        return lang, self._merge_overlaps(results)

    def anonymize(self, text: str, session: AnonymizationSession) -> AnonymizedText:
        if not text or not text.strip():
            return AnonymizedText(text=text, language=session.options.language, items=[])

        lang, results = self.analyze(text, session)
        items = [
            DetectedEntity(
                entity_type=r.entity_type,
                start=r.start,
                end=r.end,
                score=round(r.score, 2),
                original=text[r.start:r.end],
                replacement=session.replacement_for(r.entity_type, text[r.start:r.end]),
            )
            for r in results
        ]
        operators = {
            e: OperatorConfig("custom", {"lambda": (lambda v, e=e: session.replacement_for(e, v))})
            for e in {r.entity_type for r in results}
        }
        out = self.anonymizer.anonymize(text=text, analyzer_results=results, operators=operators)
        return AnonymizedText(text=out.text, language=lang, items=items)
