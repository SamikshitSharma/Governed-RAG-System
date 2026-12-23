/**
 * The Evidence Plates scene: eight glass plates, one per governance stage, and a beam that travels as far as the
 * recorded lifecycle allows. Raw WebGL 2 with no dependency. The engine draws only what it is told: it never infers,
 * times or invents a stage outcome. Callers pass the recorded status of each stage and whether a replay is wanted.
 */
import { benchPositions } from "./stages";

export type BenchMode = "hero" | "idle" | "strip" | "inspect" | "ambient";
export type PlatePoint = { x: number; top: number; bottom: number; width: number };
type Pose = { yaw: number; pitch: number; persp: number; ph: number; pw: number; alpha: number; foot: number };
type Rect = { x: number; y: number; w: number; h: number };
type Vec = [number, number, number];

const PLATES = benchPositions.length;
/** Only a reported outcome lights a plate; skipped and unreported stages stay dark. */
const recorded = new Set(["passed", "failed", "uncertain"]);
/** Camera and plate proportions for each view. The bench is always scaled to fill its slot. */
const poses: Record<BenchMode, Pose> = {
  hero: { yaw: -0.86, pitch: -0.2, persp: 0.28, ph: 0.48, pw: 0.31, alpha: 1, foot: 0 },
  idle: { yaw: -0.8, pitch: -0.13, persp: 0.16, ph: 0.27, pw: 0.24, alpha: 1, foot: 30 },
  strip: { yaw: -0.66, pitch: -0.1, persp: 0.07, ph: 0.16, pw: 0.15, alpha: 1, foot: 30 },
  inspect: { yaw: -0.74, pitch: -0.15, persp: 0.12, ph: 0.25, pw: 0.21, alpha: 1, foot: 34 },
  ambient: { yaw: -0.8, pitch: -0.2, persp: 0.3, ph: 0.5, pw: 0.34, alpha: 0.13, foot: 0 },
};
const poseKeys = Object.keys(poses.hero) as (keyof Pose)[];

const vertex = `#version 300 es
in vec2 a; uniform vec3 uO,uU,uV; uniform vec4 uR; uniform float uP; uniform vec4 uM; out vec2 q; out float vz;
void main(){ q=a; vec3 p=uO+a.x*uU+a.y*uV;
 float x=p.x*uR.x+p.z*uR.y, z=-p.x*uR.y+p.z*uR.x; float y=p.y*uR.z-z*uR.w; z=p.y*uR.w+z*uR.z;
 float w=max(1.+z*uP,.05); vz=z; gl_Position=vec4((x*uM.x+uM.z*w),(y*uM.y+uM.w*w),0.,w); }`;

const plateFragment = `#version 300 es
precision highp float; in vec2 q; in float vz; out vec4 o;
uniform vec2 uS,uLamp; uniform float uId,uLit,uHot,uAlpha,uInk,uT,uSide,uBlock; uniform vec3 uGlass,uTint,uBeam;
float ln(float d,float w){ float f=fwidth(d)+1e-5; return 1.-smoothstep(w*f,(w+1.)*f,abs(d)); }
float box(vec2 p,vec2 b,float r){ vec2 d=abs(p)-b+r; return length(max(d,0.))+min(max(d.x,d.y),0.)-r; }
float etch(vec2 p,float id){ float r=length(p),v=0.;
 if(id<.5){ for(int i=1;i<6;i++){ float k=float(i)*.052; float a=abs(length(p*vec2(1.18,.92)+vec2(0.,.03*float(i)))-k); v=max(v,ln(a,.6)*step(-.12-.03*float(i),p.y)); } }
 else if(id<1.5){ v=ln(length(p-vec2(0.,.07))-.1,.8); v=max(v,ln(box(p+vec2(0.,.11),vec2(.045,.12),.01),.8)); v=max(v,ln(r-.27,.5)); }
 else if(id<2.5){ for(int i=-4;i<5;i++){ float y=float(i)*.062; v=max(v,ln(p.y-y,.5)*step(abs(p.x),.24-.02*abs(float(i)))); } v=max(v,ln(box(p,vec2(.27,.3),.02),.6)*step(.17,abs(p.x))*step(.2,abs(p.y))); }
 else if(id<3.5){ float t=fract((p.x+.3)/.05)-.5; float m=step(abs(p.x),.27); float l=mod(floor((p.x+.3)/.05),4.)<.5?.13:.07; v=ln(t*.05,.5)*m*step(0.,p.y+.04)*step(p.y,l-.04); v=max(v,ln(p.y+.04,.7)*m); }
 else if(id<4.5){ v=max(ln(length(p-vec2(.075,0.))-.13,.8),ln(length(p+vec2(.075,0.))-.13,.8)); }
 else if(id<5.5){ for(int i=0;i<6;i++){ float y=.2-float(i)*.075; float l=i==5?.02:(i==2?.14:.23); v=max(v,ln(p.y-y,.8)*step(-.23,p.x)*step(p.x,l)); } }
 else if(id<6.5){ v=max(ln(r-.22,.8),ln(r-.1,.6)); v=max(v,max(ln(p.x,.5)*step(.05,abs(p.y))*step(abs(p.y),.32),ln(p.y,.5)*step(.05,abs(p.x))*step(abs(p.x),.32))); }
 else { v=ln(r-.27,.8); for(int i=0;i<6;i++){ float a=float(i)*1.0472; vec2 d=vec2(cos(a),sin(a)),n=vec2(-d.y,d.x); v=max(v,ln(dot(p,n)-.1,.6)*step(dot(p,d),.25)*step(-.06,dot(p,d))*step(r,.27)); } }
 return v; }
void main(){
 vec2 p=q*uS; vec3 c=mix(uGlass,uTint,min(1.,uHot*.75+uBlock*uLit*.25)); float a;
 if(uSide>.5){ a=(.5+.35*uLit+.25*(1.-abs(q.x)))*uAlpha; c=mix(c,uBeam,uLit*.35*(1.-uBlock)*exp(-q.x*q.x*3.)); o=vec4(c*a,a*mix(.12,1.,uInk)); return; }
 float d=box(p,uS,.022); if(d>0.) discard;
 float scale=1./(uS.y+uS.x); vec2 e=p*scale*1.55;
 float rim=ln(d+.002,1.1), inner=ln(d+.028,.4)*.35;
 float lamp=exp(-dot(p-uLamp,p-uLamp)/(uS.x*uS.y*1.6));
 float sheen=smoothstep(.2,0.,abs(p.x*.8+p.y*.55-uLamp.x*.7))*.075+smoothstep(.05,0.,abs(p.x*.8+p.y*.55-uLamp.x*.7+.13))*.06;
 float r=length(p); float hit=exp(-r*r*(30.-14.*uBlock)/(uS.y*3.4))*uLit; float ring=ln(r-.03-.05*uLit,.8)*uLit*.6;
 float ed=exp(d*26.)*.16;
 a=.045+ed+sheen+lamp*.08+uBlock*uLit*.2; vec3 col=c;
 float en=etch(e,uId)*(.3+.55*uLit+.2*lamp+.2*uHot); a=max(a,en); a=max(a,rim*(.62+.38*uLit)); a+=inner;
 vec3 g=mix(uBeam,uTint,uBlock); col=mix(col,g,clamp(hit*1.15,0.,1.)); a=clamp(a+hit*.62+ring,0.,1.);
 a*=uAlpha; o=vec4(col*a,a*mix(.25+.55*uBlock,1.,uInk)); }`;

const beamFragment = `#version 300 es
precision highp float; in vec2 q; in float vz; out vec4 o; uniform float uA,uB,uT,uInk,uAlpha,uEnd,uPulse; uniform vec3 uBeam,uCore;
float h(vec2 p){ return fract(sin(dot(p,vec2(41.3,289.1)))*43758.5453); }
void main(){ float s=mix(uA,uB,q.x*.5+.5), v=q.y;
 float core=exp(-v*v*2200.), glow=exp(-abs(v)*16.)*.5+exp(-abs(v)*5.)*.13;
 vec2 g=vec2(s*46.-uT*.35,v*13.); vec2 id=floor(g); float n=h(id); vec2 f=fract(g)-.5-(vec2(h(id+3.),h(id+7.))-.5)*.6;
 float mote=smoothstep(.13,0.,length(f*vec2(1.,1.4)))*step(.8,n)*(.5+.5*sin(uT*1.3+n*40.))*exp(-abs(v)*5.);
 float edge=1.-smoothstep(.75,1.,abs(v)); float pulse=1.+uPulse*(.5*sin(s*9.-uT*7.));
 float a=(core+glow*mix(1.,.6,uInk)+mote*.8)*edge*pulse*uAlpha*smoothstep(-2.5,-1.25,s)*(1.-smoothstep(1.2,1.88,s));
 vec3 c=mix(uBeam,uCore,clamp(core*1.2+mote*.5,0.,1.)); a=clamp(a,0.,1.); o=vec4(c*a,a*mix(.1,1.,uInk)); }`;

const groundVertex = `#version 300 es
in vec2 a; out vec2 q; void main(){ q=a; gl_Position=vec4(a,0.,1.); }`;
const groundFragment = `#version 300 es
precision highp float; in vec2 q; out vec4 o; uniform vec3 uTop,uLow,uLampC; uniform vec2 uPt,uSz,uC; uniform float uGlow,uInk,uCalm; uniform vec3 uBeam;
float h(vec2 p){ return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453); }
float n(vec2 p){ vec2 i=floor(p),f=fract(p); f=f*f*(3.-2.*f); return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),f.x),f.y); }
void main(){ vec2 px=(q*.5+.5)*uSz; px.y=uSz.y-px.y; vec3 c=mix(uTop,uLow,smoothstep(0.,1.,.5-q.y*.5));
 float wash=n(px*vec2(.0021,.0052))*.6+n(px*vec2(.012,.031)+7.)*.28+n(px*.09)*.12; c*=1.+(wash-.5)*mix(.24,.035,uInk);
 float l=exp(-dot(px-uPt,px-uPt)/(uSz.y*uSz.y*.09)); c+=uLampC*l*(1.-.55*uCalm);
 vec2 d=(px-uC)/uSz.y; c+=uBeam*exp(-d.y*d.y*26.-d.x*d.x*.9)*uGlow*mix(.13,.035,uInk);
 c+=(h(px+.5)-.5)/255.*1.6; o=vec4(c,1.); }`;

const hex = (value: string): Vec => [1, 3, 5].map(at => parseInt(value.slice(at, at + 2), 16) / 255) as Vec;
const palette = {
  dark: { top: hex("#0b2850"), low: hex("#04122a"), lamp: hex("#0d2747"), glass: hex("#a8d2ff"), beam: hex("#ff8242"), core: hex("#fff0df"),
    passed: hex("#8fe6cd"), failed: hex("#ff3044"), uncertain: hex("#ffd25a"), ink: 0 },
  light: { top: hex("#f1f5f8"), low: hex("#d8e3ec"), lamp: hex("#0e0b06"), glass: hex("#1c4c86"), beam: hex("#ef5a1c"), core: hex("#ff7a36"),
    passed: hex("#0b7a62"), failed: hex("#c4124c"), uncertain: hex("#a86f00"), ink: 1 },
};
const mixVec = (a: Vec, b: Vec, t: number) => a.map((value, at) => value + (b[at] - value) * t) as Vec;
/** Quick departure, no overshoot: the plates have left the reading area before the next view's text appears. */
const ease = (t: number) => 1 - (1 - t) ** 5;
/** The drifting light rests after this long without interaction, so an idle page costs nothing. */
const REST = 12_000;
const clamp = (value: number, low = 0, high = 1) => Math.min(high, Math.max(low, value));

export class PlateScene {
  private gl: WebGL2RenderingContext;
  private programs: Record<"plate" | "beam" | "ground", { id: WebGLProgram; at: Record<string, WebGLUniformLocation | null> }>;
  private frame = 0;
  private last = 0;
  private clock = 0;
  private restAt = 0;
  private pressed = false;
  private slow = 0;
  private quality = 1;
  private size = { w: 0, h: 0, dpr: 1 };
  private bench: { el: HTMLElement | null; mode: BenchMode } = { el: null, mode: "ambient" };
  private from: { pose: Pose; rect: Rect } | null = null;
  private current: { pose: Pose; rect: Rect };
  private moved = 0;
  private moving = 520;
  private pointer = { x: 0.5, y: 0.35, sx: 0.5, sy: 0.35 };
  private statuses: string[] = Array(PLATES).fill("idle");
  private lit = new Float32Array(PLATES);
  private lift = new Float32Array(PLATES);
  private hovered = -1;
  private chosen = -1;
  private head = -2.6;
  private play: { start: number; from: number; to: number; time: number } | null = null;
  private waiting = false;
  private alarm = 0;
  private tone = 0;
  private toneTarget = 0;
  private dirtyUntil = 0;
  private listeners = new Set<(points: PlatePoint[]) => void>();
  private disposed = false;

  constructor(private canvas: HTMLCanvasElement, private reduced: boolean, dark: boolean) {
    const gl = canvas.getContext("webgl2", { alpha: false, antialias: true, powerPreference: "low-power" });
    if (!gl) throw new Error("WebGL 2 is unavailable.");
    this.gl = gl;
    this.tone = this.toneTarget = dark ? 0 : 1;
    this.programs = { plate: this.program(vertex, plateFragment), beam: this.program(vertex, beamFragment), ground: this.program(groundVertex, groundFragment) };
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    this.resize();
    this.current = { pose: { ...poses.ambient }, rect: this.rect() };
    this.wake();
  }

  private program(vs: string, fs: string) {
    const gl = this.gl;
    const id = gl.createProgram()!;
    for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]] as const) {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(id, shader);
    }
    gl.bindAttribLocation(id, 0, "a");
    gl.linkProgram(id);
    if (!gl.getProgramParameter(id, gl.LINK_STATUS)) throw new Error("The scene shader is unsupported.");
    const at: Record<string, WebGLUniformLocation | null> = {};
    for (let index = 0; index < gl.getProgramParameter(id, gl.ACTIVE_UNIFORMS); index++) {
      const { name } = gl.getActiveUniform(id, index)!;
      at[name] = gl.getUniformLocation(id, name);
    }
    return { id, at };
  }

  /** Keep drawing at full rate for a short while after something changed. */
  wake(ms = 700) {
    const now = performance.now();
    this.dirtyUntil = Math.max(this.dirtyUntil, now + ms);
    this.restAt = now + REST;
    if (!this.frame && !this.disposed && !document.hidden) this.frame = requestAnimationFrame(this.tick);
  }

  resize() {
    const w = window.innerWidth, h = window.innerHeight;
    const budget = 1_700_000 * this.quality;
    const dpr = Math.min(window.devicePixelRatio || 1, Math.sqrt(budget / Math.max(1, w * h)), 2);
    this.size = { w, h, dpr };
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    this.wake();
  }

  setTheme(dark: boolean) { this.toneTarget = dark ? 0 : 1; this.wake(1200); }

  setPointer(x: number, y: number) {
    if (this.reduced) return;
    this.pointer.x = x / this.size.w;
    this.pointer.y = y / this.size.h;
    this.wake(900);
  }

  setBench(el: HTMLElement | null, mode: BenchMode) {
    if (el === this.bench.el && mode === this.bench.mode) return;
    this.from = this.last ? { pose: { ...this.current.pose }, rect: { ...this.current.rect } } : null;
    this.bench = { el, mode };
    this.moved = performance.now();
    this.wake(this.moving + 400);
  }

  releaseBench(el: HTMLElement) { if (this.bench.el === el) this.setBench(null, "ambient"); }

  /** Show recorded stage outcomes. The beam reaches the last plate before the first stage that did not pass. */
  show(statuses: string[], replay: boolean) {
    this.statuses = statuses.length === PLATES ? statuses : Array(PLATES).fill("idle");
    this.waiting = false;
    const blocked = this.statuses.findIndex(status => status !== "passed");
    const known = this.statuses.some(status => status !== "idle");
    const to = !known ? benchPositions[0].x : blocked < 0 ? 1.9 : benchPositions[blocked].x;
    if (this.reduced || !replay) {
      this.play = null;
      this.head = to;
      this.statuses.forEach((status, index) => { this.lit[index] = recorded.has(status) ? 1 : 0; });
    } else {
      this.lit.fill(0);
      const start = -1.9;
      this.play = { start: performance.now(), from: start, to, time: 420 + 330 * (to - start) };
      this.head = start;
    }
    this.wake(2600);
  }

  /** A request is in flight. Nothing about its stages is known, so only the source pulses. */
  wait() {
    this.statuses = ["passed", ...Array(PLATES - 1).fill("idle")];
    this.waiting = true;
    this.play = null;
    this.head = benchPositions[1].x;
    this.wake(1500);
  }

  reject() { this.alarm = this.reduced ? 0 : 1; this.wake(1600); }
  hover(index: number) { this.hovered = index; this.wake(500); }
  choose(index: number) { this.chosen = index; this.wake(700); }

  onLayout(listener: (points: PlatePoint[]) => void) {
    this.listeners.add(listener);
    this.wake();
    return () => { this.listeners.delete(listener); };
  }

  private rect(): Rect {
    const { el } = this.bench;
    if (el?.isConnected) {
      const box = el.getBoundingClientRect();
      if (box.width && box.height) return { x: box.left, y: box.top, w: box.width, h: box.height };
    }
    const { w, h } = this.size;
    return { x: w * 0.36, y: h * 0.2, w: w * 0.8, h: h * 0.95 };
  }

  private tick = (now: number) => {
    this.frame = 0;
    if (this.disposed || document.hidden) return;
    const busy = now < this.dirtyUntil;
    const { mode } = this.bench;
    const drifting = !this.reduced && (this.waiting || ((mode === "hero" || mode === "idle") && now < this.restAt));
    if (busy || drifting) this.frame = requestAnimationFrame(this.tick);
    // Full rate is for movement the reader is following. Drift and the faint background need half of it.
    const calm = !busy || (mode === "ambient" && !this.from);
    if (calm && this.frame && now - this.last < 31) return;
    const dt = Math.min(0.05, (now - this.last) / 1000 || 0.016);
    const pressed = busy && !calm;
    if (pressed && this.pressed) {
      // Lower the resolution if the device cannot keep up; never raise it again during the visit.
      this.slow = now - this.last > 30 ? this.slow + 1 : Math.max(0, this.slow - 1);
      if (this.slow > 24 && this.quality > 0.3) { this.quality *= 0.62; this.slow = 0; this.resize(); }
    }
    this.pressed = pressed;
    this.last = now;
    this.clock += dt;
    this.step(now, dt);
    this.draw(this.reduced ? 0 : this.clock);
  };

  private step(now: number, dt: number) {
    const target = poses[this.bench.mode];
    const rect = this.rect();
    const t = this.reduced || !this.from ? 1 : ease(clamp((now - this.moved) / this.moving));
    const { from } = this;
    if (from && t < 1) {
      for (const key of poseKeys) this.current.pose[key] = from.pose[key] + (target[key] - from.pose[key]) * t;
      // The plates dim faster than they travel when a view needs the space for text.
      if (target.alpha < from.pose.alpha) this.current.pose.alpha = from.pose.alpha + (target.alpha - from.pose.alpha) * Math.min(1, t * 1.06);
      for (const key of ["x", "y", "w", "h"] as const) this.current.rect[key] = from.rect[key] + (rect[key] - from.rect[key]) * t;
    } else {
      this.from = null;
      this.current = { pose: { ...target }, rect };
    }
    const k = this.reduced ? 1 : 1 - Math.exp(-dt * 5);
    this.pointer.sx += (this.pointer.x - this.pointer.sx) * k;
    this.pointer.sy += (this.pointer.y - this.pointer.sy) * k;
    this.tone += (this.toneTarget - this.tone) * (this.reduced ? 1 : 1 - Math.exp(-dt * 7));
    this.alarm = Math.max(0, this.alarm - dt * 0.9);
    if (this.play) {
      const at = clamp((now - this.play.start) / this.play.time);
      this.head = this.play.from + (this.play.to - this.play.from) * (1 - (1 - at) ** 1.7);
      if (at >= 1) this.play = null;
    }
    const quick = this.reduced ? 1 : 1 - Math.exp(-dt * 9);
    for (let index = 0; index < PLATES; index++) {
      const status = this.statuses[index];
      const reached = this.head >= benchPositions[index].x - 0.01 || !this.play;
      const goal = recorded.has(status) && reached ? 1 : 0;
      this.lit[index] += (goal - this.lit[index]) * quick;
      const raise = index === this.chosen ? 1 : index === this.hovered ? 0.55 : 0;
      this.lift[index] += (raise - this.lift[index]) * quick;
    }
  }

  private draw(time: number) {
    const { gl, size, tone } = this;
    const { rect } = this.current;
    // Ink on a pale ground reads stronger than light on a dark one, so the ambient bench is quieter there.
    const pose = { ...this.current.pose, alpha: this.current.pose.alpha * (this.bench.mode === "ambient" ? 1 - 0.72 * tone : 1) };
    const { dark, light } = palette;
    const colour = (name: "top" | "low" | "lamp" | "glass" | "beam" | "core" | "passed" | "failed" | "uncertain") => mixVec(dark[name], light[name], tone);
    const beam = colour("beam"), glass = colour("glass");
    const { unit, cx, cy } = this.fit(pose, rect);
    const sway = this.reduced ? 0 : Math.sin(time * 0.35) * 0.012;
    const yaw = pose.yaw + (this.pointer.sx - 0.5) * 0.13 + sway;
    const pitch = pose.pitch + (this.pointer.sy - 0.5) * 0.09;
    const rot: [number, number, number, number] = [Math.cos(yaw), Math.sin(yaw), Math.cos(pitch), Math.sin(pitch)];
    const map = [unit * 2 / size.w, unit * 2 / size.h, cx * 2 / size.w - 1, 1 - cy * 2 / size.h] as const;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);

    const ground = this.programs.ground;
    gl.useProgram(ground.id);
    gl.uniform3fv(ground.at.uTop, colour("top"));
    gl.uniform3fv(ground.at.uLow, colour("low"));
    gl.uniform3fv(ground.at.uLampC, colour("lamp"));
    gl.uniform3fv(ground.at.uBeam, beam);
    gl.uniform2f(ground.at.uPt, this.pointer.sx * size.w, this.pointer.sy * size.h);
    gl.uniform2f(ground.at.uSz, size.w, size.h);
    gl.uniform2f(ground.at.uC, cx - unit * 0.5, cy);
    gl.uniform1f(ground.at.uGlow, pose.alpha);
    gl.uniform1f(ground.at.uInk, tone);
    gl.uniform1f(ground.at.uCalm, this.bench.mode === "hero" ? 0 : 1);
    gl.disable(gl.BLEND);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.enable(gl.BLEND);

    for (const name of ["plate", "beam"] as const) {
      const { id, at } = this.programs[name];
      gl.useProgram(id);
      gl.uniform4fv(at.uR, rot);
      gl.uniform1f(at.uP, pose.persp);
      gl.uniform4fv(at.uM, map as unknown as number[]);
      gl.uniform1f(at.uAlpha, pose.alpha);
      gl.uniform1f(at.uInk, tone);
      gl.uniform1f(at.uT, time);
      gl.uniform3fv(at.uBeam, beam);
    }
    const { at: pa, id: plateId } = this.programs.plate;
    const { at: ba, id: beamId } = this.programs.beam;
    gl.uniform3fv(ba.uCore, colour("core"));
    gl.uniform1f(ba.uPulse, this.waiting && !this.reduced ? 1 : 0);

    const segment = (a: number, b: number) => {
      const end = Math.min(b, this.head);
      if (end <= a) return;
      gl.useProgram(beamId);
      gl.uniform3f(ba.uO, (a + end) / 2, 0, 0);
      gl.uniform3f(ba.uU, (end - a) / 2, 0, 0);
      gl.uniform3f(ba.uV, 0, 0.17, 0);
      gl.uniform1f(ba.uA, a);
      gl.uniform1f(ba.uB, end);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    };

    const thick = 0.011;
    const points: PlatePoint[] = Array(PLATES);
    const xs = [...new Set(benchPositions.map(item => item.x))];
    // The bench recedes to the right, so draw from the far end towards the viewer.
    for (let slot = xs.length - 1; slot >= 0; slot--) {
      segment(xs[slot], xs[slot + 1] ?? 1.9);
      benchPositions.forEach((place, index) => {
        if (place.x !== xs[slot]) return;
        const half = place.half !== 0;
        const ph = half ? pose.ph * 0.475 : pose.ph;
        const raise = this.lift[index];
        const y = place.half * pose.ph * 0.525 + raise * pose.ph * (half ? 0.1 * place.half : 0.12);
        const status = this.statuses[index];
        const alarmed = index === 0 ? this.alarm : 0;
        const blocked = status === "failed" || status === "uncertain" ? 1 : 0;
        const tint = alarmed > 0.01 ? mixVec(glass, colour("failed"), clamp(alarmed * 2)) :
          status === "failed" ? colour("failed") : status === "uncertain" ? colour("uncertain") : status === "passed" ? colour("passed") : glass;
        const lit = Math.max(this.lit[index], alarmed);
        const dx = raise * -0.035;
        gl.useProgram(plateId);
        gl.uniform3fv(pa.uTint, tint);
        gl.uniform3fv(pa.uGlass, status === "skipped" ? mixVec(glass, colour("low"), 0.35) : glass);
        gl.uniform1f(pa.uId, index);
        gl.uniform1f(pa.uLit, lit);
        gl.uniform1f(pa.uHot, clamp(lit * (blocked || alarmed ? 1 : 0.55) + raise * 0.5));
        gl.uniform1f(pa.uBlock, blocked || (alarmed > 0.01 ? 1 : 0));
        gl.uniform2f(pa.uS, pose.pw, ph);
        gl.uniform2f(pa.uLamp, (this.pointer.sx - 0.5) * pose.pw * -2.4, (0.5 - this.pointer.sy) * ph * 2.2);
        const quad = (o: Vec, u: Vec, v: Vec, side: number) => {
          gl.uniform3fv(pa.uO, o);
          gl.uniform3fv(pa.uU, u);
          gl.uniform3fv(pa.uV, v);
          gl.uniform1f(pa.uSide, side);
          gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        };
        const x = place.x + dx;
        quad([x, y + ph, 0], [0, 0, pose.pw * 0.96], [thick, 0, 0], 1);
        quad([x, y, pose.pw], [0, ph * 0.96, 0], [thick, 0, 0], 1);
        quad([x, y, -pose.pw], [0, ph * 0.96, 0], [thick, 0, 0], 1);
        quad([x - thick, y, 0], [0, 0, -pose.pw], [0, ph, 0], 0);
        points[index] = this.project(x, y, ph, pose, rot, unit, cx, cy);
      });
    }
    segment(-2.45, xs[0]);
    this.listeners.forEach(listener => listener(points));
  }

  /** Scale and centre the bench so its drawn outline fills the slot, leaving room for the stage labels. */
  private fit(pose: Pose, rect: Rect) {
    const rot = [Math.cos(pose.yaw), Math.sin(pose.yaw), Math.cos(pose.pitch), Math.sin(pose.pitch)];
    let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity;
    for (const x of [-1, 1]) {
      const box = this.project(x, 0, pose.ph, pose, rot, 1, 0, 0);
      left = Math.min(left, box.x - box.width / 2); right = Math.max(right, box.x + box.width / 2);
      top = Math.min(top, box.top); bottom = Math.max(bottom, box.bottom);
    }
    const height = Math.max(rect.h - pose.foot * 1.6, 40);
    const unit = Math.min(rect.w * 0.94 / (right - left), height * 0.94 / (bottom - top));
    return { unit, cx: rect.x + rect.w / 2 - unit * (left + right) / 2, cy: rect.y + pose.foot * 0.6 + height / 2 - unit * (top + bottom) / 2 };
  }

  private project(x: number, y: number, ph: number, pose: Pose, rot: number[], unit: number, cx: number, cy: number): PlatePoint {
    const at = (py: number, pz: number) => {
      const rx = x * rot[0] + pz * rot[1];
      let rz = -x * rot[1] + pz * rot[0];
      const ry = py * rot[2] - rz * rot[3];
      rz = py * rot[3] + rz * rot[2];
      const w = Math.max(1 + rz * pose.persp, 0.05);
      return [cx + rx / w * unit, cy - ry / w * unit];
    };
    const corners = [at(y + ph, pose.pw), at(y + ph, -pose.pw), at(y - ph, pose.pw), at(y - ph, -pose.pw)];
    const left = Math.min(...corners.map(corner => corner[0])), right = Math.max(...corners.map(corner => corner[0]));
    return { x: (left + right) / 2, width: right - left, top: Math.min(corners[0][1], corners[1][1]), bottom: Math.max(corners[2][1], corners[3][1]) };
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    this.listeners.clear();
  }
}
