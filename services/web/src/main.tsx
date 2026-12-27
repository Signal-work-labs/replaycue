import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles/global.css";
import "./styles/stitch.css";
import "./styles/landing.css";

// Native section links in the pre-rendered landing also work without JS. If
// one was followed before the app loaded, preserve the scroll destination
// rather than interpreting that fragment as a private HashRouter route.
const initialSection = ["#features", "#self-hosted"].includes(window.location.hash)
  ? window.location.hash.slice(1)
  : undefined;
if (initialSection) {
  window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
}

function ClientApp() {
  useEffect(() => {
    if (initialSection) document.getElementById(initialSection)?.scrollIntoView({ block: "start" });
  }, []);
  return <App />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ClientApp />
  </StrictMode>,
);
