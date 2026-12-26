"use client";

import { ArrowRight } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import ProvenanceMark, { academicTitle } from "./provenance-mark";
import { Bench, SceneProvider, useScene } from "./scene";
import Workspace, { Connection, csrfHeaders, ThemeControl } from "./shell";
import type { Identity, Session, Theme } from "./shell";
import type { Health } from "./system-view";
import { readJson } from "./workspace";

/** The first plate is Identity. It turns red only when the server has rejected a token. */
function Entrance({ rejections }: { rejections: number }) {
  const scene = useScene();
  useEffect(() => { if (rejections) scene?.reject(); }, [scene, rejections]);
  return <div className="entrance" aria-hidden="true"><Bench mode="hero"/></div>;
}

export default function Home() {
  const [session, setSession] = useState<Session | null>(null);
  const [health, setHealth] = useState<Health>("Checking");
  const [theme, setTheme] = useState<Theme>("system");
  const [notice, setNotice] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [entra, setEntra] = useState(false);
  const [revoking, setRevoking] = useState<string>();
  const [checkingIdentity, setCheckingIdentity] = useState(false);
  const [systemDark, setSystemDark] = useState(true);
  const [rejections, setRejections] = useState(0);
  const tokenInput = useRef<HTMLInputElement>(null);
  const entraButton = useRef<HTMLButtonElement>(null);
  const identityChannel = useRef<BroadcastChannel | null>(null);
  const epoch = useRef(0);

  useEffect(() => {
    try {
      const stored = localStorage.getItem("governed-rag.theme");
      if (stored === "dark" || stored === "light") setTheme(stored);
    } catch { /* The system theme remains available without browser storage. */ }
    const ctrl = new AbortController();
    const check = () => fetch("/api/health", {signal: ctrl.signal, cache: "no-store"})
      .then(response => { if (!ctrl.signal.aborted) setHealth(response.ok ? "Online" : "Unavailable"); })
      .catch(() => { if (!ctrl.signal.aborted) setHealth("Unavailable"); });
    void check();
    const timer = window.setInterval(check, 15_000);
    return () => { ctrl.abort(); window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    const preference = window.matchMedia("(prefers-color-scheme: dark)");
    const follow = () => setSystemDark(preference.matches);
    follow();
    preference.addEventListener("change", follow);
    return () => preference.removeEventListener("change", follow);
  }, []);

  useEffect(() => {
    if (location.origin !== "https://127.0.0.1:3030") return;
    const ctrl = new AbortController();
    const current = epoch.current;
    const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("governed-rag.browser-session") : null;
    identityChannel.current = channel;
    if (channel) channel.onmessage = () => {
      ++epoch.current;
      setSession(null);
      setRevoking(undefined);
      setSigningIn(false);
      setNotice("The browser identity changed in another tab. Reload to check the current session.");
    };
    setCheckingIdentity(true);
    async function restore() {
      try {
        const mode = await fetch("/api/identity-mode", {signal: ctrl.signal, cache: "no-store"})
          .then(readJson<{ enabled: boolean }>);
        if (ctrl.signal.aborted || !mode.enabled) return;
        setEntra(true);
        const signInOutcome = new URLSearchParams(location.search).get("signin");
        if (signInOutcome === "failed" || signInOutcome === "complete") {
          history.replaceState(history.state, "", "/");
        }
        if (signInOutcome === "failed") {
          setNotice("Microsoft sign-in could not be completed. Try again.");
          return;
        }
        const response = await fetch("/api/session", {signal: ctrl.signal, cache: "no-store"});
        if (!response.ok) return;
        const identity = await readJson<Identity>(response);
        if (!ctrl.signal.aborted && current === epoch.current && identity.session_tag) {
          if (signInOutcome === "complete") channel?.postMessage("changed");
          setSession({...identity, epoch: ++epoch.current});
          requestAnimationFrame(() => document.getElementById("main-content")?.focus());
        }
      } catch {
        if (!ctrl.signal.aborted) setNotice("Could not check the browser session. Reload and try again.");
      } finally {
        if (!ctrl.signal.aborted) setCheckingIdentity(false);
      }
    }
    void restore();
    return () => {
      ctrl.abort();
      channel?.close();
      identityChannel.current = null;
    };
  }, []);

  const endSession = useCallback((expected: number, message: string) => {
    if (expected !== epoch.current) return;
    ++epoch.current;
    setSession(null);
    setNotice(message);
    history.replaceState(history.state, "", location.pathname);
    window.scrollTo(0, 0);
    requestAnimationFrame(() => (entraButton.current ?? tokenInput.current)?.focus());
  }, []);

  async function revokeBrowserSession(tag: string, expected: number) {
    setRevoking(tag);
    setSigningIn(true);
    try {
      const response = await fetch("/auth/entra/signout", {
        method: "POST", headers: {...csrfHeaders, "X-Governed-Session": tag}, cache: "no-store", keepalive: true,
      });
      if (!response.ok && response.status !== 401) throw new Error();
      if (response.ok) identityChannel.current?.postMessage("changed");
      if (epoch.current === expected) {
        setRevoking(undefined);
        setNotice("Signed out. The server session is inactive.");
      }
    } catch {
      if (epoch.current === expected) setNotice("Server sign-out could not be confirmed. Retry sign-out.");
    } finally {
      if (epoch.current === expected) setSigningIn(false);
    }
  }

  function revokeSession(value: Session) {
    endSession(value.epoch, value.can_revoke ? "Signed out locally. Confirming session revocation…" : "Signed out of this browser.");
    if (!value.can_revoke) return;
    const ended = epoch.current;
    if (value.session_tag) {
      void revokeBrowserSession(value.session_tag, ended);
      return;
    }
    fetch("/api/session-revoke", {method: "POST", headers: {Authorization: "Bearer " + value.token}, keepalive: true})
      .then(response => response.ok || response.status === 401)
      .catch(() => false)
      .then(ok => {
        if (ended === epoch.current) setNotice(ok ? "Signed out. The server session is inactive." :
          "Signed out locally. Server revocation could not be confirmed.");
      });
  }

  async function signInWithMicrosoft() {
    if (signingIn || revoking) return;
    setSigningIn(true);
    setNotice("");
    try {
      const reply = await fetch("/auth/entra/start", {method: "POST", headers: csrfHeaders, cache: "no-store"})
        .then(readJson<{ authorize_url: string }>);
      const url = new URL(reply.authorize_url);
      if (url.origin !== "https://login.microsoftonline.com" || url.username || url.password
          || !/^\/[0-9a-f-]{36}\/oauth2\/v2\.0\/authorize$/.test(url.pathname)) throw new Error();
      window.location.assign(url.href);
    } catch {
      setNotice("Microsoft sign-in is temporarily unavailable. Try again.");
      setSigningIn(false);
    }
  }

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = tokenInput.current?.value.trim() ?? "";
    if (!token || signingIn) return;
    const current = ++epoch.current;
    setSigningIn(true);
    setNotice("");
    try {
      const response = await fetch("/api/session", {headers: {Authorization: "Bearer " + token}, cache: "no-store"});
      if (!response.ok) {
        setNotice(response.status === 401 ? "The access token is invalid or expired." : "The local API is unavailable.");
        if (response.status === 401) setRejections(value => value + 1);
        return;
      }
      const identity = await readJson<Identity>(response);
      if (tokenInput.current) tokenInput.current.value = "";
      setSession({...identity, token, epoch: current});
      requestAnimationFrame(() => document.getElementById("main-content")?.focus());
    } catch { setNotice("Could not reach the local API. Try again."); }
    finally { setSigningIn(false); }
  }

  function changeTheme(value: Theme) {
    setTheme(value);
    try { localStorage.setItem("governed-rag.theme", value); } catch {}
  }

  const dark = theme === "dark" || (theme === "system" && systemDark);

  return <div className="site" data-theme={theme}><SceneProvider dark={dark}>
    <a className="skip-link" href="#main-content" onClick={event => {
      event.preventDefault();
      document.getElementById("main-content")?.focus();
    }}>Skip to content</a>
    {session ? <Workspace key={session.epoch} session={session} health={health} theme={theme} dark={dark} changeTheme={changeTheme}
      endSession={endSession} revokeSession={revokeSession}/> : <div className="gate">
      <header className="gate-bar">
        <div className="gate-brand"><ProvenanceMark className="brand-mark"/><span>Governed RAG</span></div>
        <Connection health={health}/>
        <ThemeControl theme={theme} dark={dark} changeTheme={changeTheme}/>
      </header>
      <Entrance rejections={rejections}/>
      <main className="gate-main" id="main-content" tabIndex={-1}>
        <div className="gate-intro">
          <h1>See what every answer had to pass.</h1>
          <p>Ask across the records your role can open. Each answer shows its sources, and each refusal shows where it stopped.</p>
        </div>
        <section className="gate-form lit" aria-labelledby="signin-heading">
          <h2 id="signin-heading">Sign in</h2>
          {checkingIdentity ? <p role="status" className="loading-line">Checking your session…</p> : entra ?
            <div className="form-stack">
              <p className="muted">Use your assigned Microsoft work or school account.</p>
              {revoking ? <button type="button" className="button" disabled={signingIn}
                onClick={() => void revokeBrowserSession(revoking, epoch.current)}>Retry sign out</button> :
                <button ref={entraButton} type="button" className="button primary" disabled={signingIn} onClick={signInWithMicrosoft}>
                  {signingIn ? "Opening Microsoft…" : "Sign in with Microsoft"}<ArrowRight size={16}/>
                </button>}
            </div> : <form onSubmit={signIn} className="form-stack">
              <label htmlFor="access-token">Access token</label>
              <div className="token-row">
                <input ref={tokenInput} id="access-token" type="password" autoComplete="off" spellCheck={false} maxLength={43} required
                  aria-describedby="token-help"/>
                <button className="button primary" disabled={signingIn}>{signingIn ? "Checking…" : "Sign in"}<ArrowRight size={16}/></button>
              </div>
              <p id="token-help" className="muted">Use the local token issued for your role. It stays in this tab’s memory.</p>
            </form>}
          {notice && <p className="notice" role="status" key={notice + rejections}>{notice}</p>}
        </section>
      </main>
      <footer className="gate-foot">{academicTitle}</footer>
    </div>}
  </SceneProvider></div>;
}
