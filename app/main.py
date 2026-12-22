from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import config
from .engine import OPERATORS, AnonymizationOptions, AnonymizationSession, PIIEngine
from .files import SUPPORTED_EXTENSIONS, UnsupportedFile, process_file
from .pipeline import PresidioAnonymizerTransformer, build_text_chain

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("pii-api")
STATIC_DIR = Path(__file__).parent / "static"

engine: Optional[PIIEngine] = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global engine
    log.info("Carregando modelos spaCy %s ...", config.SPACY_MODELS)
    engine = PIIEngine()
    log.info("Motor Presidio pronto (%d entidades)", len(engine.catalog()))
    yield


app = FastAPI(
    title="Sigilo.AI — LangChain + Microsoft Presidio",
    description="Anonimização de dados pessoais brasileiros e internacionais em textos e arquivos.",
    version="1.0.0",
    lifespan=lifespan,
)


class TextRequest(BaseModel):
    text: str = Field(..., max_length=2_000_000)
    language: str = "auto"
    operator: str = "replace"
    score_threshold: float = Field(config.DEFAULT_SCORE_THRESHOLD, ge=0, le=1)
    entities: Optional[List[str]] = None
    allow_list: List[str] = []
    deny_list: List[str] = []


def _options(language: str, operator: str, score_threshold: float, entities, allow_list, deny_list):
    if operator not in OPERATORS:
        raise HTTPException(422, f"operator deve ser um de {OPERATORS}")
    if language not in ("auto", "pt", "en"):
        raise HTTPException(422, "language deve ser auto, pt ou en")
    return AnonymizationOptions(
        language=language,
        operator=operator,
        score_threshold=score_threshold,
        entities=entities or None,
        allow_list=allow_list,
        deny_list=deny_list,
    )


def _split_terms(raw: str) -> List[str]:
    return [t.strip() for t in raw.replace("\n", ",").split(",") if t.strip()]


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health():
    return {"status": "ok" if engine else "loading", "models": config.SPACY_MODELS}


@app.get("/api/entities")
def entities():
    return {
        "entities": engine.catalog(),
        "operators": OPERATORS,
        "extensions": sorted(SUPPORTED_EXTENSIONS),
        "default_score_threshold": config.DEFAULT_SCORE_THRESHOLD,
    }


@app.post("/api/anonymize/text")
async def anonymize_text(req: TextRequest):
    opts = _options(req.language, req.operator, req.score_threshold, req.entities, req.allow_list, req.deny_list)
    transformer = PresidioAnonymizerTransformer(engine, opts)
    chain = build_text_chain(transformer)  # LangChain Runnable
    doc = await run_in_threadpool(chain.invoke, req.text)
    session: AnonymizationSession = transformer.session
    return {
        "text": doc.page_content,
        "language": doc.metadata["pii_language"],
        "items": doc.metadata["pii_items"],
        "stats": session.stats(),
        "mapping": session.mapping,
    }


@app.post("/api/anonymize/file")
async def anonymize_file(
    file: UploadFile = File(...),
    language: str = Form("auto"),
    operator: str = Form("replace"),
    score_threshold: float = Form(config.DEFAULT_SCORE_THRESHOLD),
    entities: str = Form(""),
    allow_list: str = Form(""),
    deny_list: str = Form(""),
):
    data = await file.read()
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"Arquivo maior que {config.MAX_UPLOAD_MB} MB")

    opts = _options(
        language, operator, score_threshold,
        [e for e in entities.split(",") if e], _split_terms(allow_list), _split_terms(deny_list),
    )
    transformer = PresidioAnonymizerTransformer(engine, opts)
    try:
        result = await run_in_threadpool(process_file, file.filename, data, transformer)
    except UnsupportedFile as exc:
        raise HTTPException(415, str(exc)) from exc
    except Exception as exc:  # arquivo corrompido etc.
        log.exception("Falha ao processar %s", file.filename)
        raise HTTPException(400, f"Não foi possível processar o arquivo: {exc}") from exc

    summary = {
        "entities_found": result.entities_found,
        "stats": transformer.session.stats(),
        "languages": sorted(transformer.session.languages),
    }
    return Response(
        content=result.data,
        media_type=result.media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(result.filename)}",
            "X-PII-Summary": json.dumps(summary, ensure_ascii=True),
            "Access-Control-Expose-Headers": "Content-Disposition, X-PII-Summary",
        },
    )
