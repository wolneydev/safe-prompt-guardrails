import os

# Tamanho dos modelos spaCy: sm | md | lg (lg = melhor NER, imagem maior)
SPACY_MODEL_SIZE = os.getenv("SPACY_MODEL_SIZE", "lg")
SPACY_MODELS = {
    "pt": os.getenv("SPACY_MODEL_PT", f"pt_core_news_{SPACY_MODEL_SIZE}"),
    "en": os.getenv("SPACY_MODEL_EN", f"en_core_web_{SPACY_MODEL_SIZE}"),
}

DEFAULT_SCORE_THRESHOLD = float(os.getenv("DEFAULT_SCORE_THRESHOLD", "0.4"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "25"))
# Textos maiores que isso são divididos em blocos (LangChain text splitter)
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "20000"))

# Regiões usadas pelo reconhecedor de telefones internacional (lib phonenumbers)
PHONE_REGIONS = ("BR", "US", "GB", "PT", "ES", "FR", "DE", "IT", "AR", "MX", "CL", "CO", "UY", "PY", "CA", "IN")
