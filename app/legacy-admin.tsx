"use client";

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { label, readJson } from "./workspace";
import type { Send } from "./workspace";

function AdminTools({ send, refresh }: { send: Send; refresh: () => void }) {
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const [target, setTarget] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setPending(true);
    setMessage("");
    try {
      const response = await send("/api/ingest", { method: "POST", body: new FormData(form) });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail ?? "Upload failed.");
      setMessage("Indexed " + payload.chunks_created + " chunks. Document ID " + payload.doc_id + ".");
      form.reset();
      refresh();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Upload failed.");
    } finally { setPending(false); }
  }
  async function remove(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!confirmed || !target) return;
    setPending(true);
    setMessage("");
    try {
      const response = await send("/api/ingest/" + encodeURIComponent(target), { method: "DELETE" });
      if (!response.ok) throw new Error("Deletion did not complete.");
      setMessage("Deletion completed for " + target + ".");
      setTarget("");
      setConfirmed(false);
      refresh();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Deletion failed.");
    } finally { setPending(false); }
  }
  return <section className="slab lit">
    <h3>Document administration</h3>
    <p className="muted">Upload a local synthetic file up to 2 MiB. PDF uploads require legal authority.</p>
    <div className="admin-grid">
      <form onSubmit={upload} className="form-stack">
        <label htmlFor="doc-file">Local document</label><input id="doc-file" name="file" type="file" accept=".txt,.docx,.pdf" required/>
        <label htmlFor="doc-authority">Authority</label><select id="doc-authority" name="authority" required defaultValue="">
          <option value="" disabled>Select an authority</option>
          {["public","employee","engineering","management","legal","executive","financial","strategic"].map(role => <option value={role} key={role}>{label(role)}</option>)}
        </select>
        <button className="button primary" disabled={pending}>Upload and index</button>
      </form>
      <form onSubmit={remove} className="form-stack">
        <label htmlFor="doc-id">Document ID to delete</label>
        <input id="doc-id" value={target} onChange={event => { setTarget(event.target.value); setConfirmed(false); }} pattern="[A-Za-z0-9_\-]{1,120}" required/>
        <label className="checkbox"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/> Confirm removal from the active index</label>
        <button className="button danger" disabled={pending || !confirmed}>Delete document</button>
      </form>
    </div>
    {!!message && <p role="status">{message}</p>}
  </section>;
}

export default function LegacyInventory({ send, admin }: { send: Send; admin: boolean }) {
  const [state, setState] = useState<{ names: string[]; count: number } | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision(value => value + 1);
  useEffect(() => {
    const ctrl = new AbortController();
    Promise.all([
      send("/api/documents", { signal: ctrl.signal }).then(readJson<{ documents: string[] }>),
      send("/api/vector-stats", { signal: ctrl.signal }).then(readJson<{ total_chunks: number }>),
    ]).then(([list, stats]) => { if (!ctrl.signal.aborted) { setError(""); setState({ names: list.documents, count: stats.total_chunks }); } })
      .catch(() => { if (!ctrl.signal.aborted) { setState(null); setError("The authorized inventory is unavailable."); } });
    return () => ctrl.abort();
  }, [send, revision]);
  return <div className="stack">
    <section className="slab lit">
      <header className="slab-head"><h2>Authorized documents</h2><button className="button quiet" onClick={refresh}>Refresh inventory</button></header>
      {error ? <p role="alert">{error}</p> : state ? <>
        <p className="muted">{state.names.length} documents, {state.count} chunks</p>
        <ul className="plain-list">{state.names.map(name => <li key={name}>{name}</li>)}</ul>
        {!state.names.length && <p>No documents are available to your role.</p>}
      </> : <p role="status" className="loading-line">Loading inventory…</p>}
    </section>
    {admin && <AdminTools send={send} refresh={refresh}/>}
  </div>;
}
