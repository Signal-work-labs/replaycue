import type { ReactNode } from "react";

// The signed-out shell is also rendered at build time. Only public content is
// passed to it there; the live app continues to resolve authentication itself.
export function PublicShell({ brand, version, children }: {
  brand: ReactNode;
  version?: string;
  children: ReactNode;
}) {
  return (
    <>
      <header className="site-header">
        {brand}
        <span className="spacer" />
        {version && <span className="meta">{version}</span>}
      </header>
      <main>{children}</main>
    </>
  );
}
