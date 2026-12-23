import React, { useState, useEffect, useRef, useCallback, memo, useContext } from 'react';
import axios from 'axios';
import { AnimatePresence, motion } from 'framer-motion';
import {
    Terminal, Mic, Activity, Shield, Command, Zap, ArrowRight, Eye, Wifi, 
    Video, VideoOff, LayoutDashboard, Users, BookOpen, Share2, Phone,
    Cpu, Database, Layers, Hash, Radar, ChevronRight, Maximize2, Disc, Power, MicOff
} from 'lucide-react';

import AssistantOrb from '../components/AssistantOrb';
import { useAssistantState } from '../hooks/useAssistantState';
import useWebSocket from '../hooks/useWebSocket';
import useVoiceStatus from '../hooks/useVoiceStatus';
import useVision from '../hooks/useVision';
import useComputerControl from '../hooks/useComputerControl';
import useMemory from '../hooks/useMemory';
import { PerformanceContext } from '../state/PerformanceContext';
import MaxMainLayout from '../layouts/MaxMainLayout';

// --- CONSTANTS ---
const getApiBaseUrl = () => {
    const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1';
    return `http://${host === 'localhost' ? '127.0.0.1' : host}:8000`;
};

const API_BASE_URL = getApiBaseUrl();
// Never embed a static bearer token in production builds; native desktop host mediates auth in prod.
const AUTH_TOKEN = import.meta.env.DEV ? (import.meta.env.VITE_MAX_ACCESS_TOKEN || "") : "";
const WS_URL = `${API_BASE_URL.replace('http', 'ws')}/ws`;
const WS_TICKET_URL = `${API_BASE_URL}/ws/ticket`;
const HEALTH_URL = `${API_BASE_URL}/status`;
if (AUTH_TOKEN) {
    axios.defaults.headers.common['Authorization'] = `Bearer ${AUTH_TOKEN}`;
}

// --- SUB-COMPONENTS ---

const TopBar = memo(({ isCameraActive, toggleCamera }) => (
    <div className="flex items-center justify-between w-full h-full px-4">
        {/* Left Actions */}
        <div className="flex items-center gap-6">
             <div className="flex items-center gap-2 text-[#d4af37] font-bold tracking-widest text-sm">
                <LayoutDashboard size={18} />
                <span>MAX OS</span>
             </div>
             <div className="h-4 w-px bg-white/10 mx-2" />
             <div className="flex items-center gap-6">
                <button className="text-white/40 hover:text-white text-[10px] tracking-widest font-bold uppercase transition-colors">DASHBOARD</button>
                <button className="text-white/40 hover:text-white text-[10px] tracking-widest font-bold uppercase transition-colors">CONTACTS</button>
                <button className="text-white/40 hover:text-white text-[10px] tracking-widest font-bold uppercase transition-colors">METRICS</button>
                <button className="text-white/40 hover:text-white text-[10px] tracking-widest font-bold uppercase transition-colors">CONNECT</button>
                <button className="text-white/40 hover:text-white text-[10px] tracking-widest font-bold uppercase transition-colors">PHONE</button>
             </div>
        </div>

        {/* Right Status */}
        <div className="flex items-center gap-6">
            <div className="flex items-center gap-2">
                <Wifi size={12} className="text-emerald-500" />
                <span className="text-[9px] uppercase text-white/30 font-mono">NETWORK</span>
            </div>
            <div className="flex items-center gap-2">
                <div className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
                <span className="text-[10px] uppercase text-white/40 font-mono tracking-wider">LISTENING</span>
            </div>
            <div className="h-4 w-px bg-white/10" />
            <div className="flex items-center gap-4">
                <div className="flex items-center gap-2">
                    <Shield size={12} className="text-[#d4af37]" />
                    <span className="text-[9px] uppercase text-white/30 font-mono">SYSTEM READY</span>
                </div>
                <div className="flex items-center gap-2">
                    <span className="text-[9px] uppercase text-white/30 font-mono">HISTORY</span>
                </div>
            </div>
        </div>
    </div>
));

const PanelHeader = ({ icon: Icon, title, rightText }) => (
    <div className="flex items-center justify-between mb-4 pb-2 border-b border-white/5">
        <div className="flex items-center gap-2">
            {Icon && <Icon size={14} className="text-[#d4af37]" />}
            <span className="text-[10px] font-black tracking-[0.2em] text-white/80 uppercase">{title}</span>
        </div>
        {rightText && <span className="text-[9px] font-mono text-white/30">{rightText}</span>}
    </div>
);

const CameraFeed = memo(({ videoRef, isActive }) => (
    <div className="flex flex-col h-[240px] mb-6">
        <PanelHeader icon={Eye} title="VISUAL INPUT" rightText={isActive ? "LIVE" : "OFFLINE"} />
        <div className="flex-1 relative bg-black rounded-lg overflow-hidden border border-white/10">
            {isActive ? (
                 <video ref={videoRef} autoPlay playsInline muted className="w-full h-full object-cover" />
            ) : (
                 <div className="absolute inset-0 flex flex-col items-center justify-center text-white/10 gap-2">
                     <VideoOff size={24} />
                     <span className="text-[9px] font-mono tracking-widest">SIGNAL_LOST</span>
                 </div>
            )}
            <div className="absolute top-2 left-2 flex gap-1">
                <div className="w-1 h-1 bg-red-500 rounded-full animate-pulse" />
                <span className="text-[6px] font-mono text-white/40 tracking-widest uppercase">REC_00:00:00</span>
            </div>
            {/* Target overlay */}
            <div className="absolute inset-0 pointer-events-none opacity-20">
                <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-12 h-12 border border-white/50 rounded-full" />
                <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-1 h-1 bg-white/50" />
            </div>
        </div>
    </div>
));

const SystemMetrics = memo(() => {
    const { telemetry } = useContext(PerformanceContext);
    return (
        <div className="flex flex-col mb-6">
            
            <PanelHeader icon={Activity} title="SYSTEM METRICS" rightText="v4.0.2" />
            <div className="grid grid-cols-2 gap-4">
                <div className="p-3 bg-white/[0.02] rounded-lg border border-white/5">
                    <div className="flex justify-between items-end mb-2">
                        <span className="text-[9px] text-white/40 font-bold tracking-wider">CPU LOAD</span>
                        <span className="text-xl font-mono text-[#d4af37]">{telemetry.cpu}%</span>
                    </div>
                    <div className="h-1 bg-white/5 rounded-full overflow-hidden">
                        <motion.div animate={{ width: `${telemetry.cpu}%` }} className="h-full bg-[#d4af37]" transition={{ duration: 0.5 }} />
                    </div>
                </div>
                <div className="p-3 bg-white/[0.02] rounded-lg border border-white/5">
                    <div className="flex justify-between items-end mb-2">
                        <span className="text-[9px] text-white/40 font-bold tracking-wider">RAM USAGE</span>
                        <span className="text-xl font-mono text-purple-400">{telemetry.ram}%</span>
                    </div>
                    <div className="h-1 bg-white/5 rounded-full overflow-hidden">
                        <motion.div animate={{ width: `${telemetry.ram}%` }} className="h-full bg-purple-500" transition={{ duration: 0.5 }} />
                    </div>
                </div>
            </div>
        </div>
    );
});

const TopProcesses = memo(() => (
    <div className="flex flex-col flex-1">
        <PanelHeader icon={Layers} title="TOP PROCESSES" />
        <div className="flex-1 overflow-hidden">
            <div className="flex flex-col gap-px bg-white/5 rounded-lg overflow-hidden border border-white/5">
                {[
                    { name: "MAX_CORE_KERNEL", cpu: "12.4%", status: "RUNNING" },
                    { name: "VISION_ENGINE_V2", cpu: "08.1%", status: "STANDBY" },
                    { name: "NEURAL_LINK_SVC", cpu: "04.2%", status: "ACTIVE" },
                    { name: "AUDIO_PROCESSOR", cpu: "02.1%", status: "IDLE" },
                ].map((p, i) => (
                    <div key={i} className="flex items-center justify-between p-3 bg-black/20 hover:bg-white/5 transition-colors">
                        <span className="text-[10px] font-mono text-white/60 tracking-wider truncate max-w-[120px]">{p.name}</span>
                        <div className="flex items-center gap-4">
                            <span className="text-[9px] font-mono text-white/30">{p.cpu}</span>
                            <span className={`text-[8px] font-bold tracking-widest w-12 text-right ${p.status === 'ACTIVE' ? 'text-[#d4af37]' : p.status === 'RUNNING' ? 'text-emerald-500' : 'text-white/20'}`}>
                                {p.status}
                            </span>
                        </div>
                    </div>
                ))}
            </div>
        </div>
    </div>
));

const Transcript = memo(({ messages, scrollRef, inputText, setInputText, executeCommand }) => (
    <div className="flex flex-col h-full">
        <PanelHeader icon={Terminal} title="TRANSCRIPT" rightText="LOG_ACTIVE" />
        
        {/* Messages Area */}
        <div className="flex-1 overflow-y-auto custom-scrollbar pr-2 space-y-4 min-h-0 mb-4" ref={scrollRef}>
            {messages.length === 0 && (
                <div className="h-full flex flex-col items-center justify-center text-white/5 gap-2">
                    <Radar size={48} strokeWidth={1} />
                    <span className="text-[10px] tracking-[0.2em] uppercase">No Recent Activity</span>
                </div>
            )}
            {messages.map((msg) => (
                <div 
                    key={msg.id}
                    className={`flex flex-col gap-1 ${msg.sender === 'user' ? 'items-end' : 'items-start'}`}
                >
                    <div className={`p-3 rounded-xl max-w-[90%] text-sm leading-relaxed ${
                        msg.sender === 'user' 
                            ? 'bg-white/10 text-white rounded-br-none border border-white/5' 
                            : 'bg-[#d4af37]/10 text-[#d4af37] rounded-bl-none border border-[#d4af37]/20'
                    }`}>
                        {msg.text}
                    </div>
                    <span className="text-[8px] font-mono text-white/20 uppercase tracking-wider px-1">
                        {msg.timestamp} • {msg.sender === 'user' ? 'CMD' : 'REQ'}
                    </span>
                </div>
            ))}
        </div>

        {/* Input Area */}
        <div className="mt-auto">
            <div className="relative group">
                <input 
                    type="text" 
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && executeCommand(inputText)}
                    placeholder="Enter system command..."
                    className="w-full bg-black border border-white/10 rounded-xl px-4 py-3 text-xs text-white placeholder-white/20 focus:outline-none focus:border-[#d4af37]/50 transition-colors"
                />
                <div className="absolute right-2 top-1/2 -translate-y-1/2 px-2 py-1 bg-white/5 rounded text-[8px] font-mono text-white/30 border border-white/5">
                    RETURN
                </div>
            </div>
        </div>
    </div>
));

const CenterControls = memo(({ onStart, onMicToggle, onCamToggle, isMicActive, isCamActive }) => (
    <div className="flex items-center justify-center gap-6 w-full pt-1">
        <button 
            onClick={onCamToggle}
            className={`p-4 rounded-full border transition-colors duration-300 ${
                isCamActive 
                    ? 'bg-[#d4af37]/10 border-[#d4af37]/50 text-[#d4af37]' 
                    : 'bg-white/5 border-white/10 text-white/20 hover:text-white/40'
            }`}
        >
            {isCamActive ? <Video size={18} /> : <VideoOff size={18} />}
        </button>

        <button 
            onClick={onStart}
            className="group relative px-10 py-3 bg-red-600/10 border border-red-600/30 rounded-full hover:bg-red-600/20 transition-all active:scale-95"
        >
            <div className="flex items-center gap-3">
                <Power size={18} className="text-red-500" />
                <span className="text-xs font-black tracking-[0.2em] text-red-500 uppercase">END SESSION</span>
            </div>
        </button>

        <button 
            onClick={onMicToggle}
            className={`p-4 rounded-full border transition-colors duration-300 ${
                isMicActive 
                    ? 'bg-red-500 text-white border-red-500 animate-pulse' 
                    : 'bg-white/5 border-white/10 text-white/20 hover:text-white/40'
            }`}
        >
            {isMicActive ? <Mic size={18} /> : <MicOff size={18} />}
        </button>
    </div>
));

const Home = () => {
    const { state, updateKernelState } = useAssistantState();
    const { voiceState, applyWsVoiceState, startVoice, toggleMute, stopVoice, interruptVoice } = useVoiceStatus(API_BASE_URL);
    const {
        previewUrl, loading: visionLoading, result: visionResult, error: visionError,
        selectFile, clearSelection, analyzeImage, captureScreenshot,
    } = useVision(API_BASE_URL);
    const { controlState, approvePending, cancelControl } = useComputerControl(API_BASE_URL);
    const {
        memoryStatus, memories, query: memoryQuery, setQuery: setMemoryQuery,
        loading: memoryLoading, error: memoryError, clearToken: memoryClearToken,
        refreshMemory, updateMemory, deleteMemory, toggleMemory, requestClearAll, cancelClearAll,
    } = useMemory(API_BASE_URL);
    const [showMemory, setShowMemory] = useState(false);
    const [editingMemoryId, setEditingMemoryId] = useState(null);
    const [editingMemoryText, setEditingMemoryText] = useState('');
    const [confirmDeleteId, setConfirmDeleteId] = useState(null);
    const { updateTelemetry, updateAudioLevel, audioLevel } = useContext(PerformanceContext);
    const [messages, setMessages] = useState([]);
    const [inputText, setInputText] = useState("");
    const [isRecording, setIsRecording] = useState(false);
    const [isCameraActive, setIsCameraActive] = useState(false);
    const [cameraStream, setCameraStream] = useState(null);
    const [isBooting, setIsBooting] = useState(true);
    
    // Refs
    const msgIdCounter = useRef(0);
    const lastSeqId = useRef(0);
    const streamBuffer = useRef({});
    const streamRaf = useRef(null);
    const videoRef = useRef(null);
    const scrollRef = useRef(null);

    const getUniqueId = useCallback(() => {
        msgIdCounter.current += 1;
        return `msg-${Date.now()}-${msgIdCounter.current}`;
    }, []);

    // --- STREAM BATCHER ---
    const flushStreamBuffer = useCallback(() => {
        const snapshots = { ...streamBuffer.current };
        streamBuffer.current = {}; 
        setMessages(prev => {
            let next = [...prev];
            Object.entries(snapshots).forEach(([resId, chunk]) => {
                const lastIdx = next.findLastIndex(m => m.reqId === resId || (m.sender === 'assistant' && !m.isFinal));
                if (lastIdx !== -1) {
                    const last = next[lastIdx];
                    next[lastIdx] = { ...last, reqId: resId, text: (last.text || "") + chunk };
                } else {
                    next.push({ id: `stream-${resId}`, reqId: resId, text: chunk, sender: 'assistant', timestamp: new Date().toLocaleTimeString(), isFinal: false });
                }
            });
            return next;
        });
        streamRaf.current = null;
    }, []);

    const bufferStreamChunk = useCallback((resId, chunk) => {
        streamBuffer.current[resId] = (streamBuffer.current[resId] || "") + chunk;
        if (!streamRaf.current) streamRaf.current = requestAnimationFrame(flushStreamBuffer);
    }, [flushStreamBuffer]);

    // --- EFFECTS ---
    useEffect(() => {
        if (scrollRef.current) scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
    }, [messages]);

    useEffect(() => {
        if (isCameraActive && videoRef.current && cameraStream) videoRef.current.srcObject = cameraStream;
    }, [isCameraActive, cameraStream]);

    useEffect(() => {
        const timer = setTimeout(() => setIsBooting(false), 3000);
        return () => { clearTimeout(timer); if (streamRaf.current) cancelAnimationFrame(streamRaf.current); };
    }, []);

    // --- ACTIONS ---
    const executeCommand = useCallback(async (text) => {
        if (!text.trim()) return;
        const timestamp = new Date().toLocaleTimeString();
        setMessages(prev => [...prev, { id: getUniqueId(), text, sender: 'user', timestamp }]);
        setInputText("");
        try { await axios.post(`${API_BASE_URL}/input`, { text }); }
        catch (err) {
            const status = err?.response?.status;
            const msg = (status === 401 || status === 403)
                ? "Authentication required (set VITE_MAX_ACCESS_TOKEN in frontend/.env.local)."
                : "Connection Fault.";
            setMessages(prev => [...prev, { id: getUniqueId(), text: msg, sender: 'assistant', isError: true }]);
        }
    }, [getUniqueId]);

    const handleWsMessage = useCallback((data) => {
        const { type, payload, seq_id } = data;
        if (seq_id && seq_id <= lastSeqId.current) return;
        if (seq_id) lastSeqId.current = seq_id;
        const resId = data.request_id || payload?.request_id;
        
        switch (type) {
            case 'SYSTEM_STATE': updateKernelState(payload.status); break;
            case 'VOICE_STATE': applyWsVoiceState(payload); break;
            case 'TELEMETRY_UPDATE': updateTelemetry({ cpu: Math.round(payload.cpu_percent || 0), ram: Math.round(payload.ram_percent || 45), battery: payload.battery }); break;
            case 'RESPONSE_STREAM': bufferStreamChunk(resId, payload.chunk); break;
            case 'AUDIO_LEVEL': updateAudioLevel(payload.level || 0); break;
            case 'INTERACTION_FINAL':
                setMessages(prev => {
                    const targetIdx = prev.findLastIndex(m => m.reqId === resId || (m.sender === 'assistant' && !m.isFinal));
                    if (targetIdx !== -1) {
                        const newMessages = [...prev];
                        newMessages[targetIdx] = { ...newMessages[targetIdx], id: resId, reqId: resId, text: payload.text || newMessages[targetIdx].text, isFinal: true };
                        return newMessages;
                    }
                    return [...prev, { id: resId, reqId: resId, text: payload.text || "", sender: 'assistant', isFinal: true }];
                });
                break;
            case 'UI_CAMERA_CONTROL':
                if (payload.action === 'on' && !isCameraActive) navigator.mediaDevices.getUserMedia({ video: { width: 1920, height: 1080 } }).then(s => { setCameraStream(s); setIsCameraActive(true); }).catch(console.error);
                else if (payload.action === 'off' && isCameraActive) { if (cameraStream) cameraStream.getTracks().forEach(t => t.stop()); setCameraStream(null); setIsCameraActive(false); }
                break;
        }
    }, [updateKernelState, updateTelemetry, updateAudioLevel, bufferStreamChunk, applyWsVoiceState, isCameraActive, cameraStream]);

    const toggleCamera = useCallback(async () => {
        if (isCameraActive) {
            if (cameraStream) cameraStream.getTracks().forEach(t => t.stop());
            setCameraStream(null); setIsCameraActive(false);
        } else {
            try { const stream = await navigator.mediaDevices.getUserMedia({ video: { width: 1920, height: 1080 } }); setCameraStream(stream); setIsCameraActive(true); }
            catch (err) { console.error(err); }
        }
    }, [isCameraActive, cameraStream]);

    const toggleVoice = useCallback(() => {
        if (!isRecording) {
            const SpeechWithPolyfill = window.SpeechRecognition || window.webkitSpeechRecognition;
            if (!SpeechWithPolyfill) return alert("Voice unsupported.");
            const recognition = new SpeechWithPolyfill();
            recognition.onstart = () => setIsRecording(true);
            recognition.onresult = (e) => { executeCommand(e.results[0][0].transcript); };
            recognition.onend = () => setIsRecording(false);
            recognition.start();
        } else { setIsRecording(false); }
    }, [isRecording, executeCommand]);

    useWebSocket(WS_URL, HEALTH_URL, WS_TICKET_URL, handleWsMessage);

    const getOrbState = () => {
        if (isBooting) return 'BOOTING';
        if (isRecording) return 'LISTENING';
        if (state === 'THINKING') return 'THINKING';
        if (state === 'SPEAKING') return 'EXECUTING';
        return 'IDLE';
    };

    // --- RENDER ---
    return (
        <MaxMainLayout
            TopBar={<TopBar isCameraActive={isCameraActive} toggleCamera={toggleCamera} />}
            LeftPanelContent={
                <>
                    <CameraFeed videoRef={videoRef} isActive={isCameraActive} />
                    <SystemMetrics />
                    <TopProcesses />
                </>
            }
            CenterPanelContent={
                <div className="flex flex-col items-center justify-between h-full w-full py-6 px-4 overflow-hidden">
                    <div className="flex items-center gap-2 opacity-50 shrink-0">
                        <Command size={14} className="text-[#d4af37]" />
                        <span className="text-[10px] font-black tracking-[0.4em] text-[#d4af37] uppercase">CORE SYSTEM</span>
                    </div>
                    <div className="flex-1 flex items-center justify-center min-h-0">
                        <AssistantOrb state={getOrbState()} audioLevel={audioLevel} size={340} />
                    </div>
                    <div className="flex flex-col items-center gap-2.5 w-full max-w-xl shrink-0">
                        <div className="flex flex-wrap items-center justify-center gap-2 text-[10px] tracking-widest uppercase">
                            <span className="text-white/60 whitespace-nowrap mr-1">
                                VOICE: {voiceState.available ? voiceState.state : 'UNAVAILABLE'}
                                {voiceState.muted ? ' (MUTED)' : ''}
                            </span>
                            <button
                                onClick={startVoice}
                                aria-label="Start voice listening"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white"
                            >
                                START
                            </button>
                            <button
                                onClick={toggleMute}
                                aria-label="Toggle voice mute"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white"
                            >
                                {voiceState.muted ? 'UNMUTE' : 'MUTE'}
                            </button>
                            <button
                                onClick={interruptVoice}
                                aria-label="Interrupt speech"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white"
                            >
                                INTERRUPT
                            </button>
                            <button
                                onClick={stopVoice}
                                aria-label="Stop voice session"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white"
                            >
                                STOP
                            </button>
                        </div>
                        {voiceState.last_error && (
                            <div className="text-[10px] text-amber-400/90">{voiceState.last_error}</div>
                        )}
                        <div className="flex items-center gap-2 text-[10px] tracking-widest uppercase">
                            <label className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white cursor-pointer">
                                IMAGE
                                <input
                                    type="file"
                                    accept="image/jpeg,image/png,image/webp"
                                    className="hidden"
                                    onChange={(e) => selectFile(e.target.files?.[0] || null)}
                                />
                            </label>
                            <button
                                onClick={() => analyzeImage(inputText || 'Describe what you see.')}
                                disabled={visionLoading || !previewUrl}
                                aria-label="Analyze selected image"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white disabled:opacity-30"
                            >
                                {visionLoading ? 'ANALYZING' : 'ANALYZE'}
                            </button>
                            {previewUrl && (
                                <button
                                    onClick={clearSelection}
                                    aria-label="Clear selected image"
                                    className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white"
                                >
                                    CLEAR
                                </button>
                            )}
                            <button
                                onClick={captureScreenshot}
                                disabled={visionLoading}
                                aria-label="Capture screenshot"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white disabled:opacity-30"
                            >
                                SCREENSHOT
                            </button>
                        </div>
                        {previewUrl && (
                            <img src={previewUrl} alt="Selected visual input" className="h-12 rounded border border-white/15 object-cover" />
                        )}
                        {visionError && (
                            <div className="text-[10px] text-amber-400/90 max-w-xs text-center">{visionError}</div>
                        )}
                        {visionResult && (visionResult.ocr_text || visionResult.description) && (
                            <div className="text-[10px] text-white/70 max-w-xs truncate">
                                {visionResult.description || `OCR: ${visionResult.ocr_text}`}
                            </div>
                        )}
                        {controlState.state !== 'idle' && (
                            <div className="flex items-center gap-2 text-[10px] tracking-widest uppercase">
                                <span className="px-2 py-1 rounded border border-white/10 text-white/60">
                                    CONTROL: {controlState.state.replace('_', ' ')}
                                </span>
                                {controlState.state === 'awaiting_approval' && (
                                    <button
                                        onClick={approvePending}
                                        aria-label="Approve pending action"
                                        className="px-2 py-1 rounded border border-emerald-500/40 text-emerald-400 hover:bg-emerald-500/10"
                                    >
                                        APPROVE
                                    </button>
                                )}
                                {(controlState.state === 'awaiting_approval' || controlState.state === 'executing' || controlState.state === 'requested') && (
                                    <button
                                        onClick={cancelControl}
                                        aria-label="Cancel computer control action"
                                        className="px-2 py-1 rounded border border-red-500/40 text-red-400 hover:bg-red-500/10"
                                    >
                                        CANCEL
                                    </button>
                                )}
                            </div>
                        )}
                        <div className="flex items-center gap-2 text-[10px] tracking-widest uppercase">
                            <button
                                onClick={() => {
                                    const next = !showMemory;
                                    setShowMemory(next);
                                    if (next) refreshMemory(memoryQuery);
                                }}
                                aria-label="Toggle personal memory panel"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white"
                            >
                                MEMORY ({memoryStatus.count})
                            </button>
                            <button
                                onClick={toggleMemory}
                                aria-label="Toggle memory recording"
                                className="px-2 py-1 rounded border border-white/15 text-white/70 hover:text-white"
                            >
                                {memoryStatus.enabled ? 'ON' : 'OFF'}
                            </button>
                        </div>
                        {showMemory && (
                            <div className="w-72 p-2 rounded border border-white/10 bg-black/60 text-[10px] text-white/80 flex flex-col gap-1.5">
                                <div className="flex items-center gap-1">
                                    <input
                                        value={memoryQuery}
                                        onChange={(e) => setMemoryQuery(e.target.value)}
                                        placeholder="Search memories..."
                                        className="flex-1 bg-white/5 border border-white/10 rounded px-2 py-0.5 text-[10px] text-white outline-none"
                                    />
                                    <button
                                        onClick={() => refreshMemory(memoryQuery)}
                                        className="px-2 py-0.5 rounded border border-white/15 hover:text-white"
                                    >
                                        FIND
                                    </button>
                                </div>
                                {memoryError && <div className="text-amber-400">{memoryError}</div>}
                                <div className="max-h-28 overflow-y-auto flex flex-col gap-1">
                                    {memoryLoading ? (
                                        <div className="text-white/40">Loading memories...</div>
                                    ) : memories.length === 0 ? (
                                        <div className="text-white/40">No matching memories.</div>
                                    ) : (
                                        memories.map((m) => (
                                            <div key={m.id} className="flex flex-col gap-1 bg-white/5 rounded px-2 py-1">
                                                {editingMemoryId === m.id ? (
                                                    <div className="flex items-center gap-1">
                                                        <input
                                                            value={editingMemoryText}
                                                            onChange={(e) => setEditingMemoryText(e.target.value)}
                                                            aria-label="Edit memory content"
                                                            className="flex-1 bg-black/50 border border-white/20 rounded px-1.5 py-0.5 text-[10px] text-white outline-none"
                                                        />
                                                        <button
                                                            onClick={async () => {
                                                                const ok = await updateMemory(m.id, editingMemoryText);
                                                                if (ok) {
                                                                    setEditingMemoryId(null);
                                                                    setEditingMemoryText('');
                                                                }
                                                            }}
                                                            className="text-emerald-400 hover:text-emerald-300"
                                                        >
                                                            SAVE
                                                        </button>
                                                        <button
                                                            onClick={() => {
                                                                setEditingMemoryId(null);
                                                                setEditingMemoryText('');
                                                            }}
                                                            className="text-white/50 hover:text-white"
                                                        >
                                                            NO
                                                        </button>
                                                    </div>
                                                ) : (
                                                    <div className="flex items-center justify-between gap-2">
                                                        <span className="truncate">{m.content}</span>
                                                        <div className="flex items-center gap-1.5 shrink-0">
                                                            <button
                                                                onClick={() => {
                                                                    setEditingMemoryId(m.id);
                                                                    setEditingMemoryText(m.content);
                                                                    setConfirmDeleteId(null);
                                                                }}
                                                                aria-label={`Edit memory ${m.id}`}
                                                                className="text-white/60 hover:text-white"
                                                            >
                                                                EDIT
                                                            </button>
                                                            {confirmDeleteId === m.id ? (
                                                                <>
                                                                    <button
                                                                        onClick={() => {
                                                                            setConfirmDeleteId(null);
                                                                            deleteMemory(m.id);
                                                                        }}
                                                                        aria-label={`Confirm delete memory ${m.id}`}
                                                                        className="text-red-400 hover:text-red-300"
                                                                    >
                                                                        YES
                                                                    </button>
                                                                    <button
                                                                        onClick={() => setConfirmDeleteId(null)}
                                                                        className="text-white/50 hover:text-white"
                                                                    >
                                                                        NO
                                                                    </button>
                                                                </>
                                                            ) : (
                                                                <button
                                                                    onClick={() => setConfirmDeleteId(m.id)}
                                                                    aria-label={`Delete memory ${m.id}`}
                                                                    className="text-red-400/80 hover:text-red-300"
                                                                >
                                                                    DEL
                                                                </button>
                                                            )}
                                                        </div>
                                                    </div>
                                                )}
                                            </div>
                                        ))
                                    )}
                                </div>
                                <div className="flex items-center justify-between pt-1 border-t border-white/10">
                                    <span className="text-white/40">{memoryStatus.encrypted ? 'AES' : 'LOCKED'} / {memoryStatus.key_source}</span>
                                    <div className="flex gap-1">
                                        {memoryClearToken && (
                                            <button onClick={cancelClearAll} className="px-1.5 py-0.5 rounded border border-white/20 text-white/60">NO</button>
                                        )}
                                        <button
                                            onClick={requestClearAll}
                                            className="px-1.5 py-0.5 rounded border border-red-500/40 text-red-400"
                                        >
                                            {memoryClearToken ? 'CONFIRM CLEAR' : 'CLEAR ALL'}
                                        </button>
                                    </div>
                                </div>
                            </div>
                        )}
                        <CenterControls 
                            onStart={() => window.location.reload()} 
                            onMicToggle={toggleVoice}
                            onCamToggle={toggleCamera}
                            isMicActive={isRecording}
                            isCamActive={isCameraActive}
                        />
                    </div>
                </div>
            }
            RightPanelContent={
                <Transcript 
                    messages={messages} 
                    scrollRef={scrollRef} 
                    inputText={inputText}
                    setInputText={setInputText}
                    executeCommand={executeCommand}
                />
            }
        />
    );
};

export default Home;
