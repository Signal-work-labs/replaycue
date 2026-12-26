import { useEffect, useState, type ReactNode, type MouseEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { formatActor } from "../utils/format";
import replayCueMark from "../assets/replaycue-mark.svg?no-inline";

const NAV_ITEMS = [
  { key: "overview", to: "/overview", label: "Overview", icon: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z" },
  { key: "calls", to: "/", label: "Calls", icon: "M3 12h2m3-4v8m4-12v16m4-12v8m3-4h2" },
  { key: "reviews", to: "/reviews", label: "Review inbox", icon: "M4 4h16v16H4zM4 13h5l1 3h4l1-3h5" },
  { key: "imports", to: "/imports", label: "Imports", icon: "M4 15v5h16v-5M12 4v11m-4-4 4 4 4-4" },
  { key: "deals", to: "/deals", label: "Deals", icon: "M3 7h18v13H3zM8 7V4h8v3M3 12h18m-10 0v2h2v-2" },
  { key: "trends", to: "/trends", label: "Trends", icon: "M3 3v18h18M7 14l4-4 4 2 6-6" },
  { key: "audit", to: "/audit", label: "Audit log", icon: "M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h4" },
  { key: "settings", to: "/settings", label: "Settings", icon: "M4 6h16M4 12h16M4 18h16M8 4v4m8 2v4m-6 2v4" },
] as const;

export function Layout({ children }: { children: ReactNode }) {
  const { me, version, authError, signOut } = useAuth();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);
  useEffect(() => { setMobileOpen(false); }, [pathname]);
  const current = NAV_ITEMS.find(({ to }) => to !== "/" && (pathname === to || pathname.startsWith(to + "/")))
    ?? NAV_ITEMS[1];
  const actor = me ? formatActor(me.actor) : "";
  const scrollToSection = (event: MouseEvent<HTMLAnchorElement>, id: string) => {
    event.preventDefault();
    document.getElementById(id)?.scrollIntoView({ block: "start" });
  };

  const handleSignOut = async () => {
    if (await signOut()) navigate("/signin");
  };

  const brand = (
    <Link className="brand" to={me ? "/overview" : "/"}>
      <img className="brand-mark" src={replayCueMark} alt="" width="34" height="34" />
      ReplayCue
    </Link>
  );

  if (!me) {
    return (
      <>
        <header className="site-header">
          <div className="public-header-inner">
            {brand}
            {pathname === "/" ? (
              <>
                <nav className="public-nav" aria-label="Product">
                  <a href="#workflow" onClick={(e) => scrollToSection(e, "workflow")}>Workflow</a>
                  <a href="#evidence" onClick={(e) => scrollToSection(e, "evidence")}>Evidence review</a>
                  <a href="#governance" onClick={(e) => scrollToSection(e, "governance")}>Governance</a>
                </nav>
                <Link className="btn primary" to="/signin">Open workspace</Link>
              </>
            ) : <Link className="public-back" to="/">Back to home</Link>}
          </div>
        </header>
        <main className="public-main">{children}</main>
      </>
    );
  }

  if (me.super_admin) {
    return (
      <div className="app-shell platform-shell">
        <aside className="workspace-sidebar">
          <Link className="brand" to="/platform">
            <img className="brand-mark" src={replayCueMark} alt="" width="34" height="34" />
            ReplayCue
          </Link>
          <div className="workspace-identity"><strong>Platform</strong><small>Super administrator</small></div>
          <nav className="workspace-nav" aria-label="Main">
            <Link to="/platform" aria-current="page">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M4 4h16v16H4zM8 9h8m-8 4h8m-8 4h5" />
              </svg>
              Platform admin
            </Link>
          </nav>
          <div className="workspace-account">
            <span className="workspace-avatar" aria-hidden="true">S</span>
            <div><strong title={actor}>{actor}</strong>{version && <small>{version}</small>}</div>
          </div>
        </aside>
        <div className="workspace-content">
          <header className="workspace-topbar">
            <span className="workspace-location">Platform <span aria-hidden="true">/</span> <strong>Administration</strong></span>
            <button type="button" className="btn" onClick={handleSignOut}>Sign out</button>
          </header>
          <main>{authError && <p className="error" role="alert">{authError}</p>}{children}</main>
        </div>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <aside className={`workspace-sidebar${mobileOpen ? " mobile-open" : ""}`}>
        <div className="workspace-brand-row">
          {brand}
          <button className="btn mobile-nav-toggle" type="button" aria-label={mobileOpen ? "Close navigation" : "Open navigation"}
            aria-expanded={mobileOpen} aria-controls="workspace-navigation" onClick={() => setMobileOpen(!mobileOpen)}>
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d={mobileOpen ? "M5 5l14 14M19 5L5 19" : "M4 6h16M4 12h16M4 18h16"} />
            </svg>
            <span>{mobileOpen ? "Close" : "Menu"}</span>
          </button>
        </div>
        <div className="workspace-identity"><strong>Workspace</strong><small>{me.admin ? "Workspace administrator" : "Workspace member"}</small></div>
        <nav id="workspace-navigation" className="workspace-nav" aria-label="Main">
          {NAV_ITEMS.filter(({ key }) => key !== "audit" || me.admin).map(({ key, to, label, icon }) => (
            <div className={key === (me.admin ? "audit" : "settings") ? "workspace-governance" : undefined} key={key}>
              {key === (me.admin ? "audit" : "settings") && <span className="workspace-nav-label">Governance</span>}
              <Link to={to} aria-current={current.key === key ? "page" : undefined} onClick={() => setMobileOpen(false)}>
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d={icon} />
                </svg>
                {label}
              </Link>
            </div>
          ))}
        </nav>
        <div className="workspace-account">
          <span className="workspace-avatar" aria-hidden="true">{actor.slice(0, 1).toUpperCase()}</span>
          <div>
            <strong title={actor}>{actor}</strong>
            {version && <small>{version}</small>}
          </div>
        </div>
      </aside>
      <div className="workspace-content">
        <header className="workspace-topbar">
          <span className="workspace-location">Workspace <span aria-hidden="true">/</span> <strong>{current.label}</strong></span>
          <button type="button" className="btn" onClick={handleSignOut}>Sign out</button>
        </header>
        <main>
          {authError && <p className="error" role="alert">{authError}</p>}
          {children}
        </main>
      </div>
    </div>
  );
}
