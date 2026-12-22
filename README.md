# Sigilo.AI — LangChain + Microsoft Presidio

Anonimiza dados pessoais (PII) em **textos** e **arquivos**, cobrindo documentos
**brasileiros** e **estrangeiros**, com uma tela web simples.

## Proposta

Textos e documentos costumam carregar dados pessoais que não deveriam seguir adiante:
para um LLM, um índice de RAG, um log ou um terceiro. O Sigilo.AI é um **guardrail de
privacidade** que detecta e trata esses dados antes do compartilhamento.

- **Cobrir o contexto brasileiro**: o projeto acrescenta ao Presidio reconhecedores para
  CPF, CNPJ, RG, CNH e outros documentos, com validação de dígito verificador quando há.
- **Manter o documento utilizável**: o arquivo volta no mesmo formato, e com o tratamento
  `replace` o mesmo valor recebe sempre o mesmo rótulo.
- **Servir de três formas**: tela web, API HTTP ou `Runnable` dentro de uma chain LangChain.

O projeto não chama nenhum LLM: ele prepara o texto para que você o envie com menos exposição.

## Tecnologias utilizadas

| Tecnologia | Versão | Para que é usada |
|---|---|---|
| Python | 3.12 | linguagem do backend |
| Microsoft Presidio Analyzer | 2.2.366 | detecção de PII (regex, contexto, validadores e NER) |
| Microsoft Presidio Anonymizer | 2.2.366 | substituição dos trechos detectados |
| spaCy (`pt_core_news_*`, `en_core_web_*`) | 3.8.18 | NLP e reconhecimento de entidades em português e inglês |
| LangChain Core | 1.8.0 | `Document`, `BaseDocumentTransformer` e `Runnable` |
| LangChain Text Splitters | 1.1.3 | divisão de textos grandes em blocos |
| FastAPI | 0.163.0 | API e entrega da tela web |
| Uvicorn | 0.54.0 | servidor ASGI |
| python-multipart | 0.0.33 | upload de arquivos |
| PyMuPDF | 2.1 | leitura e redaction de PDF |
| python-docx | 1.2.0 | leitura e escrita de `.docx` |
| openpyxl | 3.1.5 | leitura e escrita de `.xlsx` |
| langdetect | 1.0.9 | detecção automática de idioma |
| Faker | 40.54.0 | dados falsos (tratamento `fake`) |
| HTML, CSS e JavaScript | — | tela web, sem framework nem build |
| Docker e Docker Compose | — | empacotamento e execução |
| pytest | — | testes de validadores, motor e arquivos |

```
Navegador ──► FastAPI ──► LangChain (Documents / DocumentTransformer / Runnable / TextSplitter)
                              └──► Presidio Analyzer (spaCy pt + en, reconhecedores BR e internacionais)
                              └──► Presidio Anonymizer (operadores custom: rótulo, máscara, hash, faker…)
```

## Subir com Docker

```bash
docker compose up -d --build
# UI:   http://localhost:47860
# Docs: http://localhost:47860/docs
```

- Porta não convencional **47860** (mude com `HOST_PORT=xxxxx docker compose up -d`).
- Modelos spaCy `lg` por padrão (melhor NER). Para imagem menor:
  `SPACY_MODEL_SIZE=md docker compose up -d --build`.
- O primeiro start leva ~30–60 s para carregar os modelos (veja `docker compose logs -f`).

## O que é detectado

| Grupo | Entidades |
|---|---|
| **Brasil** (reconhecedores próprios, `app/recognizers/br.py`) | CPF ✔DV, CNPJ numérico **e alfanumérico** ✔DV, PIS/PASEP/NIT ✔DV, Título de eleitor ✔DV, Cartão SUS ✔DV, CNH, RG, CEP, placa (antiga e Mercosul), telefone BR |
| **Internacional** (Presidio) | E-mail, cartão de crédito (Luhn), IBAN, IP, MAC, carteira cripto, telefone (várias regiões), SSN/ITIN/passaporte (EUA), NHS/NINO/passaporte (UK), NIF/NIE (ES), Codice Fiscale (IT), PESEL (PL), HETU (FI), Steuer-ID (DE), PAN/Aadhaar (IN), NRIC (SG), TFN/Medicare (AU), SIN (CA) |
| **NER (spaCy)** | Pessoa, local, organização, nacionalidade/religião, data |

✔DV = valida dígito verificador (um CPF com DV errado **não** é marcado).
RG, CNH e CEP sem formatação dependem de **palavras de contexto** ("RG", "CNH", "CEP"…)
para passar do limiar de confiança — isso evita marcar qualquer número como documento.

O idioma é detectado automaticamente (`langdetect`) e o texto é analisado com o
modelo spaCy correspondente. Os reconhecedores por padrão rodam nos dois idiomas.

## Tratamentos

| Opção | Exemplo |
|---|---|
| `replace` | `<BR_CPF_1>`, `<PERSON_2>` — o mesmo valor recebe sempre o mesmo rótulo no documento |
| `mask` | `***.***.***-**` |
| `redact` | `[REMOVIDO]` |
| `hash` | `<BR_CPF:3f9a1c...>` (SHA-256 com salt aleatório por requisição) |
| `fake` | dados falsos realistas (Faker pt_BR: CPF, CNPJ, nome, telefone…) |

Também é possível passar listas de termos que **sempre** devem ser anonimizados
(`deny_list`) ou **nunca** (`allow_list`).

## Arquivos suportados

| Entrada | Saída |
|---|---|
| `.txt .md .csv .tsv .json .log .xml .html .yaml` | mesmo formato |
| `.docx` | `.docx` mantendo formatação (substituição run a run, inclui tabelas, cabeçalhos e rodapés; limpa autor) |
| `.pdf` | `.pdf` com **redaction real** (o texto original é removido do arquivo, não apenas coberto) |
| `.xlsx` | `.xlsx` (células de texto e números longos) |

PDF escaneado (imagem) não é suportado — seria preciso OCR.

## API

```bash
# texto
curl -s localhost:47860/api/anonymize/text -H 'Content-Type: application/json' \
  -d '{"text":"Maria Souza, CPF 529.982.247-25, maria@ex.com","operator":"replace"}' | jq

# arquivo (o resumo vem no header X-PII-Summary)
curl -s -OJ -F file=@samples/exemplo.txt -F operator=mask localhost:47860/api/anonymize/file
```

Campos: `language` (`auto|pt|en`), `operator`, `score_threshold` (0–1),
`entities` (lista; vazio = padrão), `allow_list`, `deny_list`.
Lista de entidades disponíveis: `GET /api/entities`.

## Usando como guardrail em uma chain LangChain

```python
from app.engine import PIIEngine
from app.pipeline import build_pii_guardrail

engine = PIIEngine()
guardrail = build_pii_guardrail(engine)          # Runnable[str, str]
chain = guardrail | prompt | llm                 # o LLM nunca vê o PII
```

`PresidioAnonymizerTransformer` (um `BaseDocumentTransformer`) também pode ser
usado em pipelines de RAG para anonimizar documentos antes de indexá-los.

## Testes

```bash
docker compose run --rm -u root pii-guardrail sh -c "pip install -q pytest httpx && python -m pytest -q -p no:cacheprovider"
# ou localmente:
pip install -r requirements-dev.txt
python -m spacy download pt_core_news_sm && python -m spacy download en_core_web_sm
SPACY_MODEL_SIZE=sm pytest -q
```

## Estrutura

```
app/
  main.py               FastAPI (UI + API)
  engine.py             Presidio: NLP pt/en, registro de reconhecedores, sessão e operadores
  pipeline.py           LangChain: DocumentTransformer, text splitter, Runnables/guardrail
  files.py              txt/docx/pdf/xlsx -> Documents -> arquivo tratado
  recognizers/br.py     reconhecedores e validadores brasileiros
  static/index.html     tela
tests/                  testes de validadores, motor e arquivos
samples/exemplo.txt     texto de exemplo
```

## Limitações

- Detecção é probabilística: revise documentos críticos. Ajuste `score_threshold`
  (menor = pega mais, com mais falsos positivos).
- NER em textos curtos (células de planilha) é menos preciso que em parágrafos.
- Endereços completos dependem do NER; números isolados de residência podem escapar.
- URLs de hyperlinks em `.docx` (o destino do link) não são alteradas, só o texto visível.
