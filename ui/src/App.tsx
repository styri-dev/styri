import { Component, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type BridgeState, bridgeUrl, type RobotModel, useBridge, useNow } from "./bridge";
import { Banners, Header, StopAllBanner } from "./control/Header";
import { stopDriving } from "./control/driveStop";
import { modeOf } from "./control/Mode";
import { NOTICE_MS, RobotCard } from "./control/RobotCard";
import { Activity } from "./tabs/Activity";
import { Configuration } from "./tabs/Configuration";
import { Empty } from "./tabs/Empty";
import { Fleet } from "./tabs/Fleet";
import { IncidentsLocked } from "./tabs/Incidents";
import { Login } from "./tabs/Login";
import { RobotPage } from "./tabs/RobotPage";
import { SiteMap } from "./tabs/SiteMap";
import { Topics } from "./tabs/Topics";
import { Users } from "./tabs/Users";
import { type Access, accessOf, type RobotView, robotView, sorted } from "./view";

const URL = bridgeUrl();
export const TABS = [["fleet", "Fleet"], ["map", "Map"], ["incidents", "Incidents"], ["activity", "Activity"], ["topics", "Topics"]] as const;
const PHONE = 640;
const WIDE = 1280; // the fleet list beside the map

export type View = "fleet" | "map" | "activity" | "incidents" | "topics" | "robot" | "login" | "users" | "configuration" | "shift-report";

/** One place on a Send to…: where, how it's reached, and the heading to end on (null: any). */
export interface SendStop {
  dest?: string;
  via?: string;
  node?: string;
  point?: [number, number];
  path?: [number, number][]; // site metres
  theta?: number | null; // radians, counter-clockwise from the map's x axis
}

/** Send to…: tap the map, then confirm. The stop being picked, after any stops already added (a route). */
export interface SendPlan extends SendStop {
  step: "pick" | "confirm";
  stops?: SendStop[];
}

export interface PanelUi {
  sel: string | null;
  select: (name: string | null) => void;
  send: SendPlan | null;
  setSend: (s: SendPlan | null) => void;
  drive: boolean;
  setDrive: (on: boolean) => void;
  /** Done: zero velocity, then back to where Drive was opened (the map with that robot selected, or its page). */
  doneDriving: () => void;
  sheetOpen: boolean;
  setSheetOpen: (open: boolean) => void;
  sheetH: number;
  // The map card comes up from the bottom as a sheet: phones, portrait tablets, and windows under 900 px. A landscape
  // tablet 900 px or wider keeps it on the right, as on a desktop.
  sheet: boolean;
}

/** What an edition built on Styri Core can add to the panel. Core passes none. */
export interface PanelPlugin {
  banner?: (ctx: PanelContext) => ReactNode; // under the tabs
  license?: (ctx: PanelContext) => string | undefined; // the line beside FLEET
  incidents?: (ctx: PanelContext, id?: string) => ReactNode; // the Incidents tab; Core's says what Pilot unlocks
  settings?: (ctx: PanelContext) => ReactNode; // more on Users and settings, for an admin
  robotTools?: (ctx: PanelContext, robot: RobotModel) => ReactNode; // more on a robot's page
  incidentCount?: (ctx: PanelContext) => number | undefined; // open incidents, on the Incidents tab
  cardCause?: (ctx: PanelContext, v: RobotView) => ReactNode; // on a robot's card, under its reason; Core's is a tease
  shiftReport?: (ctx: PanelContext) => ReactNode; // #shift-report; Core has none, so links to it show only with Pro
}

export type ThemeMode = "device" | "light" | "dark";

export interface PanelContext {
  state: BridgeState;
  send: (payload: Record<string, unknown>) => void;
  select: (topic: string, robot?: number) => void;
  retryNow: () => void;
  now: number;
  width: number;
  phone: boolean;
  wide: boolean;
  disc: boolean;
  access: Access;
  robots: RobotView[]; // sorted for the screen
  ui: PanelUi;
  view: View;
  go: (view: View, id?: string, keepDrive?: boolean) => void;
  /** An in-app back (a breadcrumb, ← Fleet): the browser's own back when that's where it leads, so Back and the
   *  in-app back agree and no loop of pages builds up; otherwise to that page. */
  back: (view: View, id?: string, keepDrive?: boolean) => void;
  openMap: (name: string) => void;
  openRobot: (name: string, opts?: { drive?: boolean }) => void;
  hasMap: boolean;
  noRobots: boolean; // the bridge is up, and no robot has ever reported
  theme: "dark" | "light"; // what shows
  themeMode: ThemeMode; // what the user picked: follow the device, or a fixed one
  setThemeMode: (m: ThemeMode) => void;
  toggleTheme: () => void;
  setWall: (on: boolean) => void;
  wall: boolean;
  /** Out of the wall display, to the page it was opened from; `home`: to Fleet. */
  exitWall: (home?: boolean) => void;
  plugin: PanelPlugin;
}

interface Route { view: View; id?: string }

function parseRoute(): Route {
  const [view, id] = location.hash.replace(/^#/, "").split("/");
  const known: View[] = ["fleet", "map", "activity", "incidents", "topics", "robot", "login", "users", "configuration", "shift-report"];
  return known.includes(view as View) && (view !== "robot" || id) ? { view: view as View, id: id && decodeURIComponent(id) } : { view: "fleet" };
}

// Follow the device by default; Light or Dark from the user menu, or ?theme=light|dark, remembered on this browser.
const THEME_KEY = "styri.theme";
function initialTheme(): ThemeMode {
  const q = new URLSearchParams(location.search).get("theme");
  const ok = (t: string | null): t is ThemeMode => t === "device" || t === "light" || t === "dark";
  try {
    if (ok(q)) localStorage.setItem(THEME_KEY, q);
    const kept = localStorage.getItem(THEME_KEY);
    return ok(kept) ? kept : "device";
  } catch {
    return ok(q) ? q : "device";
  }
}

const darkQuery = () => window.matchMedia?.("(prefers-color-scheme: dark)");

/** Before the first render: the page is in the user's theme from the start, even if a page fails to draw. */
export function applyThemeEarly(): void {
  const m = initialTheme();
  document.documentElement.dataset.theme = m === "device" ? (darkQuery()?.matches ? "dark" : "light") : m;
}

/** One page that fails to draw says so; the header, the tabs and every other page keep working. */
class PageBoundary extends Component<{ children: ReactNode }, { error: string | null }> {
  state = { error: null as string | null };
  static getDerivedStateFromError(e: unknown) { return { error: e instanceof Error ? e.message : String(e) }; }
  componentDidCatch(e: unknown) { console.error("Styri: this page failed to draw", e); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="pagefail" role="alert" data-testid="page-failed">
        <p className="pagefail__title">This page couldn't be shown.</p>
        <p className="text-2">The other tabs still work. <button type="button" className="linksm" onClick={() => this.setState({ error: null })}>Try again</button></p>
        <p className="mono small text-3">{this.state.error}</p>
      </div>
    );
  }
}
function useDeviceDark(): boolean {
  const [dark, setDark] = useState(() => !!darkQuery()?.matches);
  useEffect(() => {
    const m = darkQuery();
    if (!m) return;
    const on = () => setDark(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return dark;
}

function useViewport(): [number, number] {
  const [wh, setWh] = useState<[number, number]>([window.innerWidth, window.innerHeight]);
  useEffect(() => {
    // Safari can give a page more height than it shows: 100dvh then runs on under its bottom bar, until a scroll this
    // page never makes. .app is pinned to the window's edges (position: fixed), and held here to the height that's
    // really visible. Not while typing: the keyboard takes that height, and the page shouldn't jump.
    const vv = window.visualViewport;
    const root = document.documentElement;
    const measure = () => {
      const typing = document.activeElement?.matches("input, textarea, select");
      const seen = vv && !typing ? Math.round(vv.height * vv.scale) : window.innerHeight;
      if (seen < window.innerHeight - 1) root.style.setProperty("--app-h", `${seen}px`);
      else root.style.removeProperty("--app-h");
    };
    const on = () => { setWh([window.innerWidth, window.innerHeight]); measure(); };
    measure();
    window.addEventListener("resize", on);
    window.addEventListener("pageshow", on);
    document.addEventListener("focusout", measure);
    vv?.addEventListener("resize", measure);
    return () => {
      window.removeEventListener("resize", on);
      window.removeEventListener("pageshow", on);
      document.removeEventListener("focusout", measure);
      vv?.removeEventListener("resize", measure);
    };
  }, []);
  return wh;
}

export function logout(send: PanelContext["send"]) {
  send({ action: "LOGOUT" });
  void fetch("/api/logout", { cache: "no-store" });
}

export function App({ plugin = {} }: { plugin?: PanelPlugin }) {
  const { state, select, send, retryNow } = useBridge(URL);
  const now = useNow();
  const [width, height] = useViewport();
  const phone = width < PHONE, wide = width >= WIDE;
  const sheet = phone || (width < 1100 && (width < 900 || height > width));
  const [route, setRoute] = useState(parseRoute);
  const [from, setFrom] = useState<View>("fleet"); // where the robot page and login go back to
  const [themeMode, setMode] = useState(initialTheme);
  const deviceDark = useDeviceDark();
  const theme: "dark" | "light" = themeMode === "device" ? (deviceDark ? "dark" : "light") : themeMode;
  const [wall, setWall] = useState(() => new URLSearchParams(location.search).has("wall"));
  const [sel, setSel] = useState<string | null>(null);
  const [plan, setPlan] = useState<SendPlan | null>(null);
  const [drive, setDriveOn] = useState(false);
  const setDrive = useCallback((on: boolean) => { if (!on) stopDriving(); setDriveOn(on); }, []);
  const drivenFrom = useRef<"map" | "robot">("robot"); // where Drive was opened: Done goes back there
  const wallFrom = useRef("#fleet"); // the page the wall display was opened from
  const [sheetOpen, setSheetOpen] = useState(false);
  const [sheetH, setSheetH] = useState(0);
  const sheetRef = useRef<HTMLElement | null>(null);
  const navRef = useRef<HTMLElement | null>(null);

  // Each page in this tab's history notes the page it was opened from (in the browser's own history state, which
  // Back and Forward restore), so an in-app back can be the browser's back (see back below).
  useEffect(() => {
    const on = (e: HashChangeEvent) => {
      stopDriving();
      if (parseRoute().view !== "fleet") setWall(false); // the wall display is Fleet's: any other page ends it
      // Only for the page this event is about: two quick changes fire their events after both have happened.
      if (e.newURL === location.href && (!history.state || !("styriPrev" in history.state))) {
        history.replaceState({ ...(history.state ?? {}), styriPrev: e.oldURL.includes("#") ? `#${e.oldURL.split("#")[1]}` : "#fleet" }, "");
      }
      setRoute(parseRoute());
    };
    window.addEventListener("hashchange", on);
    window.addEventListener("popstate", stopDriving); // the browser's Back, and a swipe from the edge: before the page changes
    return () => { window.removeEventListener("hashchange", on); window.removeEventListener("popstate", stopDriving); };
  }, []);
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);

  // Leaving a page ends a drive, unless it's to the same robot's page or the map with it selected.
  const go = useCallback((view: View, id?: string, keepDrive = false) => {
    stopDriving();
    setPlan(null);
    if (!keepDrive) setDrive(false);
    if (view === "robot" || view === "login") setFrom((f) => (route.view === "robot" || route.view === "login" ? f : route.view));
    location.hash = id ? `${view}/${encodeURIComponent(id)}` : view;
  }, [route.view, setDrive]);
  const back = useCallback((view: View, id?: string, keepDrive = false) => {
    const h = `#${id ? `${view}/${encodeURIComponent(id)}` : view}`;
    if (history.state?.styriPrev === h) {
      stopDriving();
      setPlan(null);
      if (!keepDrive) setDrive(false);
      history.back();
    } else go(view, id, keepDrive);
  }, [go, setDrive]);

  const enterWall = useCallback(() => {
    wallFrom.current = location.hash || "#fleet";
    setWall(true);
    go("fleet");
  }, [go]);
  const exitWall = useCallback((home = false) => {
    const [view, id] = (home ? "fleet" : wallFrom.current.replace(/^#/, "")).split("/");
    wallFrom.current = "#fleet";
    setWall(false);
    if (view !== "fleet") back(view as View, id && decodeURIComponent(id));
  }, [back]);
  useEffect(() => {
    if (!wall) return;
    const on = (e: KeyboardEvent) => e.key === "Escape" && exitWall();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [wall, exitWall]);

  const access = useMemo(() => accessOf(state.control), [state.control]);
  const robots = useMemo(() => sorted(state.fleet.map((r) => robotView(r, { state, now, name: access.name }))), [state, now, access.name]);
  const site = state.hello?.site;
  const hasMap = !!(site?.graph || site?.background);

  const pick = useCallback((name: string | null) => {
    setSel(name);
    setPlan(null);
    setDrive(false);
    setSheetOpen(false);
  }, [setDrive]);
  const doneDriving = () => {
    setDrive(false);
    if (drivenFrom.current === "map" && route.view === "robot" && hasMap) back("map"); // the robot is still selected
  };
  const ui: PanelUi = { sel, select: pick, send: plan, setSend: setPlan, drive, setDrive, doneDriving, sheetOpen, setSheetOpen, sheetH, sheet };

  const noRobots = !!state.hello && state.fleet.length > 0 && state.fleet.every((r) => r.last_seen == null && r.online !== true);
  const view = route.view === "users" && !access.admin ? "fleet"
    : route.view === "shift-report" && !plugin.shiftReport ? "activity" // Core has no shift report
    : route.view === "login" && state.hello && (!access.auth || (access.loggedIn && access.role !== "viewer")) ? from
    : route.view;
  // Whoever just logged in leaves the login. (A viewer may open it on purpose, to switch to an operator.)
  const who = useRef(access.name);
  useEffect(() => {
    if (access.name && access.name !== who.current && route.view === "login") {
      history.replaceState(null, "", `#${from}`);
      setRoute({ view: from });
    }
    who.current = access.name;
  }, [access.name, route.view, from]);
  // Logged in from #login: the address follows, so a reload doesn't land back there.
  useEffect(() => {
    if (route.view === "login" && view !== "login") {
      history.replaceState(null, "", `#${view}`);
      setRoute({ view });
    }
  }, [route.view, view]);
  const disc = state.conn !== "open";
  const openRobot = (name: string, opts?: { drive?: boolean }) => {
    const drive = !!opts?.drive || (ui.drive && sel === name);
    if (opts?.drive) drivenFrom.current = view === "map" ? "map" : "robot";
    setSel(name);
    go("robot", name, drive);
    if (drive) setDrive(true);
  };
  const openMap = (name: string) => {
    if (!hasMap) return openRobot(name); // nothing to show it on
    pick(name);
    go("map");
  };
  const ctx: PanelContext = {
    state, send, select, retryNow, now, width, phone, wide, disc, access, robots, ui, view, go, back, openMap, openRobot, hasMap, noRobots,
    theme, themeMode, setThemeMode: (m) => {
      setMode(m);
      try { localStorage.setItem(THEME_KEY, m); } catch { /* private window */ }
    },
    toggleTheme: () => ctx.setThemeMode(theme === "dark" ? "light" : "dark"), setWall: (on) => (on ? enterWall() : exitWall()), wall, exitWall, plugin,
  };

  // The card shows on the map and, with control on, beside the robot page.
  const detailName = view === "robot" ? route.id : null;
  const cardRobot = robots.find((v) => v.r.name === (view === "robot" ? detailName : sel));
  // A Listen robot has nothing to press, so its phone page isn't covered by a sheet that only says so: the page says
  // it, after the task. A refusal still gets the sheet for its few seconds.
  const noSheet = view === "robot" && !!cardRobot && modeOf(cardRobot.r) === "listen"
    && !(state.notice?.robot === cardRobot.r.id && now - state.notice.at < NOTICE_MS);
  const showCard = !!cardRobot && !noSheet && !wall && ((view === "map" && hasMap) || (view === "robot" && access.control && phone)); // R4: off a phone the robot page draws its own
  useEffect(() => {
    const el = sheetRef.current;
    if (!el) { setSheetH(0); return; }
    const ro = new ResizeObserver(() => setSheetH(Math.round(el.getBoundingClientRect().height)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [showCard, phone]);

  const locked = !!state.hello?.locked;
  const driving = drive && view === "robot" && phone && !!cardRobot;
  const tabsAt = wall ? null : phone ? (driving ? null : "bottom") : "top";
  const curTab = view === "robot" || view === "login" ? from : view === "shift-report" ? "incidents" : view;
  const incidentCount = plugin.incidentCount?.(ctx);
  // A tab bar that scrolls sideways (a narrow phone) keeps the active tab in view.
  useEffect(() => {
    const a = navRef.current?.querySelector<HTMLElement>(".tab--active");
    const nav = navRef.current;
    if (!a || !nav || nav.scrollWidth <= nav.clientWidth) return;
    nav.scrollLeft = Math.max(0, a.offsetLeft - (nav.clientWidth - a.offsetWidth) / 2);
  }, [curTab, tabsAt, width]);
  const tabBar = (
    <nav className={`tabs tabs--${tabsAt}`} aria-label="Sections" ref={navRef}>
      {TABS.map(([key, label]) => (
        <a key={key} href={`#${key}`} className={`tab ${curTab === key ? "tab--active" : ""}`} aria-current={curTab === key ? "page" : undefined}
          data-tab={key} onClick={() => { setPlan(null); setDrive(false); }}>
          {label}
          {key === "incidents" && incidentCount ? <span className="tab__count" data-testid="incidents-count">{incidentCount}</span> : null}
          {key === "incidents" && !plugin.incidents && !phone ? <span className="tab__chip">Pilot</span> : null}
        </a>
      ))}
    </nav>
  );

  if (locked) {
    return (
      <div className="app">
        <Header ctx={ctx} bare />
        <main className="main"><Login ctx={ctx} locked /></main>
      </div>
    );
  }

  let page: ReactNode;
  if (!state.hello) page = <p className="waiting">Waiting for the bridge…</p>;
  else if (view === "login") page = <Login ctx={ctx} />;
  else if (view === "users") page = <Users ctx={ctx} />;
  else if (view === "configuration") page = <Configuration ctx={ctx} />;
  else if (view === "activity") page = <Activity ctx={ctx} />;
  else if (view === "shift-report") page = plugin.shiftReport!(ctx);
  else if (view === "incidents") page = plugin.incidents ? plugin.incidents(ctx, route.id) : <IncidentsLocked ctx={ctx} />;
  else if (view === "topics") page = <Topics ctx={ctx} />;
  else if (view === "robot") page = <RobotPage ctx={ctx} name={route.id!} back={from} />;
  else if (noRobots) page = <Empty ctx={ctx} />;
  else if (view === "map") page = <SiteMap ctx={ctx} />;
  else page = <Fleet ctx={ctx} />;

  return (
    <div className="app" data-view={view}>
      <Header ctx={ctx} hideStrip={driving} />
      {tabsAt === "top" && tabBar}
      <Banners ctx={ctx} />
      {plugin.banner?.(ctx)}
      <StopAllBanner ctx={ctx} />
      <div className="main">
        <div className={`main__page ${disc ? "is-frozen" : ""}`}><PageBoundary key={`${view}/${route.id ?? ""}`}>{page}</PageBoundary></div>
        {showCard && <RobotCard ref={sheetRef} ctx={ctx} v={cardRobot!} where={view === "robot" ? "detail" : "map"} />}
      </div>
      {tabsAt === "bottom" && tabBar}
    </div>
  );
}
