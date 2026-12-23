"use client";

import { ArrowRight, ExternalLink, Plus, RotateCw, Search, X } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { reducedMotion } from "./scene";
import { classificationBasis, label, originName, readJson, RequestError } from "./workspace";
import type { ProvenanceDetail, Send } from "./workspace";

type DocumentRecord = {
  document_id: string; version_id: string; filename: string; title: string; authority: string;
  provenance: string; scope: string; effective: string; expires: string | null; chunk_count: number;
  /** "publication_revision": the date is the publisher's revision date and no effective date was stated. */
  date_basis?: "effective" | "publication_revision";
  provenance_detail?: ProvenanceDetail;
};
type Version = Omit<DocumentRecord, "document_id"> & { state: "active" | "retired"; created_at: number };
type Operation = "create" | "replace" | "reclassify" | "delete";
type Edit = { operation: "create"; record?: undefined } | { operation: Exclude<Operation, "create">; record: DocumentRecord };

const authorities = ["public","employee","engineering","management","legal","executive","financial","strategic"];
const operationLabels = {create:"Upload document", replace:"Replace document", reclassify:"Reclassify document", delete:"Delete document"};
const statusMessages: Record<string, string> = {
  "filename-or-identifier-conflict": "A document with this filename is already active. Open that document to replace it.",
  "active-catalog-capacity": "This change exceeds the active catalog’s chunk limit. Use fewer paragraphs or free capacity before retrying. Your form is still open.",
  "plain-text-filename-required": "Use a simple .txt filename with letters, numbers, spaces, underscores, periods or hyphens.",
  "valid-utf8-text-required": "This file is not UTF-8 text. Save it with UTF-8 encoding and choose it again.",
  "plain-text-content-required": "This file is not plain text. Choose a TXT file without control characters or markup.",
  "section-or-chunk-limit": "Use at most 20 paragraphs of up to 1,500 bytes each, separated by blank lines.",
  "empty-document": "This file contains no readable text.",
  "invalid-effective-dates": "The expiry date must be later than the effective date.",
};
/** "Grants MR6: Grant Agreements" reads as a short code above a name; other titles are all name. */
function spine(name: string) {
  const parts = /^(\D{2,12}\d+):?\s+(.+)$/.exec(name) ?? /^([^:]{2,12}):\s+(.+)$/.exec(name);
  return parts ? { code: parts[1], title: parts[2] } : { code: "", title: name };
}
const timestamp = (value: number) => new Date(value * 1000).toLocaleString();

function Message({ text, error }: { text: string; error?: boolean }) {
  if (!text) return null;
  return <p key={text} className={error ? "notice alert" : "notice"} role={error ? "alert" : "status"}>{text}</p>;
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

  const detail = record.provenance_detail;
  const basis = detail && classificationBasis(detail);
  const source = detail ? detail.source.replace(/^Authentic public source: /, "") : record.provenance;
  const url = /https:\/\/www\.gov\.uk\/[^\s;)]+/.exec(source)?.[0];
  return <>
    <h3>{record.title}</h3>
    <p className="record-class"><span className="class-chip">{label(record.authority)}</span>{basis && <small>{basis}</small>}</p>
    <dl className="facts">
      <div><dt>{detail ? "Source provenance" : "Provenance"}</dt><dd>{detail && <strong>{originName(detail)}</strong>}<span className="provenance-text">{url ? source.replace(url + " ", "").replace(url, "") : source}</span>
        {url && <a href={url} target="_blank" rel="noreferrer noopener">Open on GOV.UK <ExternalLink size={13} aria-hidden="true"/></a>}</dd></div>
      <div><dt>Scope</dt><dd>{record.scope}</dd></div>
      {record.date_basis === "publication_revision"
        ? <div><dt>Publication revision</dt><dd>{record.effective}<small>Effective date not stated by the source</small></dd></div>
        : <div><dt>Effective / expires</dt><dd>{record.effective} / {record.expires ?? "No expiry"}</dd></div>}
      <div><dt>File</dt><dd>{record.filename}</dd></div>
      <div><dt>Document ID</dt><dd><code>{record.document_id}</code></dd></div>
      <div><dt>Active version</dt><dd><code>{record.version_id}</code></dd></div>
    </dl>
    {history && <div className="history">
      <button type="button" className="button quiet" aria-expanded={Boolean(versions)} onClick={() => {
        if (versions) setVersions(null);
        else { setError(""); setLoading(true); }
      }} disabled={loading}>{loading ? "Loading versions…" : versions ? "Hide version history" : "Load version history"}</button>
      <Message text={error} error/>
      {versions && <>
        <ol className="version-thread" aria-label="Document versions">{versions.versions.map((item, index) => <li key={item.version_id} data-state={item.state} style={{ "--at": index } as React.CSSProperties}>
          <strong>{label(item.state)}</strong> <span>{label(item.authority)}</span><time dateTime={new Date(item.created_at * 1000).toISOString()}>{timestamp(item.created_at)}</time>
          <code>{item.version_id}</code>{item.provenance_detail && <small>{originName(item.provenance_detail)}</small>}</li>)}</ol>
        <p className="muted">{versions.has_more ? "Showing the 100 most recent authorized versions. " : ""}Retired versions are excluded from retrieval.</p>
      </>}
    </div>}
  </>;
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
  const [authority, setAuthority] = useState(record?.authority ?? "public");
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

  return <dialog ref={dialog} className={"sheet " + operation} aria-labelledby="edit-title" onCancel={event => {
    if (busy) event.preventDefault();
  }} onClose={close}>
    <form className="form-stack" onSubmit={submit}>
      <h2 id="edit-title">{operationLabels[operation]}</h2>
      {record && <div className="version-target"><strong>{record.title}</strong><small>Expected version <code>{record.version_id}</code></small></div>}
      {operation === "reclassify" && record && <p className="class-shift" aria-live="polite"><span className="class-chip">{label(record.authority)}</span><ArrowRight size={18} aria-label="becomes"/>
        <span className="class-chip next" key={authority} data-same={authority === record.authority || undefined}>{label(authority)}</span></p>}
      {operation === "delete" && <p>The document and its versions will leave active retrieval. Retired data remains in the restricted catalog under the current retention policy.</p>}
      {operation === "reclassify" && <p>The new classification creates a new version and updates which roles can retrieve it.</p>}
      {upload && <p className="muted">Use a UTF-8 TXT file up to 24 KiB that contains no confidential or personal data. Separate paragraphs with blank lines.</p>}
      <fieldset disabled={busy} className="form-stack">
        {operation !== "delete" && <label>Classification
          <select name="authority" value={authority} onChange={event => setAuthority(event.target.value)} required>
            {authorities.map(item => <option value={item} key={item}>{label(item)}</option>)}
          </select>
        </label>}
        {upload && <>
          <label>TXT file<input name="file" type="file" accept=".txt,text/plain" required/></label>
          <label>Title<input name="title" maxLength={160} defaultValue={record?.title} required/></label>
          <label>Scope<input name="scope" maxLength={160} defaultValue={record?.scope}/></label>
          <div className="form-grid">
            <label>Effective date<input name="effective" type="date"
              defaultValue={record?.date_basis === "publication_revision" ? undefined : record?.effective}/></label>
            <label>Expires on<input name="expires" type="date" defaultValue={record?.expires ?? undefined}/></label>
          </div>
        </>}
      </fieldset>
      <Message text={error} error/>
      {busy && <p role="status" className="loading-line">Waiting for catalog validation and publication…</p>}
      <div className="button-row end"><button type="button" className="button quiet" disabled={busy} onClick={() => dialog.current?.close()}>Cancel</button>
        <button className={"button " + (operation === "delete" ? "danger" : "primary")} disabled={busy}>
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
  const [filter, setFilter] = useState("");
  const [selection, setSelection] = useState(initialDocument ?? "");
  const [edit, setEdit] = useState<Edit | null>(null);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [publication, setPublication] = useState("");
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
  // A classification that has left the inventory no longer filters it.
  const classification = docs.some(item => item.authority === filter) ? filter : "";
  const term = search.trim().toLocaleLowerCase();
  const visible = docs.filter(item => (!classification || item.authority === classification) &&
    (!term || [item.title, item.filename, item.document_id, item.version_id].some(value => value.toLocaleLowerCase().includes(term))));
  const shelf = useMemo(() => {
    const groups = new Map<string, DocumentRecord[]>();
    for (const item of latest?.docs ?? []) groups.set(item.scope, [...groups.get(item.scope) ?? [], item]);
    return [...groups].map(([name, items]) => ({ name, items })).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  }, [latest]);
  // One plate per publication only makes sense when documents share a scope.
  const shelved = shelf.length > 1 && shelf.length <= 28;
  const matches = new Set(visible);
  const chosen = shelved && !term ? shelf.find(group => group.name === publication && group.items.some(item => matches.has(item))) : undefined;
  const listed = (chosen ? chosen.items.filter(item => matches.has(item)) : visible)
    .toSorted((a, b) => a.filename.localeCompare(b.filename, undefined, { numeric: true }));
  const rows = listed.slice(0, chosen || term || !shelved ? listed.length : 24);
  // The record beside the list always belongs to a row in it. A filter, search or new inventory that
  // removes the row closes the record instead of leaving another document's details on screen.
  const record = rows.find(item => item.document_id === selection);
  useEffect(() => {
    if (!latest || !selection) return;
    if (openingCitation.current) {
      openingCitation.current = false;
      const cited = latest.docs.find(item => item.document_id === selection);
      if (cited) {
        setPublication(cited.scope);
        requestAnimationFrame(() => detailsRegion.current?.focus({ preventScroll: true }));
        return;
      }
      setFeedback("The cited document is no longer available to this session.");
    }
    if (!record) setSelection("");
  }, [latest, selection, record]);
  const refresh = () => { setError(""); setSelection(""); setRevision(value => value + 1); };

  function closeRecord() {
    setSelection("");
    requestAnimationFrame(() => (selectionTrigger.current?.isConnected ? selectionTrigger.current : tableHeading.current)?.focus());
  }

  useLayoutEffect(() => {
    // Keep the open plate in view on narrow screens, where the shelf scrolls sideways.
    if (publication) document.querySelector(".shelf [aria-pressed=true]")?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [publication]);

  const heading = term ? "Matching documents" : chosen ? chosen.name : "All documents";
  return <section className="catalog" aria-labelledby="catalog-heading" data-record-open={Boolean(record)}>
    <header className="section-bar">
      <div><h2 id="catalog-heading" ref={tableHeading} tabIndex={-1}>Document inventory</h2>
        {latest && <p className="muted" aria-live="polite">{visible.length === docs.length ? docs.length + " authorized documents" : visible.length + " of " + docs.length + " authorized documents"}
          {shelved && " in " + shelf.length + " publications"}</p>}</div>
      <label className="search-field"><span className="sr-only">Search documents</span><Search size={17} aria-hidden="true"/>
        <input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Title, filename or ID"/></label>
      <div className="button-row"><button className="button quiet" onClick={refresh}><RotateCw size={15}/> Refresh</button>
        {admin && <button className="button primary" onClick={() => { setFeedback(""); setEdit({operation:"create"}); }}><Plus size={16}/> Upload document</button>}</div>
    </header>
    <Message text={feedback}/>
    <Message text={error} error/>
    {!latest && !error && <><div className="chips" aria-hidden="true"><i/></div><div className="shelf waiting" role="status"><span className="sr-only">Loading authorized documents…</span>{Array.from({ length: 12 }, (_, index) => <i key={index} style={{ "--at": index } as React.CSSProperties}/>)}</div></>}
    {latest && docs.length > 0 && <div className="chips" role="group" aria-label="Filter by classification">
      <button type="button" aria-pressed={!classification} onClick={() => setFilter("")}>All <b>{docs.length}</b></button>
      {authorities.filter(value => docs.some(item => item.authority === value)).map(value => <button type="button" key={value} aria-pressed={classification === value}
        onClick={() => setFilter(classification === value ? "" : value)}>{label(value)} <b>{docs.filter(item => item.authority === value).length}</b></button>)}
    </div>}
    {shelved && <ul className="shelf" aria-label="Publications" data-open={Boolean(chosen) || undefined}>{shelf.map((group, index) => {
      const count = group.items.filter(item => matches.has(item)).length;
      const open = chosen === group;
      const { code, title } = spine(group.name);
      return <li key={group.name} data-open={open || undefined} data-dim={!count || undefined} style={{ "--at": index } as React.CSSProperties}>
        <button type="button" aria-pressed={open} disabled={!count} aria-label={group.name + ", " + count + " of " + group.items.length + " sections shown"} onClick={() => {
          setSearch("");
          setPublication(open ? "" : group.name);
        }}><span className="plate-head" aria-hidden="true"><span>{code}</span><b>{count}</b></span><span className="spine">{title}</span>
          <span className="plate-ticks" aria-hidden="true">{group.items.map(item => <i key={item.document_id} data-dim={!matches.has(item) || undefined}/>)}</span></button>
      </li>; })}</ul>}
    {latest && !visible.length && <p className="empty-state">{docs.length ? "No documents match. Clear the search or choose another classification." : "No documents are available to your role."}</p>}
    {!!listed.length && <div className="archive">
      <div className="index" role="region" aria-label="Authorized document inventory" key={heading + classification}>
        <h3>{heading} <small>{listed.length}</small></h3>
        <ul>{rows.map((item, index) => <li key={item.document_id} className={selection === item.document_id ? "selected" : ""} style={{ "--at": Math.min(index, 8) } as React.CSSProperties}>
          <button aria-expanded={selection === item.document_id} aria-controls="selected-document"
            onClick={event => {
              if (selection === item.document_id) closeRecord();
              else {
                selectionTrigger.current = event.currentTarget;
                setSelection(item.document_id);
                requestAnimationFrame(() => { detailsRegion.current?.focus({ preventScroll: true }); if (window.innerWidth <= 1100) detailsRegion.current?.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" }); });
              }
            }}><strong>{chosen ? item.title.replace(item.scope, "").trim() || item.title : item.title}</strong></button>
          <span className="class-chip" data-class={item.authority}>{label(item.authority)}</span>
          <time dateTime={item.effective} title={item.date_basis === "publication_revision" ? "Publication revision date; the source states no effective date" : "Effective date"}>{item.effective}</time>
        </li>)}</ul>
        {!chosen && !term && listed.length > rows.length && <p className="muted">Showing the first 24. Choose a publication from the shelf or search to see the rest.</p>}
      </div>
      <div id="selected-document" className={"record" + (record ? " lit open" : "")} ref={detailsRegion} tabIndex={-1} role="region" aria-label="Selected document">
        {record ? <div key={record.version_id} className="record-body">
          <button className="icon-button record-close" onClick={closeRecord} aria-label="Close document record"><X size={17}/></button>
          <DocumentDetails record={record} history={history} send={send}/>
          {admin && <div className="button-row record-actions">
            {(["replace", "reclassify", "delete"] as const).map(operation => <button key={operation}
              className={"button quiet" + (operation === "delete" ? " critical" : "")}
              onClick={() => { setFeedback(""); setEdit({operation, record}); }}>{operationLabels[operation]}</button>)}
          </div>}
        </div> : <p className="record-empty">Select a section to read its provenance, dates and versions.</p>}
      </div>
    </div>}
    {edit && <MutationDialog edit={edit} send={send} close={() => setEdit(null)}
      complete={state => { setEdit(null); setFeedback(state === "deleted" ? "Document removed from active retrieval." :
        "The new version is active."); refresh(); onMutation(); requestAnimationFrame(() => tableHeading.current?.focus()); }}
      conflict={message => { setEdit(null); setFeedback(message);
        refresh(); onMutation(); requestAnimationFrame(() => tableHeading.current?.focus()); }}/>}
  </section>;
}
