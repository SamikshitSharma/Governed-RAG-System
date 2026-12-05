"use client";

import { useState } from "react";
import type { FormEvent } from "react";
import { label } from "./workspace";

export default function AdminTools({ send, refresh }: {
  send: (path: string, options?: RequestInit) => Promise<Response>; refresh: () => void;
}) {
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
  return <section className="panel">
    <h3>Document administration</h3>
    <p className="muted">Upload a local synthetic file up to 2 MiB. PDF uploads require legal authority.</p>
    <div className="admin-grid">
      <form onSubmit={upload} className="form-stack">
        <label htmlFor="doc-file">Local document</label><input id="doc-file" name="file" type="file" accept=".txt,.docx,.pdf" required/>
        <label htmlFor="doc-authority">Authority</label><select id="doc-authority" name="authority" required defaultValue="">
          <option value="" disabled>Select an authority</option>
          {["public","employee","engineering","management","legal","executive","financial","strategic"].map(role => <option value={role} key={role}>{label(role)}</option>)}
        </select>
        <button className="primary" disabled={pending}>Upload and index</button>
      </form>
      <form onSubmit={remove} className="form-stack">
        <label htmlFor="doc-id">Document ID to delete</label>
        <input id="doc-id" value={target} onChange={event => { setTarget(event.target.value); setConfirmed(false); }} pattern="[A-Za-z0-9_\-]{1,120}" required/>
        <label className="checkbox"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/> Confirm removal from the active index</label>
        <button className="danger" disabled={pending || !confirmed}>Delete document</button>
      </form>
    </div>
    {!!message && <p role="status">{message}</p>}
  </section>;
}
