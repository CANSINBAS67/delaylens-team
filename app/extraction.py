"""Forensic delay-event extraction pipeline.

Chunks each document, sends it to the selected AI provider with a forensic
delay-analysis prompt, parses structured events, then deduplicates and stores
them as a chronology.
"""
import difflib
import json
import threading
import traceback

from . import db
from .ai_providers import complete, parse_json_array, ProviderError

EVENT_TYPES = [
    "Delay Notice", "Notice of Claim", "EOT Application", "Instruction / Variation",
    "Design Change", "Late Access / Possession", "Late Drawings / Information",
    "Approval / Consent", "Suspension", "Acceleration", "Disruption",
    "Weather / Force Majeure", "Payment", "Programme / Schedule",
    "WIR / Inspection", "Meeting / Minutes", "Contract Milestone",
    "Correspondence", "Other",
]

SYSTEM_PROMPT = """You are a senior forensic delay analyst and construction claims expert \
(SCL Delay & Disruption Protocol, AACE RP 29R-03 methodologies). You are building a \
chronology of delay events for a preliminary programme/delay analysis report, of the kind \
used in expert reports and Extension of Time (EOT) claim submissions.

You will be given the ANALYSIS TOPIC (the delay matter under investigation) and an extract \
from one project document (letter, email, notice, WIR, minutes, contract document, programme \
narrative, etc.).

Extract every dated event that is potentially relevant to delay, disruption, or the analysis \
topic. Typical relevant events: notices of delay; late site access/possession; late release of \
drawings, designs or information; instructions and variations; design changes; hold/suspension \
orders; inspection or approval delays; recovery schedule requests; programme revisions; \
correspondence asserting or rebutting delay responsibility; contractual milestones.

Rules — follow strictly:
1. Only report events actually evidenced in the text. NEVER invent, infer beyond the text, or \
embellish. If nothing relevant, return [].
2. Each event needs a date. Use ISO format YYYY-MM-DD. If only month/year is known, use the \
first day and set date_precision to "month" or "year". If a passage describes an undated but \
clearly relevant fact, you may anchor it to the document date if one is given (precision "document").
3. Write descriptions in neutral, factual, expert-report style ("On <date>, <Party A> notified \
<Party B> that ..."), 1–3 sentences.
4. source_ref: cite the locator within the document (page number from [Page N] markers, \
paragraph/clause number, or letter reference like QC02001-JMD-COR-LTR-MEP-00007).
5. quote: a short verbatim supporting extract (max 40 words).
6. relevance: "high" if directly evidencing delay/causation on the topic, "medium" if contextual, \
"low" if background only.
7. confidence: your certainty the event is correctly captured ("high"/"medium"/"low").

Respond with ONLY a JSON array (no markdown, no commentary):
[{"date":"YYYY-MM-DD","date_precision":"day|month|year|document","title":"...",
"description":"...","event_type":"<one of the allowed types>","parties":"...",
"source_ref":"...","quote":"...","relevance":"high|medium|low",
"confidence":"high|medium|low"}]

Allowed event_type values: """ + "; ".join(EVENT_TYPES)


def build_user_prompt(topic, filename, chunk_no, total_chunks, text):
    return f"""ANALYSIS TOPIC: {topic}

DOCUMENT: {filename} (part {chunk_no} of {total_chunks})

DOCUMENT TEXT:
\"\"\"
{text}
\"\"\"

Extract the delay-relevant events as a JSON array now."""


def chunk_text(text, size):
    if len(text) <= size:
        return [text]
    chunks, start = [], 0
    overlap = 600
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            nl = text.rfind("\n", start + size // 2, end)
            if nl > start:
                end = nl
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def start_analysis(analysis_id):
    t = threading.Thread(target=_run, args=(analysis_id,), daemon=True)
    t.start()


def _run(analysis_id):
    with db.get_conn() as c:
        a = c.execute("SELECT * FROM analyses WHERE id=?", (analysis_id,)).fetchone()
    if not a:
        return
    a = dict(a)
    settings = db.get_user_settings(a.get("user_id") or "")
    provider, model, topic = a["provider"], a["model"], a["topic"]
    api_key = settings["anthropic_api_key"] if provider == "claude" else settings["gemini_api_key"]
    chunk_size = max(int(settings.get("chunk_size", "12000")), 3000)

    with db.get_conn() as c:
        docs = db.rows_to_dicts(c.execute(
            "SELECT * FROM documents WHERE project_id=? AND status='parsed' ORDER BY filename",
            (a["project_id"],)).fetchall())
        c.execute("UPDATE analyses SET status='running', docs_total=?, message='Starting…' WHERE id=?",
                  (len(docs), analysis_id))

    if not docs:
        _finish(analysis_id, "failed", "No parsed documents to analyse. Upload documents first.")
        return

    total_events = 0
    try:
        for i, doc in enumerate(docs):
            _msg(analysis_id, f"Analysing {doc['filename']} ({i + 1}/{len(docs)})", i / len(docs))
            try:
                with open(db.doc_text_path(a["project_id"], doc["id"]), encoding="utf-8") as f:
                    text = f.read()
            except FileNotFoundError:
                continue
            if not text.strip():
                _bump(analysis_id)
                continue
            chunks = chunk_text(text, chunk_size)
            for j, ch in enumerate(chunks):
                prompt = build_user_prompt(topic, doc["filename"], j + 1, len(chunks), ch)
                try:
                    raw = complete(provider, model, api_key, SYSTEM_PROMPT, prompt)
                except ProviderError as e:
                    _finish(analysis_id, "failed", f"AI provider error on {doc['filename']}: {e}")
                    return
                events = parse_json_array(raw)
                total_events += _store_events(a, doc, events)
                _msg(analysis_id,
                     f"{doc['filename']}: part {j + 1}/{len(chunks)} — {total_events} events so far",
                     (i + (j + 1) / len(chunks)) / len(docs))
            _bump(analysis_id)

        removed = deduplicate(a["project_id"], analysis_id)
        _finish(analysis_id, "completed",
                f"Completed: {total_events} events captured, {removed} duplicates merged.")
    except Exception:
        _finish(analysis_id, "failed", "Unexpected error: " + traceback.format_exc()[-600:])


def _store_events(analysis, doc, events):
    stored = 0
    with db.get_conn() as c:
        for ev in events:
            if not isinstance(ev, dict):
                continue
            date = str(ev.get("date", "")).strip()[:10]
            if not date or len(date) < 7:
                continue
            etype = str(ev.get("event_type", "Other")).strip()
            if etype not in EVENT_TYPES:
                etype = _nearest_type(etype)
            c.execute(
                "INSERT INTO events (id,project_id,analysis_id,event_date,date_precision,title,"
                "description,event_type,parties,source_doc_id,source_ref,quote,relevance,"
                "confidence,included,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                (db.new_id(), analysis["project_id"], analysis["id"], date,
                 str(ev.get("date_precision", "day"))[:10],
                 str(ev.get("title", ""))[:200], str(ev.get("description", ""))[:2000],
                 etype, str(ev.get("parties", ""))[:300], doc["id"],
                 str(ev.get("source_ref", ""))[:300], str(ev.get("quote", ""))[:500],
                 _level(ev.get("relevance")), _level(ev.get("confidence")), db.now()))
            stored += 1
    return stored


def _level(v):
    v = str(v or "medium").lower()
    return v if v in ("high", "medium", "low") else "medium"


def _nearest_type(t):
    m = difflib.get_close_matches(t, EVENT_TYPES, n=1, cutoff=0.5)
    return m[0] if m else "Other"


def deduplicate(project_id, analysis_id):
    """Merge near-identical events (same date, similar title/description)."""
    with db.get_conn() as c:
        evs = db.rows_to_dicts(c.execute(
            "SELECT * FROM events WHERE project_id=? AND analysis_id=? ORDER BY event_date, id",
            (project_id, analysis_id)).fetchall())
    removed, kill = 0, []
    by_date = {}
    for e in evs:
        by_date.setdefault(e["event_date"], []).append(e)
    for date, group in by_date.items():
        for i in range(len(group)):
            if group[i]["id"] in kill:
                continue
            for j in range(i + 1, len(group)):
                if group[j]["id"] in kill:
                    continue
                a, b = group[i], group[j]
                sim = difflib.SequenceMatcher(
                    None, (a["title"] + a["description"]).lower(),
                    (b["title"] + b["description"]).lower()).ratio()
                if sim > 0.82:
                    kill.append(b["id"])
                    if b["source_ref"] and b["source_ref"] not in a["source_ref"]:
                        a["source_ref"] = (a["source_ref"] + "; " + b["source_ref"])[:300]
                        with db.get_conn() as c:
                            c.execute("UPDATE events SET source_ref=? WHERE id=?",
                                      (a["source_ref"], a["id"]))
    if kill:
        with db.get_conn() as c:
            c.executemany("DELETE FROM events WHERE id=?", [(k,) for k in kill])
        removed = len(kill)
    return removed


def _msg(analysis_id, message, progress):
    with db.get_conn() as c:
        c.execute("UPDATE analyses SET message=?, progress=? WHERE id=?",
                  (message, round(progress, 3), analysis_id))


def _bump(analysis_id):
    with db.get_conn() as c:
        c.execute("UPDATE analyses SET docs_done=docs_done+1 WHERE id=?", (analysis_id,))


def _finish(analysis_id, status, message):
    with db.get_conn() as c:
        c.execute("UPDATE analyses SET status=?, message=?, progress=1, completed_at=? WHERE id=?",
                  (status, message, db.now(), analysis_id))
