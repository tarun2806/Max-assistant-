import React, { useState } from 'react';
import { Mic, MicOff, Square, Send, Terminal } from 'lucide-react';
import './BottomBar.css';

const BottomBar = ({ isListening, startListening, stopListening, onSendText }) => {
  const [inputText, setInputText] = useState('');
  const nodeId = "FX-729B";

  const handleSubmit = (e) => {
    e.preventDefault();
    if (inputText.trim()) {
      if (onSendText) onSendText(inputText);
      setInputText('');
    }
  };

  return (
    <div className="bottom-bar-container">
      <div className="bottom-bar glass-shelf">
        <div className="controls-left">
          <div className="terminal-tag">
            <Terminal size={14} className="cyan-glow" />
            <span className="mono-tag">NEURAL_SHELL_V4</span>
          </div>
        </div>

        <div className="input-field-wrapper">
          <form onSubmit={handleSubmit} className="input-form">
            <input 
              type="text" 
              placeholder="COMMAND_AWAITING_INPUT..." 
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              className="high-level-input"
            />
            <div className="input-metadata">
              <span className="meta-cyan">SSL_SECURE</span>
              <span className="divider">/</span>
              <span className="meta-violet">VIOLET_PROTOCOL</span>
            </div>
            <button type="submit" className="send-action">
              <Send size={18} />
            </button>
          </form>
        </div>

        <div className="controls-right">
          <div className="node-info">
            <span className="node-label">NODE</span>
            <span className="node-id">{nodeId}</span>
          </div>

          <div className="btn-group">
            <button 
              className={`action-btn mic-action ${isListening ? 'active' : ''}`}
              onClick={isListening ? stopListening : startListening}
            >
              {isListening ? <Mic size={20} /> : <MicOff size={20} />}
            </button>
            
            <button className="action-btn end-action">
              <Square size={14} fill="currentColor" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default BottomBar;
