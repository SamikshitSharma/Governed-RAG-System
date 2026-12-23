"use client";

import { ArrowRight, FileText, Search } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { readJson } from "./workspace";
import type { Send } from "./workspace";

export type Command = { id: string; name: string; hint?: string; run: () => void };
type Entry = { document_id: string; title: string; scope: string; authority: string };

/** Ctrl+K: go to a view, change the theme or open an authorized document. */
export default function Palette({ commands, send, catalog, generation, openDocument, close }: {
  commands: Command[]; send: Send; catalog: boolean; generation?: number; openDocument: (id: string) => void; close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [term, setTerm] = useState("");
  const [active, setActive] = useState(0);
  const [documents, setDocuments] = useState<Entry[]>([]);
  const list = useId();
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    if (!catalog) return;
    const ctrl = new AbortController();
    send("/api/catalog", { signal: ctrl.signal }).then(readJson<{ documents: Entry[] }>)
      .then(value => { if (!ctrl.signal.aborted) setDocuments(value.documents); }).catch(() => { if (!ctrl.signal.aborted) setDocuments([]); });
    return () => ctrl.abort();
  }, [catalog, generation, send]);
  const query = term.trim().toLocaleLowerCase();
  const found: Command[] = [
    ...commands.filter(item => !query || item.name.toLocaleLowerCase().includes(query)),
    ...(query ? documents.filter(item => item.title.toLocaleLowerCase().includes(query)).slice(0, 7)
      .map(item => ({ id: item.document_id, name: item.title, hint: item.authority, run: () => openDocument(item.document_id) })) : []),
  ];
  const at = Math.min(active, found.length - 1);
  function run(item?: Command) {
    if (!item) return;
    // Unmount now. The dialog's own close event arrives later, when the palette may already have been opened again.
    dialog.current?.close();
    close();
    item.run();
  }
  useEffect(() => { document.getElementById(list + at)?.scrollIntoView({ block: "nearest" }); }, [list, at]);
  return <dialog ref={dialog} className="palette" aria-label="Command palette" onClose={() => { if (dialog.current) close(); }}
    onClick={event => { if (event.target === dialog.current) dialog.current?.close(); }}>
    <div className="palette-field"><Search size={18} aria-hidden="true"/>
      <input role="combobox" aria-expanded="true" aria-controls={list} aria-activedescendant={found.length ? list + at : undefined}
        aria-label="Search views and documents" placeholder="Go to a view or document" value={term} autoFocus
        onChange={event => { setTerm(event.target.value); setActive(0); }}
        onKeyDown={event => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            if (found.length) setActive((at + (event.key === "ArrowDown" ? 1 : found.length - 1)) % found.length);
          } else if (event.key === "Enter") { event.preventDefault(); run(found[at]); }
        }}/><kbd>Esc</kbd></div>
    <ul role="listbox" id={list} aria-label="Results">
      {found.map((item, index) => <li key={item.id} id={list + index} role="option" aria-selected={index === at}
        onPointerMove={() => setActive(index)} onClick={() => run(item)}>
        {item.hint && <FileText size={15} aria-hidden="true"/>}<span>{item.name}</span>{item.hint && <small>{item.hint}</small>}<ArrowRight size={14} aria-hidden="true"/></li>)}
    </ul>
    {!found.length && <p className="muted" role="status">No view or authorized document matches.</p>}
  </dialog>;
}
