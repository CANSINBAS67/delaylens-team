# DelayLens Team Edition — Preliminary Programme / Delay Analysis Reporting Kit

**Team Edition adds:** online multi-user operation (sign-in with a team invite code),
per-user Claude/Gemini API keys, and document intake from SharePoint/OneDrive links,
AWS S3 buckets, direct file URLs, or a folder on the server — alongside drag-and-drop
upload. See **DEPLOY.md** to put it online for your team (Render/Railway/Docker).

A local-first software kit for construction delay / claims consultancies. It ingests
uncategorised project documentation (letters, emails, notices, WIRs, minutes, contract
documents, programme narratives), reviews it with AI acting as a forensic delay analyst,
and produces a **chronology of delay events** — dated, typed, described in expert-report
style, and referenced back to the source file — ready to drop into a preliminary delay
analysis report.

## Quick start

```bash
cd delaylens
python -m venv .venv
.venv\Scripts\activate        # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python run.py
```

Open **http://127.0.0.1:8990** in your browser.

## First-time setup

1. The **first account registered becomes admin** and receives a team invite code
   (visible in Settings) — share it with colleagues so they can register.
2. Each user opens **Settings** and pastes their own **Anthropic (Claude)** and/or
   **Google (Gemini)** API key. Keys are stored only in the server's SQLite database.
2. Use **Test Claude / Test Gemini** to confirm connectivity.
3. No key yet? Choose **Demo mode** when running an analysis — it produces sample
   events from date patterns so you can trial the full workflow offline.

## Workflow

1. **Create a project** — one per delay study / claim.
2. **Upload documents** — drag-and-drop. Supported: PDF, .docx, .xlsx/.xlsm,
   .eml, .msg, .txt, .csv, .md. Scanned (image-only) PDFs are flagged; OCR them first
   (e.g. `ocrmypdf`) for best capture.
3. **Run Analysis** — describe the topic, e.g.
   *"Delays to MEP works arising from late civil/blockwork completion, late access to
   buildings and pending specialist drawings (TF1, VF1, VC1, TR2, DR3)"*.
   Every parsed document is chunked and reviewed by the AI with a forensic
   delay-analysis prompt (SCL Protocol / AACE RP 29R-03 framing); events are extracted
   with date, type, parties, verbatim quote, source reference, relevance and confidence,
   then de-duplicated.
4. **Review the Chronology** — filter by type/relevance/text, edit descriptions inline,
   re-classify types, exclude events from the export, delete false positives.
5. **Export** —
   - **Word chronology** (.docx): numbered report paragraphs ("On 18 November 2023, …")
     with superscript source references, matching typical expert-report style.
   - **Excel event register** (.xlsx): filterable table with all fields.

## Architecture

```
delaylens/
├── run.py                  # entry point (uvicorn)
├── requirements.txt
├── app/
│   ├── main.py             # FastAPI routes (projects, documents, analyses, events, exports, settings)
│   ├── db.py               # SQLite persistence (WAL, thread-safe)
│   ├── parsers.py          # PDF / DOCX / XLSX / EML / MSG / TXT extraction
│   ├── ai_providers.py     # Claude + Gemini REST clients, demo provider, JSON repair
│   ├── extraction.py       # forensic prompt, chunking, background pipeline, dedupe
│   ├── exports.py          # .docx report section + .xlsx register generators
│   └── static/index.html   # single-page UI
└── data/                   # created at runtime: DB, uploads, extracted text
```

## Notes for consultancies

- **Accuracy controls**: the prompt forbids invention, requires verbatim supporting
  quotes and per-event confidence; the review screen is designed for analyst
  verification before anything reaches a report. Treat output as *preliminary* —
  it supports, not replaces, expert review.
- **Cost/scale**: documents are chunked (~12k chars, configurable in Settings). For
  large record sets, Gemini Flash is economical for a first pass; re-run key documents
  with Claude for higher fidelity.
- **Privacy**: everything runs locally; documents go only to the AI provider you select.
- **Deployment as SaaS**: the app is a standard FastAPI service — containerise and put
  behind your auth layer (e.g. `uvicorn app.main:app` behind nginx + SSO) to serve
  multiple consultants.

## Disclaimer

DelayLens produces preliminary analyst-support output. Chronologies must be verified
against source documents by a qualified delay analyst before use in claims,
adjudication, arbitration or litigation.
