"use client";

import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import type { ReactNode } from "react";
import type { BenchMode, PlatePoint, PlateScene } from "./scene-engine";
import { benchPositions, stages, type Stage } from "./stages";
import { label } from "./workspace";

const SceneContext = createContext<PlateScene | null>(null);
export const useScene = () => useContext(SceneContext);
const useIsomorphicLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

export function reducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Apply a state change, starting the new view at its top, as one animated transition where the browser supports it. */
export function morph(change: () => void): Promise<void> {
  const update = () => { flushSync(change); window.scrollTo(0, 0); };
  const page = document as Document & { startViewTransition?: (run: () => void) => { updateCallbackDone: Promise<void>; ready: Promise<void>; finished: Promise<void> } };
  if (!page.startViewTransition || document.hidden || reducedMotion()) {
    update();
    return Promise.resolve();
  }
  // When plates are standing in the page, the arriving text waits until they have moved out of its way.
  const root = document.documentElement;
  if (document.querySelector(".bench[data-live]")) root.dataset.plates = "moving";
  const transition = page.startViewTransition(update);
  transition.ready.catch(() => undefined);
  transition.finished.catch(() => undefined).then(() => { delete root.dataset.plates; });
  return transition.updateCallbackDone;
}

/** The pointer is the lamp: panel edges near it catch the light. */
function useLamp(scene: PlateScene | null) {
  useEffect(() => {
    if (reducedMotion() || !window.matchMedia("(hover: hover)").matches) return;
    let frame = 0;
    const move = (event: PointerEvent) => {
      scene?.setPointer(event.clientX, event.clientY);
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const near = [...document.querySelectorAll<HTMLElement>(".lit")].map(element => [element, element.getBoundingClientRect()] as const)
          .filter(([, box]) => event.clientX > box.left - 300 && event.clientX < box.right + 300 && event.clientY > box.top - 300 && event.clientY < box.bottom + 300);
        for (const [element, box] of near) {
          element.style.setProperty("--lx", (event.clientX - box.left).toFixed(0) + "px");
          element.style.setProperty("--ly", (event.clientY - box.top).toFixed(0) + "px");
        }
      });
    };
    window.addEventListener("pointermove", move, { passive: true });
    return () => { window.removeEventListener("pointermove", move); cancelAnimationFrame(frame); };
  }, [scene]);
}

export function SceneProvider({ dark, children }: { dark: boolean; children: ReactNode }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [scene, setScene] = useState<PlateScene | null>(null);
  const [attempt, setAttempt] = useState(0);
  const initialDark = useRef(dark);
  initialDark.current = dark;
  useLamp(scene);

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    let engine: PlateScene | null = null;
    let ended = false;
    const lost = (event: Event) => { event.preventDefault(); engine?.dispose(); engine = null; setScene(null); };
    const restored = () => setAttempt(value => value + 1);
    const resize = () => engine?.resize();
    const wake = () => engine?.wake();
    const visibility = () => { if (!document.hidden) engine?.wake(); };
    element.addEventListener("webglcontextlost", lost);
    element.addEventListener("webglcontextrestored", restored);
    window.addEventListener("resize", resize);
    window.addEventListener("scroll", wake, { passive: true });
    document.addEventListener("visibilitychange", visibility);
    import("./scene-engine").then(({ PlateScene: Engine }) => {
      if (ended) return;
      try {
        engine = new Engine(element, reducedMotion(), initialDark.current);
        setScene(engine);
      } catch { /* The bench markup is complete without the canvas. */ }
    }).catch(() => undefined);
    return () => {
      ended = true;
      engine?.dispose();
      element.removeEventListener("webglcontextlost", lost);
      element.removeEventListener("webglcontextrestored", restored);
      window.removeEventListener("resize", resize);
      window.removeEventListener("scroll", wake);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [attempt]);

  useEffect(() => { scene?.setTheme(dark); }, [scene, dark]);

  return <SceneContext.Provider value={scene}>
    <canvas ref={canvas} className={"scene" + (scene ? " ready" : "")} aria-hidden="true"/>
    {children}
  </SceneContext.Provider>;
}

const iconPaths: Record<string, string> = {
  passed: "M2.5 6.5 5 9l4.5-6", failed: "m3 3 6 6m0-6-6 6", uncertain: "M6 2.5v4M6 9v.2", skipped: "M3 6h6", unavailable: "M3 6h6", idle: "",
};
export function StatusMark({ status }: { status: string }) {
  return <svg className="status-mark" data-status={status} viewBox="0 0 12 12" aria-hidden="true"><path d={iconPaths[status] ?? iconPaths.unavailable}/></svg>;
}

/** A recorded path plays once; returning to a view shows its settled state. */
let lastReplay: string | number | undefined;

/**
 * A slot in the page where the plates stand. The canvas fits the bench to this element, and the stage controls
 * follow the drawn plates. Without WebGL the same markup lays out as a flat row.
 */
export function Bench({ mode, statuses, replayKey, pending, selected, onPick, caption }: {
  mode: Exclude<BenchMode, "ambient">; statuses?: string[]; replayKey?: string | number; pending?: boolean;
  selected?: Stage | null; onPick?: (stage: Stage) => void; caption?: ReactNode;
}) {
  const scene = useScene();
  const root = useRef<HTMLDivElement>(null);
  const items = useRef<(HTMLLIElement | null)[]>([]);
  const placed = useRef<string[]>([]);
  const shown = useMemo(() => statuses ?? stages.map(() => "idle"), [statuses]);
  const key = shown.join();

  useIsomorphicLayoutEffect(() => {
    const element = root.current;
    if (!scene || !element) return;
    scene.setBench(element, mode);
    return () => scene.releaseBench(element);
  }, [scene, mode]);

  useEffect(() => {
    if (!scene) return;
    if (pending) { scene.wait(); return; }
    scene.show(shown, replayKey !== undefined && lastReplay !== replayKey);
    if (replayKey !== undefined) lastReplay = replayKey;
    // The joined key covers the statuses themselves.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scene, key, replayKey, pending]);

  useEffect(() => { scene?.choose(stages.findIndex(([id]) => id === selected)); return () => scene?.choose(-1); }, [scene, selected]);

  const place = useCallback((points: PlatePoint[]) => {
    const box = root.current?.getBoundingClientRect();
    if (!box) return;
    points.forEach((point, index) => {
      const item = items.current[index];
      if (!item) return;
      const x = (point.x - box.left).toFixed(1), y = (point.top - box.top).toFixed(1);
      const size = Math.round(point.bottom - point.top) + "px " + Math.round(Math.max(point.width, 24)) + "px";
      // Touch the page only when a plate moved or changed size.
      if (placed.current[index] !== x + " " + y) {
        placed.current[index] = x + " " + y;
        item.style.transform = `translate(${x}px,${y}px)`;
      }
      if (item.dataset.size !== size) {
        item.dataset.size = size;
        const [height, width] = size.split(" ");
        item.style.setProperty("--plate-h", height);
        item.style.setProperty("--plate-w", width);
      }
    });
  }, []);
  useEffect(() => scene?.onLayout(place), [scene, place]);

  const named = mode !== "hero";
  return <div className="bench" data-mode={mode} data-live={scene ? "" : undefined} data-pending={pending || undefined} ref={root}
    role={named ? "group" : undefined} aria-label={named ? "Governance stages" : undefined}>
    <ol className="bench-stages" aria-hidden={named ? undefined : true}>
      {stages.map(([id, name, short], index) => {
        const status = shown[index];
        const face = <>
          <span className="bench-label"><StatusMark status={status}/><span>{short}</span></span>
        </>;
        return <li key={id} ref={element => { items.current[index] = element; }} data-status={status} data-half={benchPositions[index].half || undefined}
          data-selected={selected === id || undefined} style={{ "--at": index } as React.CSSProperties}>
          {onPick ? <button type="button" onClick={() => onPick(id)} aria-label={"Inspect " + name + ": " + label(status)}
            aria-pressed={selected === undefined ? undefined : selected === id}
            onPointerEnter={() => scene?.hover(index)} onPointerLeave={() => scene?.hover(-1)}
            onFocus={() => scene?.hover(index)} onBlur={() => scene?.hover(-1)}>{face}</button> : <span className="bench-static">{face}</span>}
        </li>;
      })}
    </ol>
    {caption}
  </div>;
}
