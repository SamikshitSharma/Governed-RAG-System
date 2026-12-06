"use client";

import { ArrowLeft, FileText, Plus, RotateCw, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { label, readJson, RequestError } from "./workspace";
import type { Send } from "./workspace";

type DocumentRecord = {
  document_id: string; version_id: string; filename: string; title: string; authority: string;
  provenance: string; scope: string; effective: string; expires: string | null; chunk_count: number;
};
type Version = Omit<DocumentRecord, "document_id"> & { state: "active" | "retired"; created_at: number };
type AuditEntry = {
  seq: number; request_id: string; actor: string; role: string; action: string; result: string;
  document_id: string | null; version_id: string | null; previous_authority: string | null;
  resulting_authority: string | null; reason: string | null; at: number;
};
type Operation = "create" | "replace" | "reclassify" | "delete";
type Edit = { operation: "create"; record?: undefined } | { operation: Exclude<Operation, "create">; record: DocumentRecord };

const authorities = ["public","employee","engineering","management","legal","executive","financial","strategic"];
const operationLabels = {create:"Upload document", replace:"Replace document", reclassify:"Reclassify document", delete:"Delete document"};
const statusMessages: Record<string, string> = {
  "duplicate-active-filename": "A document with this filename is already active. Open that document to replace it.",
  "filename-or-identifier-conflict": "The server rejected a duplicate filename or identifier.",
  "active-catalog-capacity": "This change exceeds the active catalog’s chunk limit. Use fewer paragraphs or free capacity before retrying. Your form is still open.",
  "invalid-filename": "Use a simple .txt filename with letters, numbers, spaces, underscores, periods or hyphens.",
};
const timestamp = (value: number) => new Date(value * 1000).toLocaleString();

function Message({ text, error }: { text: string; error?: boolean }) {
  if (!text) return null;
  return <p className={error ? "notice alert" : "notice"} role={error ? "alert" : "status"}>{text}</p>;
}

function DocumentDetails({ record, send, history }: {record: DocumentRecord; send: Send; history: boolean}) {
  const [versions, setVersions] = useState<{versions: Version[]; has_more: boolean} | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!loading) return;
    const ctrl = new AbortController();
    send("/api/catalog-history?document_id=" + encodeURIComponent(record.document_id), {signal: ctrl.signal})
      .then(readJson<{versions: Version[]; has_more: boolean}>)
      .then(value => { if (!ctrl.signal.aborted) { setVersions(value); setLoading(false); } })
      .catch(() => { if (!ctrl.signal.aborted) { setError("The version history is unavailable. Refresh the inventory and try again."); setLoading(false); } });
    return () => ctrl.abort();
  }, [send, record.document_id, loading]);

  return <div className="document-detail">
    <h3><FileText size={17}/>{record.title}</h3>
    <dl className="definition-grid">
      <div><dt>Document ID</dt><dd className="hash">{record.document_id}</dd></div>
      <div><dt>Active version</dt><dd className="hash">{record.version_id}</dd></div>
      <div><dt>Classification</dt><dd>{label(record.authority)}</dd></div>
      <div><dt>Provenance</dt><dd>{record.provenance}</dd></div>
      <div><dt>Scope</dt><dd>{record.scope}</dd></div>
      <div><dt>Effective / expires</dt><dd>{record.effective} / {record.expires ?? "No expiry"}</dd></div>
    </dl>
    {history && <div className="history">
      <button type="button" className="secondary" onClick={() => {
        if (versions) setVersions(null);
        else { setError(""); setLoading(true); }
      }} disabled={loading}>{loading ? "Loading versions…" : versions ? "Hide version history" : "Load version history"}</button>
      <Message text={error} error/>
      {versions && <>
        <p className="muted">Authorized version metadata. Retired versions are excluded from retrieval.</p>
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Document versions">
          <table><thead><tr><th scope="col">Version</th><th scope="col">State</th><th scope="col">Classification</th><th scope="col">Created</th></tr></thead>
            <tbody>{versions.versions.map(item => <tr key={item.version_id}>
              <td className="hash">{item.version_id}</td><td>{label(item.state)}</td>
              <td>{label(item.authority)}</td><td>{timestamp(item.created_at)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {versions.has_more && <p className="muted">Showing the 100 most recent authorized versions.</p>}
      </>}
    </div>}
  </div>;
}

function MutationDialog({ edit, send, close, complete, conflict }: {
  edit: Edit; send: Send; close: () => void; complete: (state: string) => void; conflict: (message: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const {operation, record} = edit;
  const upload = operation === "create" || operation === "replace";
  useEffect(() => {
    dialog.current?.showModal();
    return () => request.current?.abort();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const payload: Record<string, string> = {operation};
    if (record) {
      payload.document_id = record.document_id;
      payload.version_id = record.version_id;
    }
    const ctrl = new AbortController();
    request.current = ctrl;
    setError("");
    setBusy(true);
    try {
      if (operation !== "delete") payload.authority = String(data.get("authority") ?? "");
      if (upload) {
        const file = data.get("file");
        if (!(file instanceof File) || !file.size || file.size > 24 * 1024 || !file.name.toLowerCase().endsWith(".txt")) {
          throw new Error("Choose a nonempty TXT file up to 24 KiB.");
        }
        for (const field of ["title", "scope", "effective", "expires"]) {
          const value = String(data.get(field) ?? "").trim();
          if (value) payload[field] = value;
        }
        payload.filename = file.name;
        let bytes = "";
        for (const code of new Uint8Array(await file.arrayBuffer())) bytes += String.fromCharCode(code);
        payload.content_b64 = btoa(bytes);
      }
      const result = await send("/api/catalog", {method:"POST", signal: ctrl.signal, headers:{"Content-Type":"application/json"},
        body: JSON.stringify(payload)}).then(readJson<{state: string}>);
      if (!ctrl.signal.aborted) {
        dialog.current?.close();
        complete(result.state);
      }
    } catch (failure) {
      if (ctrl.signal.aborted) return;
      if (failure instanceof RequestError) {
        const stale = failure.status === 409 && failure.message === "version-precondition-failed";
        const unavailable = failure.status === 404 && failure.message === "document-not-found";
        if (record && (stale || unavailable)) {
          dialog.current?.close();
          conflict(stale
            ? "The document changed. Review the refreshed inventory and select the current version before retrying."
            : "This document is no longer available. The inventory has been refreshed.");
          return;
        }
        setError(statusMessages[failure.message] ?? (failure.status === 429 ? "The operation limit was reached. Wait a minute and try again."
          : failure.status === 403 ? "This account cannot change documents."
          : failure.status === 409 ? "The catalog rejected a conflicting change. Review the form before retrying."
          : failure.status === 422 ? "The server rejected the filename, classification or document contents. Check the TXT requirements and dates."
          : "The catalog could not complete the request. Refresh the inventory before retrying."));
      } else setError(failure instanceof Error ? failure.message : "The document request failed.");
    } finally { if (!ctrl.signal.aborted) setBusy(false); }
  }

  return <dialog ref={dialog} aria-labelledby="edit-title" onCancel={event => {
    if (busy) event.preventDefault();
  }} onClose={close}>
    <form className="form-stack" onSubmit={submit}>
      <h2 id="edit-title">{operationLabels[operation]}</h2>
      {record && <div className="version-target"><strong>{record.title}</strong><small>Expected version <span className="hash">{record.version_id}</span></small></div>}
      {operation === "delete" && <p>The document and its versions will leave active retrieval. Retired data remains in the restricted catalog under the current retention policy.</p>}
      {operation === "reclassify" && <p>The new classification creates a new version and updates which roles can retrieve it.</p>}
      {upload && <p className="muted">Use a fictional UTF-8 TXT file up to 24 KiB. Separate paragraphs with blank lines.</p>}
      <fieldset disabled={busy} className="form-stack">
        {operation !== "delete" && <label>Classification
          <select name="authority" defaultValue={record?.authority ?? "public"} required>
            {authorities.map(item => <option value={item} key={item}>{label(item)}</option>)}
          </select>
        </label>}
        {upload && <>
          <label>TXT file<input name="file" type="file" accept=".txt,text/plain" required/></label>
          <label>Title<input name="title" maxLength={160} defaultValue={record?.title} required/></label>
          <label>Scope<input name="scope" maxLength={160} defaultValue={record?.scope}/></label>
          <div className="form-grid">
            <label>Effective date<input name="effective" type="date" defaultValue={record?.effective}/></label>
            <label>Expires on<input name="expires" type="date" defaultValue={record?.expires ?? undefined}/></label>
          </div>
        </>}
      </fieldset>
      <Message text={error} error/>
      {busy && <p role="status">Waiting for catalog validation and publication…</p>}
      <div className="form-actions"><button type="button" className="secondary" disabled={busy} onClick={() => dialog.current?.close()}>Cancel</button>
        <button className={operation === "delete" ? "danger" : "primary"} disabled={busy}>
          {operation === "delete" ? "Confirm deletion" : operationLabels[operation]}
        </button>
      </div>
    </form>
  </dialog>;
}

export default function CatalogPanel({ send, admin, history, generation, onMutation, initialDocument }: {
  send: Send; admin: boolean; history: boolean; generation?: number; onMutation: () => void; initialDocument?: string;
}) {
  const [data, setData] = useState<{docs: DocumentRecord[]; generation?: number; revision: number} | null>(null);
  const [search, setSearch] = useState("");
  const [classification, setClassification] = useState("");
  const [selection, setSelection] = useState(initialDocument ?? "");
  const [edit, setEdit] = useState<Edit | null>(null);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const tableHeading = useRef<HTMLHeadingElement>(null);
  const detailsRegion = useRef<HTMLDivElement>(null);
  const selectionTrigger = useRef<HTMLButtonElement | null>(null);
  const openingCitation = useRef(Boolean(initialDocument));

  useEffect(() => {
    const ctrl = new AbortController();
    send("/api/catalog", {signal: ctrl.signal}).then(readJson<{documents: DocumentRecord[]}>)
      .then(value => { if (!ctrl.signal.aborted) { setData({docs: value.documents, generation, revision}); setError(""); } })
      .catch(() => { if (!ctrl.signal.aborted) { setData(null); setError("The authorized document inventory could not be loaded."); } });
    return () => ctrl.abort();
  }, [generation, revision, send]);

  const latest = data?.generation === generation && data?.revision === revision ? data : null;
  const docs = latest?.docs ?? [];
  const record = docs.find(item => item.document_id === selection);
  useEffect(() => {
    if (openingCitation.current && latest) {
      openingCitation.current = false;
      if (record) detailsRegion.current?.focus();
      else setFeedback("The cited document is no longer available to this session.");
    }
  }, [latest, record]);
  const term = search.trim().toLocaleLowerCase();
  const visible = docs.filter(item => (!classification || item.authority === classification) &&
    (!term || [item.title, item.filename, item.document_id, item.version_id].some(value => value.toLocaleLowerCase().includes(term))));
  const refresh = () => { setError(""); setSelection(""); setRevision(value => value + 1); };

  function closeRecord() {
    setSelection("");
    requestAnimationFrame(() => (selectionTrigger.current ?? tableHeading.current)?.focus());
  }

  return <section className="surface catalog" aria-labelledby="catalog-heading" data-record-open={Boolean(record)}>
    <div className="section-heading">
      <div><h2 id="catalog-heading" ref={tableHeading} tabIndex={-1}>Document inventory</h2>
        {latest && <p className="muted">{visible.length} of {docs.length} authorized documents</p>}</div>
      <div className="action-group"><button className="secondary" onClick={refresh}><RotateCw size={16}/> Refresh</button>
        {admin && <button className="primary" onClick={() => { setFeedback(""); setEdit({operation:"create"}); }}><Plus size={17}/> Upload document</button>}</div>
    </div>
    <div className="table-filters">
      <label><span>Search documents</span><div className="search-field"><Search size={17}/>
        <input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Title, filename or ID"/>
      </div></label>
      <label>Classification<select value={classification} onChange={event => setClassification(event.target.value)}>
        <option value="">All classifications</option>
        {authorities.filter(value => docs.some(item => item.authority === value)).map(value => <option key={value} value={value}>{label(value)}</option>)}
      </select></label>
    </div>
    <Message text={feedback}/>
    <Message text={error} error/>
    {!latest && !error && <p role="status" className="table-state">Loading authorized documents…</p>}
    {latest && visible.length === 0 && <p className="table-state">{docs.length ? "No documents match your filters." : "No documents are available to your role."}</p>}
    <div className="archive-workspace">
    <div id="selected-document" className="archive-selection" ref={detailsRegion} tabIndex={-1} aria-label="Selected document">
      {record && <>
        <button className="text-button archive-return" onClick={closeRecord}><ArrowLeft size={16}/> Back to documents</button>
        <DocumentDetails key={record.version_id} record={record} history={history} send={send}/>
        {admin && <div className="action-group document-actions">
          {(["replace", "reclassify", "delete"] as const).map(operation => <button key={operation}
            className={operation === "delete" ? "secondary critical" : "secondary"}
            onClick={() => { setFeedback(""); setEdit({operation, record}); }}>{operationLabels[operation]}</button>)}
        </div>}
      </>}
      {!record && !!visible.length && <p className="archive-empty">Select a document to inspect its version and effective dates.</p>}
    </div>
    {!!visible.length && <div className="archive-index" role="region" aria-label="Authorized document inventory">
      <div className="archive-columns technical" aria-hidden="true">
        <span>Document</span><span>Classification</span><span>Current version</span><span>Effective</span>
      </div>
      <ul className="archive-list">{visible.map(item => <li key={item.document_id} className={selection === item.document_id ? "selected" : ""}>
          <div className="archive-title"><FileText size={18} aria-hidden="true"/><div>
            <button className="table-link" aria-expanded={selection === item.document_id} aria-controls="selected-document"
            onClick={event => {
              if (selection === item.document_id) closeRecord();
              else {
                selectionTrigger.current = event.currentTarget;
                setSelection(item.document_id);
                requestAnimationFrame(() => detailsRegion.current?.focus());
              }
            }}>{item.title}</button><small>{item.filename}</small></div>
          </div>
          <dl className="archive-meta">
            <div><dt>Classification</dt><dd>{label(item.authority)}</dd></div>
            <div><dt>Current version</dt><dd><code title={item.version_id}>{item.version_id.slice(0, 10)}</code></dd></div>
            <div><dt>Effective</dt><dd><time className="technical" dateTime={item.effective}>{item.effective}</time></dd></div>
          </dl>
        </li>)}</ul>
    </div>}
    </div>
    {edit && <MutationDialog edit={edit} send={send} close={() => setEdit(null)}
      complete={state => { setEdit(null); setFeedback(state === "deleted" ? "Document removed from active retrieval." :
        "The new version is active."); refresh(); onMutation(); requestAnimationFrame(() => tableHeading.current?.focus()); }}
      conflict={message => { setEdit(null); setFeedback(message);
        refresh(); onMutation(); requestAnimationFrame(() => tableHeading.current?.focus()); }}/>}
  </section>;
}

export function AuditPanel({ send }: { send: Send }) {
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const ctrl = new AbortController();
    send("/api/catalog-audit", {signal: ctrl.signal}).then(readJson<{events: AuditEntry[]}>)
      .then(data => { if (!ctrl.signal.aborted) { setEntries(data.events); setError(""); } })
      .catch(() => { if (!ctrl.signal.aborted) { setEntries(null); setError("The administrative audit is unavailable."); } });
    return () => ctrl.abort();
  }, [revision, send]);

  const shown = entries?.filter(entry => !result || entry.result === result) ?? [];
  return <section className="surface audit-ledger">
    <div className="section-heading"><div><h2>Mutation records</h2><p className="muted">Up to 100 recent records, newest first.</p></div>
      <button className="secondary" onClick={() => { setEntries(null); setError(""); setRevision(value => value + 1); }}><RotateCw size={16}/> Refresh</button></div>
    <label className="audit-filter">Result<select value={result} onChange={event => setResult(event.target.value)}>
      <option value="">All results</option>
      {[...new Set(entries?.map(entry => entry.result))].map(value => <option key={value} value={value}>{label(value)}</option>)}
    </select></label>
    <Message text={error} error/>
    {!entries && !error && <p role="status">Loading mutation records…</p>}
    {entries && !shown.length && <p>No matching mutation records.</p>}
    {!!shown.length && <div className="table-wrap" tabIndex={0} role="region" aria-label="Mutation audit records">
      <table><thead><tr><th scope="col" className="audit-wide">Timestamp</th><th scope="col" className="audit-wide">Actor</th>
        <th scope="col">Operation</th><th scope="col">Result</th><th scope="col">Record</th></tr></thead>
        <tbody>{shown.map(entry => <tr key={entry.seq}>
          <td className="audit-wide"><time className="technical" dateTime={new Date(entry.at * 1000).toISOString()}>{timestamp(entry.at)}</time></td>
          <td className="audit-wide"><strong>{entry.actor}</strong><small>{label(entry.role)}</small></td>
          <td>{label(entry.action)}
            <div className="audit-compact">
              <small>{entry.actor} · {label(entry.role)}</small>
              <time className="technical" dateTime={new Date(entry.at * 1000).toISOString()}>{timestamp(entry.at)}</time>
            </div></td>
          <td><span className={"badge " + (entry.result === "rejected" ? "refuse" : "neutral")}>{label(entry.result)}</span></td>
          <td><details><summary>Details</summary><dl className="audit-details">
            <dt>Transaction</dt><dd className="hash">{entry.request_id}</dd>
            {entry.document_id && <><dt>Document</dt><dd className="hash">{entry.document_id}</dd></>}
            {entry.version_id && <><dt>Version</dt><dd className="hash">{entry.version_id}</dd></>}
            {(entry.previous_authority || entry.resulting_authority) && <><dt>Classification</dt>
              <dd>{entry.previous_authority ?? "—"} → {entry.resulting_authority ?? "—"}</dd></>}
            {entry.reason && <><dt>Reason</dt><dd>{entry.reason}</dd></>}
          </dl></details></td>
        </tr>)}</tbody>
      </table>
    </div>}
    <p className="muted audit-note">These records describe administrative mutations. Query release stages are available in the Governance Inspector.</p>
  </section>;
}
