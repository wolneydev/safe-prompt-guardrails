"""Integração LangChain.

- ``PresidioAnonymizerTransformer``: um ``BaseDocumentTransformer`` do LangChain
  que anonimiza ``Document``s (usado por todos os formatos de arquivo).
- Textos grandes são quebrados com ``RecursiveCharacterTextSplitter`` e remontados
  preservando os offsets originais.
- ``build_pii_guardrail``: um ``Runnable`` (LCEL) str -> str, para usar como
  guardrail antes de mandar um prompt para um LLM:
      chain = build_pii_guardrail(engine) | prompt | llm
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence

from langchain_core.documents import BaseDocumentTransformer, Document
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_text_splitters import RecursiveCharacterTextSplitter

from . import config
from .engine import AnonymizationOptions, AnonymizationSession, AnonymizedText, DetectedEntity, PIIEngine


def anonymize_long_text(engine: PIIEngine, text: str, session: AnonymizationSession) -> AnonymizedText:
    if len(text) <= config.CHUNK_SIZE:
        return engine.anonymize(text, session)

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=config.CHUNK_SIZE,
        chunk_overlap=0,
        add_start_index=True,
        separators=["\n\n", "\n", ". ", " ", ""],
    )
    chunks = splitter.create_documents([text])

    parts: List[str] = []
    items: List[DetectedEntity] = []
    cursor = 0
    lang = session.options.language
    for chunk in chunks:
        start = chunk.metadata["start_index"]
        if start < cursor:  # segurança: nunca deveria acontecer com overlap 0
            continue
        parts.append(text[cursor:start])  # espaços removidos pelo splitter
        res = engine.anonymize(chunk.page_content, session)
        lang = res.language
        parts.append(res.text)
        for it in res.items:
            it.start += start
            it.end += start
            items.append(it)
        cursor = start + len(chunk.page_content)
    parts.append(text[cursor:])
    return AnonymizedText(text="".join(parts), language=lang, items=items)


class PresidioAnonymizerTransformer(BaseDocumentTransformer):
    """Document transformer do LangChain que anonimiza PII com Presidio.

    Todos os documentos transformados pela mesma instância compartilham a mesma
    sessão, então o mesmo dado recebe o mesmo substituto em todo o arquivo.
    """

    def __init__(self, engine: PIIEngine, options: Optional[AnonymizationOptions] = None,
                 session: Optional[AnonymizationSession] = None) -> None:
        self.engine = engine
        self.session = session or AnonymizationSession(options or AnonymizationOptions())

    def transform_documents(self, documents: Sequence[Document], **kwargs: Any) -> Sequence[Document]:
        out = []
        for doc in documents:
            res = anonymize_long_text(self.engine, doc.page_content, self.session)
            out.append(
                Document(
                    page_content=res.text,
                    metadata={
                        **doc.metadata,
                        "pii_language": res.language,
                        "pii_items": [i.as_dict() for i in res.items],
                    },
                )
            )
        return out


def build_text_chain(transformer: PresidioAnonymizerTransformer) -> Runnable:
    """str -> Document anonimizado (com metadados das entidades)."""
    return (
        RunnableLambda(lambda text: [Document(page_content=text, metadata={"source": "texto"})])
        | RunnableLambda(transformer.transform_documents)
        | RunnableLambda(lambda docs: docs[0])
    )


def build_pii_guardrail(engine: PIIEngine, options: Optional[AnonymizationOptions] = None) -> Runnable:
    """Runnable str -> str para proteger prompts antes de enviá-los a um LLM."""

    def _run(text: str) -> str:
        session = AnonymizationSession(options or AnonymizationOptions())
        return anonymize_long_text(engine, text, session).text

    return RunnableLambda(_run).with_config(run_name="PresidioPIIGuardrail")
