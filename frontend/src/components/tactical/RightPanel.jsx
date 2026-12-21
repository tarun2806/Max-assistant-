import React, { useEffect, useRef } from 'react';
import './RightPanel.css';

const RightPanel = ({ messages = [] }) => {
  const scrollRef = useRef(null);

  useEffect(() => {
    const container = scrollRef.current;
    if (container) {
      const isStreaming = messages.some(m => !m.isFinal);
      const isNearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 100;
      
      // Auto-scroll if streaming or if already near bottom on new message
      if (isStreaming || isNearBottom) {
        container.scrollTop = container.scrollHeight;
      }
    }
  }, [messages]);

  return (
    <div className="tactical-panel right-panel">
      <div className="tactical-panel-header">
        <div className="header-left">
          <span className="icon">📋</span>
          <span>Transcript</span>
        </div>
        <div className="header-right">
          <span className="live-tag">Live</span>
        </div>
      </div>
      
      <div className="transcript-container" ref={scrollRef}>
        {messages.length === 0 ? (
          <div className="empty-transcript">
            <div className="listening-pulse" />
            <p>AWAITING_NEURAL_SIGNALS // SYSTEM_READY...</p>
          </div>
        ) : (
          messages.map((msg, index) => {
            const isLast = index === messages.length - 1;
            return (
              <div 
                key={index} 
                className={`transcript-entry ${msg.role === 'user' ? 'user' : 'assistant'} ${!isLast ? 'old' : ''}`}
              >
                <div className="entry-header">
                  <span className="entry-role">{msg.role === 'user' ? 'USER_ID' : 'MAX_ID'}</span>
                  {msg.timestamp && <span className="entry-time">{msg.timestamp}</span>}
                </div>
                <div className="entry-content">
                  {msg.content}
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};

export default RightPanel;
