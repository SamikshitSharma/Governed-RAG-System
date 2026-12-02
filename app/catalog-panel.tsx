"use client";

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { label } from "./workspace";

type DocumentRecord = {
  document_id: string; version_id: string; filename: string; title: string; authority: string;
  provenance: string; effective: string; expires: string | null; chunk_count: number;
};
type Entry = {
  seq: number; request_id: string; actor: string; role: string; action: string; result: string;
  document_id: string | null; version_id: string | null; previous_authority: string | null;
  resulting_authority: string | null; reason: string | null; at: number;
};
type Send = (path: string, options?: RequestInit) => Promise<Response>;
const authorities = ["public","employee","engineering","management","legal","executive","financial","strategic"];

async function read(response: Response) {
  const payload = await response.json();
  if (!response.ok) throw new Error(typeof payload.detail === "string" ? label(payload.detail.replaceAll("-", "_")) : "Request rejected.");
  return payload;
}

export default function CatalogPanel({ send, admin, auditor, refresh }: {
  send: Send; admin: boolean; auditor: boolean; refresh: () => void;
}) {
  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const [selected, setSelected] = useState("");
  const [operation, setOperation] = useState("create");
  const [events, setEvents] = useState<Entry[]>([]);
  const [status, setStatus] = useState("");
  const [pending, setPending] = useState(false);
  const [revision, setRevision] = useState(0);
  const record = docs.find(doc => doc.document_id === selected);
  useEffect(() => {
    let current = true;
    async function load() {
      try {
        const [inventory, audit] = await Promise.all([
          send("/api/catalog").then(read),
          auditor ? send("/api/catalog-audit").then(read) : Promise.resolve({events: []}),
        ]);
        if (current) { setDocs(inventory.documents); setEvents(audit.events); }
      } catch (error) {
        if (current) setStatus(error instanceof Error ? error.message : "Catalog unavailable.");
      }
    }
    void load();
    return () => { current = false; };
  }, [send, auditor, revision]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const body: Record<string, string> = {operation};
    if (operation !== "create") {
      if (!record) return;
      body.document_id = record.document_id;
      body.version_id = record.version_id;
    }
    setPending(true); setStatus("Validating and indexing…");
    try {
      if (operation !== "delete") body.authority = String(data.get("authority") ?? "");
      if (operation === "create" || operation === "replace") {
        const file = data.get("file");
        if (!(file instanceof File) || !file.size || file.size > 24 * 1024) throw new Error("Choose a nonempty TXT file of at most 24 KiB.");
        body.filename = file.name;
        body.title = String(data.get("title") ?? "");
        body.scope = String(data.get("scope") ?? "");
        const effective = String(data.get("effective") ?? "");
        const expires = String(data.get("expires") ?? "");
        if (effective) body.effective = effective;
        if (expires) body.expires = expires;
        let binary = "";
        for (const byte of new Uint8Array(await file.arrayBuffer())) binary += String.fromCharCode(byte);
        body.content_b64 = btoa(binary);
      }
      const result = await read(await send("/api/catalog", {
        method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body),
      }));
      setStatus(label(result.state) + ". Version " + result.version_id);
      form.reset(); setSelected(""); setRevision(value => value + 1); refresh();
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Mutation failed.");
      setRevision(value => value + 1);
    } finally { setPending(false); }
  }

  return <section className="panel">
    <h3>Versioned document catalog</h3>
    <ul className="inventory">{docs.map(doc => <li key={doc.document_id}>
      <strong>{doc.title}</strong> · {label(doc.authority)} · {doc.chunk_count} chunks
      <br/><small>{doc.filename} · version {doc.version_id} · effective {doc.effective}{doc.expires ? " to " + doc.expires : ""}</small>
    </li>)}</ul>
    {admin && <form onSubmit={submit} className="form-stack">
      <h4>Document administration</h4>
      <label htmlFor="catalog-operation">Operation</label>
      <select id="catalog-operation" value={operation} onChange={e => setOperation(e.target.value)}>
        {["create","replace","reclassify","delete"].map(value => <option key={value} value={value}>{label(value)}</option>)}
      </select>
      {operation !== "create" && <>
        <label htmlFor="catalog-document">Document and current version</label>
        <select id="catalog-document" required value={selected} onChange={e => setSelected(e.target.value)}>
          <option value="">Select a document</option>
          {docs.map(doc => <option value={doc.document_id} key={doc.document_id}>{doc.title} · {doc.version_id}</option>)}
        </select>
      </>}
      {operation !== "delete" && <>
        <label htmlFor="catalog-authority">Authority</label>
        <select id="catalog-authority" name="authority" required defaultValue="public">
          {authorities.map(value => <option key={value} value={value}>{label(value)}</option>)}
        </select>
      </>}
      {(operation === "create" || operation === "replace") && <>
        <label htmlFor="catalog-file">Synthetic UTF-8 TXT file (24 KiB maximum)</label>
        <input id="catalog-file" name="file" type="file" accept=".txt,text/plain" required/>
        <label htmlFor="catalog-title">Title</label><input id="catalog-title" name="title" maxLength={160} required/>
        <label htmlFor="catalog-scope">Scope</label><input id="catalog-scope" name="scope" maxLength={160}/>
        <label htmlFor="catalog-effective">Effective date</label><input id="catalog-effective" name="effective" type="date"/>
        <label htmlFor="catalog-expires">Expiration date</label><input id="catalog-expires" name="expires" type="date"/>
      </>}
      {operation === "delete" && <label><input required type="checkbox"/> Confirm deletion of this version from active retrieval</label>}
      <button className="primary" disabled={pending}>{label(operation)} document</button>
    </form>}
    {!!status && <p role="status">{status}</p>}
    {auditor && <details><summary>Mutation audit</summary>
      <ul>{events.map(entry => <li key={entry.seq}>
        {new Date(entry.at * 1000).toLocaleString()} · {entry.actor} ({entry.role}) · {entry.action} · {entry.result}
        {entry.reason && " · " + entry.reason}{entry.version_id && " · version " + entry.version_id}
      </li>)}</ul>
    </details>}
  </section>;
}
