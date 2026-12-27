import React from 'react';
import './MaxMainLayout.css';

export default function MaxMainLayout({
  TopBar,
  SidebarContent,
  MainContent,
  InspectorContent,
  showInspector = true,
}) {
  return (
    <div className={`max-shell ${showInspector ? '' : 'no-inspector'}`}>
      <header className="max-topbar">{TopBar}</header>
      <aside className="max-sidebar custom-scrollbar">{SidebarContent}</aside>
      <main className="max-main">{MainContent}</main>
      {showInspector && (
        <aside className="max-inspector custom-scrollbar">{InspectorContent}</aside>
      )}
    </div>
  );
}
