"""Testes de integração (precisam dos modelos spaCy instalados)."""

import io

import pytest
from docx import Document as DocxDocument

from app.engine import AnonymizationOptions, AnonymizationSession, PIIEngine
from app.files import apply_items_to_segments, process_file
from app.pipeline import PresidioAnonymizerTransformer, build_pii_guardrail

TEXTO_PT = (
    "Meu nome é Maria Souza, CPF 529.982.247-25, RG 12.345.678-9. "
    "Empresa CNPJ 11.222.333/0001-81. Moro na Rua das Flores, 100, CEP 01310-100. "
    "Telefone (11) 98765-4321, e-mail maria.souza@exemplo.com.br. "
    "Cartão 4111 1111 1111 1111. CNH 02650306461. Título de eleitor 1023 8501 0671. "
    "Placa do carro BRA2E19. Cartão SUS 700 0000 0000 0005."
)
TEXTO_EN = (
    "John Smith, SSN 536-80-4398, email john.smith@example.com, phone +1 212-555-0187, "
    "IBAN GB82 WEST 1234 5698 7654 32, IP 192.168.10.20, NHS number 943 476 5919."
)


@pytest.fixture(scope="module")
def engine():
    return PIIEngine()


def run(engine, text, **kw):
    session = AnonymizationSession(AnonymizationOptions(**kw))
    return engine.anonymize(text, session), session


def test_brasileiro(engine):
    res, session = run(engine, TEXTO_PT)
    found = {i.entity_type for i in res.items}
    for e in ["BR_CPF", "BR_CNPJ", "BR_RG", "BR_CEP", "PHONE_NUMBER", "EMAIL_ADDRESS",
              "CREDIT_CARD", "BR_CNH", "BR_TITULO_ELEITOR", "BR_PLACA", "BR_CNS"]:
        assert e in found, f"{e} não detectado: {res.items}"
    for leaked in ["529.982.247-25", "11.222.333/0001-81", "01310-100", "98765-4321", "maria.souza@", "BRA2E19"]:
        assert leaked not in res.text
    assert res.language == "pt"


def test_estrangeiro(engine):
    res, _ = run(engine, TEXTO_EN)
    found = {i.entity_type for i in res.items}
    for e in ["US_SSN", "EMAIL_ADDRESS", "PHONE_NUMBER", "IBAN_CODE", "IP_ADDRESS", "UK_NHS"]:
        assert e in found, f"{e} não detectado: {res.items}"
    assert res.language == "en"


def test_mesmo_valor_mesmo_rotulo(engine):
    res, _ = run(engine, "CPF 529.982.247-25 e novamente CPF 52998224725.")
    assert res.text.count("<BR_CPF_1>") == 2


def test_cpf_invalido_nao_detectado(engine):
    res, _ = run(engine, "Pedido número 529.982.247-26 enviado.")
    assert "BR_CPF" not in {i.entity_type for i in res.items}


@pytest.mark.parametrize("op", ["mask", "redact", "hash", "fake"])
def test_operadores(engine, op):
    res, _ = run(engine, "CPF 529.982.247-25", operator=op)
    assert "529.982.247-25" not in res.text


def test_deny_e_allow_list(engine):
    res, _ = run(engine, "O Projeto Fênix fica em São Paulo.", deny_list=["Projeto Fênix"],
                 allow_list=["São Paulo"], entities=["LOCATION"])
    assert "Projeto Fênix" not in res.text and "São Paulo" in res.text


def test_guardrail_runnable(engine):
    out = build_pii_guardrail(engine).invoke("Contato: maria@exemplo.com")
    assert "maria@exemplo.com" not in out


def test_apply_items_to_segments():
    segs = ["CPF: 529.98", "2.247-25 fim"]
    items = [{"start": 5, "end": 19, "replacement": "<BR_CPF_1>"}]
    assert apply_items_to_segments(segs, items) == ["CPF: <BR_CPF_1>", " fim"]


def test_docx(engine):
    doc = DocxDocument()
    p = doc.add_paragraph("Cliente: ")
    p.add_run("Maria Souza").bold = True
    p.add_run(", CPF 529.982.247-25")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "e-mail maria@exemplo.com"
    buf = io.BytesIO()
    doc.save(buf)

    t = PresidioAnonymizerTransformer(engine, AnonymizationOptions())
    out = process_file("contrato.docx", buf.getvalue(), t)
    text = "\n".join(p.text for p in DocxDocument(io.BytesIO(out.data)).paragraphs)
    cell = DocxDocument(io.BytesIO(out.data)).tables[0].cell(0, 0).text
    assert "529.982.247-25" not in text and "maria@exemplo.com" not in cell
    assert out.filename == "contrato_anonimizado.docx"


def test_pdf(engine):
    import pymupdf as fitz

    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Paciente: Maria Souza, CPF 529.982.247-25", fontsize=11)
    page.insert_text((72, 100), "E-mail: maria@exemplo.com", fontsize=11)
    t = PresidioAnonymizerTransformer(engine, AnonymizationOptions())
    out = process_file("laudo.pdf", pdf.tobytes(), t)
    text = fitz.open(stream=out.data, filetype="pdf")[0].get_text()
    assert "529.982.247-25" not in text and "maria@exemplo.com" not in text
    assert "Paciente" in text
