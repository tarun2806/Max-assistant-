import React, { useMemo } from 'react';
import { Shield, Activity, Globe, Cpu, Settings, Bell, Video, VideoOff } from 'lucide-react';
import './TopBar.css';

const TopBar = ({ activeTab, setActiveTab, systemState, isCameraActive, toggleCamera }) => {
  const getStatus = () => {
    switch(systemState) {
      case 'ERROR': return { label: 'CRITICAL', color: 'var(--status-error)' };
      case 'THINKING': return { label: 'COGNITION', color: 'var(--status-active)' };
      default: return { label: 'SYNCHRONIZED', color: 'var(--status-ready)' };
    }
  };

  const status = getStatus();
  const time = useMemo(() => new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }), []);

  return (
    <nav className="luxe-nav">
      <div className="nav-section left">
        <div className="brand-group">
          <div className="brand-orb">
            <Shield size={16} fill="currentColor" />
          </div>
          <div className="brand-details">
            <h1 className="brand-title">MAX <span className="version">AETHER</span></h1>
            <p className="node-address">INTEL_NODE_72 // SECURE_LINK</p>
          </div>
        </div>
        
        <div className="system-health">
          <div className="health-dot" style={{ backgroundColor: status.color }} />
          <span className="health-label">{status.label}</span>
        </div>
      </div>

      <div className="nav-section center">
        <div className="luxe-tabs">
          {['DASHBOARD', 'NETWORK', 'NEURAL', 'ARCHIVE'].map(tab => (
            <button 
              key={tab}
              className={`luxe-tab ${activeTab === tab ? 'active' : ''}`}
              onClick={() => setActiveTab(tab)}
            >
              {tab}
              {activeTab === tab && <div className="tab-glow" />}
            </button>
          ))}
        </div>
      </div>

      <div className="nav-section right">
        <div className="utility-bar">
          {/* Camera Toggle */}
          <button 
            className={`util-btn camera-toggle ${isCameraActive ? 'active' : ''}`}
            onClick={toggleCamera}
            title={isCameraActive ? 'Turn off camera' : 'Turn on camera'}
          >
            {isCameraActive ? <Video size={16} /> : <VideoOff size={16} />}
            <span className="camera-label">{isCameraActive ? 'CAM ON' : 'CAM OFF'}</span>
          </button>
          <button className="util-btn"><Bell size={16} /></button>
          <button className="util-btn"><Settings size={16} /></button>
        </div>
        
        <div className="luxe-clock">
          <Globe size={12} className="meta-icon" />
          <span className="time-val">{time}</span>
        </div>
      </div>
    </nav>
  );
};

export default TopBar;
