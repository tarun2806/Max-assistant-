import React from 'react';
import './MaxMainLayout.css';

export default function MaxMainLayout({ 
  TopBar, 
  LeftPanelContent, 
  CenterPanelContent, 
  RightPanelContent 
}) {
  return (
    <div className="max-ui">
      {/* TOP BAR */}
      <div className="top-bar">
        {TopBar}
      </div>

      {/* LEFT PANEL */}
      <div className="left-panel">
        {LeftPanelContent}
      </div>

      {/* CENTER PANEL */}
      <div className="center-panel">
        {CenterPanelContent}
      </div>

      {/* RIGHT PANEL */}
      <div className="right-panel">
        {RightPanelContent}
      </div>
    </div>
  );
}
