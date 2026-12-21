import React, { useMemo } from 'react';
import AssistantOrb from '../AssistantOrb';
import { Power, Terminal, Zap } from 'lucide-react';
import './CenterPanel.css';

const CenterPanel = ({ systemState, isListening, audioLevel = 0 }) => {
  const metaData = useMemo(() => [
    { label: 'ENGINE', value: 'MAX_CORE_V4' },
    { label: 'LATENCY', value: '4ms' },
    { label: 'BANDWIDTH', value: '1.2 Gbps' },
  ], []);

  return (
    <div className="luxe-center">
      {/* Background Ambience focused on center */}
      <div className="center-glow-radial" />
      
      <div className="center-header">
        <div className="technical-meta">
          {metaData.map((data, i) => (
            <div key={i} className="meta-block">
              <span className="meta-label">{data.label}</span>
              <span className="meta-val">{data.value}</span>
            </div>
          ))}
        </div>
        <div className="system-power">
          <Zap size={10} className="power-icon" />
          <span>STABLE</span>
        </div>
      </div>

      <div className="orb-stage">
        <div className="orb-platform" />
        <div className="orb-glow-base" />
        <AssistantOrb 
          state={systemState} 
          size={550} 
          audioLevel={audioLevel} 
        />
      </div>

      <div className="center-footer">
        <div className={`status-readout ${isListening ? 'active-listening' : ''}`}>
          <Terminal size={14} className="cli-icon" />
          <span className="status-text">{isListening ? 'Neural Link Active...' : (systemState === 'IDLE' ? 'Awaiting Command...' : 'Processing Request...')}</span>
        </div>
        <div className="pulse-indicator" />
      </div>
    </div>
  );
};

export default CenterPanel;
