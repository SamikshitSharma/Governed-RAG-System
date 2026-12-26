import { LogOut, RotateCw } from "lucide-react";
import { corpusName, inference, label } from "./workspace";
import type { System } from "./workspace";

export type Health = "Checking" | "Online" | "Unavailable";

const profiles: Record<string, string> = { operation08: "Enterprise catalog", "synthetic-demo": "Read-only demonstration" };
const stores: Record<string, string> = { "sqlite-catalog": "SQLite catalog" };
const named = (names: Record<string, string>, value?: string) => value ? names[value] ?? label(value) : "Unavailable";

export default function SystemPanel({ system, role, subject, health, retry, signOut }: {
  system: System | null; role: string; subject?: string; health: Health; retry: () => void; signOut: () => void;
}) {
  const route = [
    ["Local API", health, health === "Online" ? "passed" : health === "Unavailable" ? "failed" : "idle"],
    ["Permissions", system ? label(role) + " access" : "Unavailable", system ? "passed" : "failed"],
    ["Storage", named(stores, system?.vector_store), system?.vector_store ? "passed" : "unavailable"],
    ["Representation", system?.learned_index ? "Learned index" : system ? "Local signed hash" : "Unavailable", system ? "passed" : "unavailable"],
    ["Inference", system ? inference(system.configured_inference) : "Unavailable", system ? "passed" : "unavailable"],
  ];
  return <div className="system-view">
    <section className="service-route" aria-labelledby="route-heading">
      <h2 id="route-heading">What a question reaches on this workstation</h2>
      <ol>{route.map(([name, value, status]) => <li key={name} data-status={status} className="lit"><span>{name}</span><strong>{value}</strong></li>)}</ol>
    </section>
    <section className="slab lit" aria-labelledby="runtime-heading">
      <header className="slab-head"><h2 id="runtime-heading">Runtime</h2>
        <button className="button quiet" onClick={retry}><RotateCw size={15}/> Refresh status</button></header>
      <dl className="facts">
        <div><dt>Profile</dt><dd>{named(profiles, system?.profile ?? (system ? "legacy" : undefined))}{system?.profile && <code>{system.profile}</code>}</dd></div>
        <div><dt>Active corpus</dt><dd>{system ? corpusName(system.corpus) : "Unavailable"}{system && <code>{system.corpus}</code>}</dd></div>
        <div><dt>Catalog generation</dt><dd>{system?.catalog_generation ?? "Unavailable"}</dd></div>
        <div><dt>Configured storage</dt><dd>{named(stores, system?.configured_vector_store)}</dd></div>
        <div><dt>Learned index</dt><dd>{system ? system.learned_index ?? "Not in use" : "Checking"}</dd></div>
        <div><dt>Local representation</dt><dd>{system?.local_fallback ? <code>{system.local_fallback}</code> : "Unavailable"}</dd></div>
        <div><dt>Hosted provider</dt><dd>{system?.provider_status ? label(system.provider_status) : "Unavailable"}</dd></div>
      </dl>
      <p className="muted">This is the configuration. Each answer records the inference and verification that actually ran.</p>
    </section>
    <section className="slab lit" aria-labelledby="account-heading">
      <header className="slab-head"><h2 id="account-heading">Account</h2>
        <button className="button quiet" onClick={signOut}><LogOut size={15}/> Sign out</button></header>
      <dl className="facts">
        <div><dt>Principal</dt><dd>{subject ?? "Legacy local identity"}</dd></div>
        <div><dt>Role</dt><dd>{label(role)}</dd></div>
        <div><dt>Session</dt><dd>Held in this tab’s memory. Reloading signs you out unless your organisation’s sign-in restores it.</dd></div>
      </dl>
    </section>
  </div>;
}
