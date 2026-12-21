import React, { useState, useRef, useCallback, useContext } from 'react';
import axios from 'axios';
import { AnimatePresence } from 'framer-motion';
import useWebSocket, { WS_STATUS } from '../hooks/useWebSocket';
import { useAssistantState } from '../hooks/useAssistantState';
import { PerformanceContext } from '../state/PerformanceContext';

import '../styles/tactical-theme.css';
import './TacticalHome.css';

// Import tactical components
import TopBar from '../components/tactical/TopBar';
import LeftPanel from '../components/tactical/LeftPanel';
import CenterPanel from '../components/tactical/CenterPanel';
import RightPanel from '../components/tactical/RightPanel';
import BottomBar from '../components/tactical/BottomBar';

// Constants from original Home.jsx
// Constants with dynamic host detection
const getApiBaseUrl = () => {
  const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1';
  // Force 127.0.0.1 for local dev to avoid IPv6 issues on Mac
  return `http://${host === 'localhost' ? '127.0.0.1' : host}:8000`;
};

const API_BASE_URL = getApiBaseUrl();
const AUTH_TOKEN = import.meta.env.VITE_MAX_ACCESS_TOKEN || "";
const WS_URL = `${API_BASE_URL.replace('http', 'ws')}/ws`;
const HEALTH_URL = `${API_BASE_URL}/status`;
if (AUTH_TOKEN) {
    axios.defaults.headers.common['Authorization'] = `Bearer ${AUTH_TOKEN}`;
}

const TacticalHome = () => {
  const { state, updateKernelState } = useAssistantState();
  const { telemetry, updateTelemetry, updateAudioLevel, audioLevel } = useContext(PerformanceContext);
  
  const [messages, setMessages] = useState([]);
  const [activeTab, setActiveTab] = useState('DASHBOARD');
  const [isRecording, setIsRecording] = useState(false);
  const [isCameraActive, setIsCameraActive] = useState(false); // Camera state
  
  // Logic from Home.jsx
  const msgIdCounter = useRef(0);
  const lastSeqId = useRef(0);
  const streamBuffer = useRef({});
  const streamRaf = useRef(null);
  const leftPanelRef = useRef(null);

  const getUniqueId = useCallback(() => {
    msgIdCounter.current += 1;
    return `msg-${Date.now()}-${msgIdCounter.current}`;
  }, []);

  const flushStreamBuffer = useCallback(() => {
    const snapshots = { ...streamBuffer.current };
    streamBuffer.current = {};

    setMessages(prev => {
      let next = [...prev];
      Object.entries(snapshots).forEach(([resId, chunk]) => {
        const lastIdx = next.findLastIndex(m => m.reqId === resId || (m.role === 'assistant' && !m.isFinal));
        if (lastIdx !== -1) {
          const last = next[lastIdx];
          next[lastIdx] = { ...last, reqId: resId, content: (last.content || "") + chunk };
        } else {
          next.push({ 
            id: `stream-${resId}`, 
            reqId: resId, 
            content: chunk, 
            role: 'assistant', 
            timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }), 
            isFinal: false 
          });
        }
      });
      return next;
    });
    streamRaf.current = null;
  }, []);

  const bufferStreamChunk = useCallback((resId, chunk) => {
    streamBuffer.current[resId] = (streamBuffer.current[resId] || "") + chunk;
    if (!streamRaf.current) {
      streamRaf.current = requestAnimationFrame(flushStreamBuffer);
    }
  }, [flushStreamBuffer]);

  const handleWsMessage = useCallback((data) => {
    const { type, payload, seq_id } = data;
    if (seq_id && seq_id <= lastSeqId.current) return;
    if (seq_id) lastSeqId.current = seq_id;

    const resId = data.request_id || payload?.request_id || payload?.response_id;
    
    switch (type) {
      case 'SYSTEM_STATE': updateKernelState(payload.status); break;
      case 'TELEMETRY_UPDATE': 
        updateTelemetry({ 
          cpu: Math.round(payload.cpu_percent || 0), 
          ram: Math.round(payload.ram_percent || 45), 
          battery: payload.battery 
        }); 
        break;
      case 'RESPONSE_STREAM':
        bufferStreamChunk(resId, payload.chunk);
        break;
      case 'AUDIO_LEVEL':
        updateAudioLevel(payload.level || 0);
        break;
      case 'INTERACTION_FINAL':
        setMessages(prev => {
          const targetIdx = prev.findLastIndex(m => m.reqId === resId || (m.role === 'assistant' && !m.isFinal));
          if (targetIdx !== -1) {
            const newMessages = [...prev];
            newMessages[targetIdx] = { 
              ...newMessages[targetIdx], 
              id: resId || newMessages[targetIdx].id, 
              reqId: resId, 
              content: payload.text || newMessages[targetIdx].content, 
              isFinal: true 
            };
            return newMessages;
          }
          return [...prev, { 
            id: resId || `final-${Date.now()}`, 
            reqId: resId, 
            content: payload.text || "", 
            role: 'assistant', 
            timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }), 
            isFinal: true 
          }];
        });
        break;
      case 'VISION_CAPTURE_REQUEST': {
        const image = leftPanelRef.current?.captureFrame();
        if (image) {
            axios.post(`${API_BASE_URL}/vision`, { 
                image, 
                text: payload.text, 
                request_id: payload.request_id 
            }).catch(e => console.error("Vision Upload Failed", e));
        }
        break;
      }
    }
  }, [updateKernelState, updateTelemetry, updateAudioLevel, bufferStreamChunk]);

  useWebSocket(WS_URL, HEALTH_URL, handleWsMessage);

  const executeCommand = useCallback(async (text) => {
    if (!text.trim()) return;
    const timestamp = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    setMessages(prev => [...prev, { id: getUniqueId(), content: text, role: 'user', timestamp, isFinal: true }]);
    try { await axios.post(`${API_BASE_URL}/input`, { text }); }
    catch (err) { 
        console.error("Link Failure:", err);
        setMessages(prev => [...prev, { id: getUniqueId(), content: "System connection interrupted, Sir.", role: 'assistant', timestamp, isFinal: true, isError: true }]); 
    }
  }, [getUniqueId]);

  const toggleVoice = useCallback(() => {
    if (!isRecording) {
      const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRecognition) return alert("Speech recognition not supported.");
      const recognition = new SpeechRecognition();
      recognition.onstart = () => setIsRecording(true);
      recognition.onresult = (e) => { executeCommand(e.results[0][0].transcript); };
      recognition.onend = () => setIsRecording(false);
      recognition.start();
    } else { setIsRecording(false); }
  }, [isRecording, executeCommand]);

  const toggleCamera = useCallback(() => {
    setIsCameraActive(prev => !prev);
  }, []);

  return (
    <div className="tactical-home">
      <TopBar 
        activeTab={activeTab} 
        setActiveTab={setActiveTab}
        systemState={state}
        isCameraActive={isCameraActive}
        toggleCamera={toggleCamera}
      />
      
      <div className="tactical-grid">
        <LeftPanel 
          ref={leftPanelRef}
          isCameraActive={isCameraActive}
          metrics={{
            cpu: telemetry.cpu,
            memory: telemetry.ram,
            gpu: Math.round(telemetry.cpu * 0.8), // Simulated GPU
            temp: 42 + Math.floor(telemetry.cpu / 10), // Simulated Temp
            network: 24 // Simulated
          }} 
        />
        
        <CenterPanel 
          systemState={state}
          isListening={isRecording}
          audioLevel={audioLevel}
        />
        
        <RightPanel messages={messages} />
      </div>
      
      <BottomBar 
        isListening={isRecording}
        startListening={toggleVoice}
        stopListening={() => setIsRecording(false)}
        onSendText={executeCommand}
      />
      
      <div className="branding">
        SYSTEM_ID: MAX_OS_4.5_TACTICAL // NODE_72 // SHASTHO PANDIT
      </div>
    </div>
  );
};

export default TacticalHome;
