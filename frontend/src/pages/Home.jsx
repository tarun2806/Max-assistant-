import React, { useState, useEffect, useRef, useCallback, memo, useContext } from 'react';
import axios from 'axios';
import { AnimatePresence, motion } from 'framer-motion';
import {
    Terminal, Mic, Activity, Shield, Command, Zap, ArrowRight, Eye, Wifi,
    Video, VideoOff, LayoutDashboard, Users, BookOpen, Share2, Phone,
    Cpu, Database, Layers, Hash, Radar, ChevronRight, Maximize2, Disc, Power, MicOff,
    Image as ImageIcon, Camera, X, Square, VolumeX, Volume2
} from 'lucide-react';

import AssistantOrb from '../components/AssistantOrb';
import { useAssistantState } from '../hooks/useAssistantState';
import useWebSocket from '../hooks/useWebSocket';
import useVoiceStatus from '../hooks/useVoiceStatus';
import useVision from '../hooks/useVision';
import useComputerControl from '../hooks/useComputerControl';
import useMemory from '../hooks/useMemory';
import useTasks from '../hooks/useTasks';
import useSystemIntel from '../hooks/useSystemIntel';
import useProactive from '../hooks/useProactive';
import OnboardingModal from '../components/OnboardingModal';
import { PerformanceContext } from '../state/PerformanceContext';
import MaxMainLayout from '../layouts/MaxMainLayout';

// --- CONSTANTS ---
const getApiBaseUrl = () => {
    // In production native host builds, API calls go same-origin via /api so the
    // Swift/loopback host injects the ephemeral token server-side (never in JS).
    if (!import.meta.env.DEV) {
        return '/api';
    }
    const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1';
    return `http://${host === 'localhost' ? '127.0.0.1' : host}:8000`;
};

const getWsBaseUrl = () => {
    if (!import.meta.env.DEV && typeof window !== 'undefined') {
        const host = window.location.hostname === 'localhost' ? '127.0.0.1' : window.location.hostname;
        const attrPort = typeof document !== 'undefined'
            ? document.documentElement?.getAttribute('data-max-backend-port')
            : null;
        const port = (attrPort && /^\d+$/.test(attrPort)) ? attrPort : '8000';
        return `ws://${host}:${port}/ws`;
    }
    return `${getApiBaseUrl().replace('http', 'ws')}/ws`;
};

const API_BASE_URL = getApiBaseUrl();
// Never embed a static bearer token in production builds; native desktop host mediates auth in prod.
const AUTH_TOKEN = import.meta.env.DEV ? (import.meta.env.VITE_MAX_ACCESS_TOKEN || "") : "";
const WS_URL = getWsBaseUrl();
const WS_TICKET_URL = `${API_BASE_URL}/ws/ticket`;
const HEALTH_URL = `${API_BASE_URL}/status`;
if (AUTH_TOKEN) {
    axios.defaults.headers.common['Authorization'] = `Bearer ${AUTH_TOKEN}`;
}

// --- SUB-COMPONENTS ---

const NAV_SECTIONS = ['HOME', 'TASKS', 'SYSTEM', 'PROACTIVE', 'MEMORY', 'SETTINGS'];
const ONBOARDING_KEY = 'max_onboarding_done_v1';

const TopBar = memo(({ activeSection, onSelectSection, assistantState, voiceLabel }) => {
    const isActiveVoice = voiceLabel === 'LISTENING' || voiceLabel === 'RECORDING';
    const displayStatus = isActiveVoice ? voiceLabel : (assistantState || 'IDLE');
    return (
        <nav aria-label="MAX sections" className="flex items-center justify-between w-full h-full px-4 gap-4 min-w-max">
            {/* Left Actions */}
            <div className="flex items-center gap-4">
                <div className="flex items-center gap-2 text-[#d4af37] font-bold tracking-widest text-sm">
                    <LayoutDashboard size={18} />
                    <span>MAX OS</span>
                </div>
                <div className="h-4 w-px bg-white/10" />
                <div className="flex items-center gap-3">
                    {NAV_SECTIONS.map((sec) => {
                        const active = activeSection === sec;
                        return (
                            <button
                                key={sec}
                                onClick={() => onSelectSection(sec)}
                                aria-current={active ? 'page' : undefined}
                                className={`px-2 py-1 rounded text-[10px] tracking-widest font-bold uppercase transition-colors ${
                                    active
                                        ? 'text-[#d4af37] bg-[#d4af37]/10 border border-[#d4af37]/30'
                                        : 'text-white/45 hover:text-white border border-transparent'
                                }`}
                            >
                                {sec}
                            </button>
                        );
                    })}
                </div>
            </div>

            {/* Right Status (reflects actual live state, never hardcoded) */}
            <div className="flex items-center gap-4">
                <div className="flex items-center gap-1.5">
                    <Wifi size={12} className={assistantState === 'ERROR' ? 'text-amber-500' : 'text-emerald-500'} />
                    <span className="text-[9px] uppercase text-white/35 font-mono">LOCAL_ONLY</span>
                </div>
                <div className="flex items-center gap-1.5">
                    <div className={`w-1.5 h-1.5 rounded-full ${isActiveVoice ? 'bg-emerald-500' : 'bg-white/30'}`} />
                    <span className="text-[10px] uppercase text-white/50 font-mono tracking-wider">{displayStatus}</span>
                </div>
                <div className="h-4 w-px bg-white/10" />
                <div className="flex items-center gap-1.5">
                    <Shield size={12} className={assistantState === 'ERROR' ? 'text-amber-500' : 'text-[#d4af37]'} />
                    <span className="text-[9px] uppercase text-white/40 font-mono">{assistantState === 'ERROR' ? 'CHECK STATUS' : 'APPROVAL_GATED'}</span>
                </div>
            </div>
        </nav>
    );
});

const PanelHeader = ({ icon: Icon, title, rightText }) => (
    <div className="flex items-center justify-between mb-4 pb-2 border-b border-white/5">
        <div className="flex items-center gap-2">
            {Icon && <Icon size={14} className="text-[#d4af37]" />}
            <span className="text-[10px] font-black tracking-[0.2em] text-white/80 uppercase">{title}</span>
        </div>
        {rightText && <span className="text-[9px] font-mono text-white/30">{rightText}</span>}
    </div>
);

const CameraFeed = memo(({ videoRef, isActive, onInspectCamera, inspecting, followMe, onToggleFollow, vlmBadge }) => (
    <div className="flex flex-col h-[240px] mb-6">
        <PanelHeader
            icon={Eye}
            title="VISUAL INPUT"
            rightText={
                isActive ? (
                    <div className="flex items-center gap-1.5">
                        {vlmBadge && (
                            <span className="px-1 py-0.5 rounded bg-white/5 text-[8px] text-white/55 font-mono">
                                {vlmBadge}
                            </span>
                        )}
                        <button
                            onClick={onToggleFollow}
                            title="Opt-in motion-gated Follow Me mode (every 5s when motion detected)"
                            className={`px-1.5 py-0.5 rounded border transition-colors ${
                                followMe
                                    ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-300'
                                    : 'bg-white/5 border-white/10 text-white/55 hover:text-white'
                            }`}
                        >
                            {followMe ? 'FOLLOW ON' : 'FOLLOW'}
                        </button>
                        <button
                            onClick={onInspectCamera}
                            disabled={inspecting}
                            className="px-1.5 py-0.5 rounded bg-[#d4af37]/15 border border-[#d4af37]/40 text-[#d4af37] hover:bg-[#d4af37]/25 disabled:opacity-40 transition-colors"
                        >
                            {inspecting ? 'SCAN...' : 'INSPECT'}
                        </button>
                    </div>
                ) : "OFFLINE"
            }
        />
        <div className="flex-1 relative bg-black rounded-lg overflow-hidden border border-white/10">
            {isActive ? (
                 <video ref={videoRef} autoPlay playsInline muted className="w-full h-full object-cover" />
            ) : (
                 <div className="absolute inset-0 flex flex-col items-center justify-center text-white/10 gap-2">
                     <VideoOff size={24} />
                     <span className="text-[9px] font-mono tracking-widest">SIGNAL_LOST</span>
                 </div>
            )}
            <div className="absolute top-2 left-2 flex items-center gap-1">
                {isActive ? (
                    <>
                        <div className="w-1.5 h-1.5 bg-red-500 rounded-full animate-pulse" />
                        <span className="text-[6px] font-mono text-white/70 tracking-widest uppercase">LIVE</span>
                    </>
                ) : (
                    <span className="text-[6px] font-mono text-white/30 tracking-widest uppercase">STANDBY</span>
                )}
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
            
            <PanelHeader icon={Activity} title="SYSTEM METRICS" rightText="LIVE" />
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

const TopProcesses = memo(({ apps }) => {
    const list = Array.isArray(apps) ? apps.slice(0, 6) : [];
    return (
        <div className="flex flex-col flex-1">
            <PanelHeader icon={Layers} title="RUNNING APPS" rightText={list.length > 0 ? `${apps.length}` : '—'} />
            <div className="flex-1 overflow-y-auto">
                <div className="flex flex-col gap-px bg-white/5 rounded-lg overflow-hidden border border-white/5">
                    {list.length === 0 ? (
                        <div className="p-3 bg-black/20 text-[10px] text-white/40 font-mono">
                            Open SYSTEM to load running macOS apps.
                        </div>
                    ) : (
                        list.map((app) => (
                            <div key={app.pid || app.name} className="flex items-center justify-between p-2.5 bg-black/20 hover:bg-white/5 transition-colors gap-2">
                                <span className="text-[10px] font-mono text-white/75 tracking-wider truncate">{app.name}</span>
                                <span className={`text-[8px] font-bold tracking-widest shrink-0 ${app.is_active ? 'text-[#d4af37]' : 'text-white/35'}`}>
                                    {app.is_active ? 'ACTIVE' : 'RUNNING'}
                                </span>
                            </div>
                        ))
                    )}
                </div>
            </div>
        </div>
    );
});

const Transcript = memo(({ messages, scrollRef, inputText, setInputText, executeCommand, onApproveInline, onCancelInline }) => (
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
                    <div className={`p-3 rounded-xl max-w-[90%] text-sm leading-relaxed break-words [overflow-wrap:anywhere] ${
                        msg.sender === 'user' 
                            ? 'bg-white/10 text-white rounded-br-none border border-white/5' 
                            : 'bg-[#d4af37]/10 text-[#d4af37] rounded-bl-none border border-[#d4af37]/20'
                    }`}>
                        <div>{msg.text}</div>
                        {msg.pendingTask && msg.pendingTask.status === 'awaiting_approval' && msg.pendingTask.approvalToken && (
                            <div className="flex items-center gap-2 mt-2.5 pt-2 border-t border-[#d4af37]/20">
                                <button
                                    onClick={() => onApproveInline(msg.id, msg.pendingTask)}
                                    className="px-3 py-1 rounded bg-emerald-500/20 border border-emerald-400/40 text-emerald-300 text-[10px] font-bold tracking-widest uppercase hover:bg-emerald-500/30 transition-colors"
                                >
                                    Approve
                                </button>
                                <button
                                    onClick={() => onCancelInline(msg.id, msg.pendingTask)}
                                    className="px-3 py-1 rounded bg-red-500/15 border border-red-400/30 text-red-300 text-[10px] font-bold tracking-widest uppercase hover:bg-red-500/25 transition-colors"
                                >
                                    Cancel
                                </button>
                            </div>
                        )}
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

const CenterControls = memo(({
    onStart, onMicToggle, onCamToggle, isMicActive, isCamActive,
    onSelectImage, onScreenshot, visionLoading, hasPreview, onAnalyze, onClearImage,
}) => (
    <div className="flex items-center justify-center gap-2 px-3 py-2 rounded-full bg-white/[0.03] border border-white/10 backdrop-blur-md shadow-2xl">
        <button
            onClick={onCamToggle}
            aria-label={isCamActive ? 'Disable camera' : 'Enable camera'}
            title={isCamActive ? 'Disable camera' : 'Enable camera'}
            className={`p-3 rounded-full border transition-all duration-200 ${
                isCamActive
                    ? 'bg-[#d4af37]/15 border-[#d4af37]/50 text-[#d4af37]'
                    : 'bg-transparent border-transparent text-white/50 hover:text-white hover:bg-white/5'
            }`}
        >
            {isCamActive ? <Video size={17} /> : <VideoOff size={17} />}
        </button>

        <label
            aria-label="Upload image for local analysis"
            title="Upload image"
            className="p-3 rounded-full border border-transparent text-white/50 hover:text-white hover:bg-white/5 transition-all duration-200 cursor-pointer"
        >
            <ImageIcon size={17} />
            <input
                type="file"
                accept="image/jpeg,image/png,image/webp"
                className="hidden"
                onChange={(e) => onSelectImage(e.target.files?.[0] || null)}
            />
        </label>

        <button
            onClick={onScreenshot}
            disabled={visionLoading}
            aria-label="Capture screenshot"
            title="Capture screenshot"
            className="p-3 rounded-full border border-transparent text-white/50 hover:text-white hover:bg-white/5 transition-all duration-200 disabled:opacity-30"
        >
            <Camera size={17} />
        </button>

        <div className="h-6 w-px bg-white/10 mx-1" />

        <button
            onClick={onMicToggle}
            aria-label={isMicActive ? 'Stop microphone' : 'Start microphone'}
            title={isMicActive ? 'Stop listening' : 'Speak'}
            className={`p-3.5 rounded-full border transition-all duration-200 ${
                isMicActive
                    ? 'bg-red-500 text-white border-red-400 shadow-[0_0_20px_rgba(239,68,68,0.45)] animate-pulse'
                    : 'bg-[#d4af37]/15 border-[#d4af37]/40 text-[#d4af37] hover:bg-[#d4af37]/25'
            }`}
        >
            {isMicActive ? <Mic size={18} /> : <MicOff size={18} />}
        </button>

        <div className="h-6 w-px bg-white/10 mx-1" />

        {hasPreview && (
            <>
                <button
                    onClick={onAnalyze}
                    disabled={visionLoading}
                    aria-label="Analyze selected image"
                    className="px-3 py-1.5 rounded-full bg-[#d4af37]/15 border border-[#d4af37]/40 text-[#d4af37] text-[10px] font-bold tracking-widest uppercase hover:bg-[#d4af37]/25 disabled:opacity-40"
                >
                    {visionLoading ? 'ANALYZING' : 'ANALYZE'}
                </button>
                <button
                    onClick={onClearImage}
                    aria-label="Clear selected image"
                    title="Clear image"
                    className="p-2 rounded-full text-white/40 hover:text-white hover:bg-white/5"
                >
                    <X size={14} />
                </button>
            </>
        )}

        <button
            onClick={onStart}
            aria-label="End and reset session"
            title="End session"
            className="flex items-center gap-2 px-4 py-2 rounded-full bg-red-500/10 border border-red-500/25 text-red-400 hover:bg-red-500/20 hover:text-red-300 transition-all active:scale-95"
        >
            <Power size={14} />
            <span className="text-[10px] font-bold tracking-[0.18em] uppercase">End</span>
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
    const {
        activeTask, loading: tasksLoading, error: tasksError,
        refreshTasks, createTask, approveTask, cancelTask,
    } = useTasks(API_BASE_URL);
    const [showTasks, setShowTasks] = useState(false);
    const [taskInput, setTaskInput] = useState('');
    const {
        overview: sysOverview, notifPrefs, loading: sysLoading, error: sysError,
        refreshSystem, toggleMonitoring, updateSystemPrefs, updateNotifPrefs,
    } = useSystemIntel(API_BASE_URL);
    const [showSystem, setShowSystem] = useState(false);
    const [localLlmStatus, setLocalLlmStatus] = useState(null);
    const refreshLocalLlm = useCallback(async () => {
        try {
            const headers = AUTH_TOKEN ? { Authorization: `Bearer ${AUTH_TOKEN}` } : {};
            const res = await axios.get(`${API_BASE_URL}/llm/local/status`, { headers, timeout: 4000 });
            setLocalLlmStatus(res.data);
        } catch {
            setLocalLlmStatus(null);
        }
    }, []);
    const {
        status: proactiveStatus, insights: proactiveInsights, preview: proactivePreview,
        setPreview: setProactivePreview, loading: proactiveLoading, error: proactiveError,
        refreshProactive, updatePrefs: updateProactivePrefs, evaluateNow: evaluateProactive,
        dismissInsight, snoozeInsight, markUseful, previewTask, approveTask: approveInsightTask,
    } = useProactive(API_BASE_URL);
    const [showProactive, setShowProactive] = useState(false);
    const [activeSection, setActiveSection] = useState('HOME');
    const [showSettings, setShowSettings] = useState(false);
    const [showOnboarding, setShowOnboarding] = useState(() => {
        try {
            return !localStorage.getItem(ONBOARDING_KEY);
        } catch {
            return false;
        }
    });
    const completeOnboarding = useCallback(() => {
        try {
            localStorage.setItem(ONBOARDING_KEY, '1');
        } catch {
            // Ignore storage errors in restricted contexts
        }
        setShowOnboarding(false);
    }, []);
    const handleSelectSection = useCallback((section) => {
        setActiveSection(section);
        setShowTasks(section === 'TASKS');
        setShowSystem(section === 'SYSTEM');
        setShowProactive(section === 'PROACTIVE');
        setShowMemory(section === 'MEMORY');
        setShowSettings(section === 'SETTINGS');
        if (section === 'TASKS') refreshTasks();
        if (section === 'SYSTEM') {
            refreshSystem(false);
            refreshLocalLlm();
        }
        if (section === 'PROACTIVE') refreshProactive();
        if (section === 'MEMORY') refreshMemory('');
        if (section === 'SETTINGS') {
            refreshSystem(false);
            refreshLocalLlm();
            refreshProactive();
            refreshMemory('');
        }
    }, [refreshTasks, refreshSystem, refreshLocalLlm, refreshProactive, refreshMemory]);
    const { updateTelemetry, updateAudioLevel, audioLevel } = useContext(PerformanceContext);
    const [messages, setMessages] = useState([]);
    const [inputText, setInputText] = useState("");
    const [isRecording, setIsRecording] = useState(false);
    const [isCameraActive, setIsCameraActive] = useState(false);
    const [cameraStream, setCameraStream] = useState(null);
    const [cameraInspecting, setCameraInspecting] = useState(false);
    const [followMeActive, setFollowMeActive] = useState(false);
    const [cameraVlmBadge, setCameraVlmBadge] = useState('');
    const [isBooting, setIsBooting] = useState(true);
    
    // Refs
    const msgIdCounter = useRef(0);
    const lastSeqId = useRef(0);
    const streamBuffer = useRef({});
    const streamRaf = useRef(null);
    const videoRef = useRef(null);
    const cameraCanvasRef = useRef(null);
    const cameraStreamRef = useRef(null);
    const scrollRef = useRef(null);
    const recognitionRef = useRef(null);
    const keepListeningRef = useRef(false);
    const isSpeakingRef = useRef(false);
    const suppressMicUntilRef = useRef(0);
    const lastAssistantTextRef = useRef('');
    const micResumeTimerRef = useRef(null);
    const sessionIdRef = useRef(null);
    const cameraInspectingRef = useRef(false);
    const lastMotionFrameRef = useRef(null);
    const [micRestartTick, setMicRestartTick] = useState(0);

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
        cameraStreamRef.current = cameraStream;
        if (isCameraActive && videoRef.current && cameraStream) videoRef.current.srcObject = cameraStream;
    }, [isCameraActive, cameraStream]);

    useEffect(() => {
        const videoEl = videoRef.current;
        return () => {
            const stream = cameraStreamRef.current;
            cameraStreamRef.current = null;
            if (stream) {
                for (const track of stream.getTracks()) {
                    if (track.readyState !== 'ended') track.stop();
                }
            }
            if (videoEl) videoEl.srcObject = null;
        };
    }, []);

    useEffect(() => {
        const timer = setTimeout(() => setIsBooting(false), 3000);
        return () => {
            clearTimeout(timer);
            keepListeningRef.current = false;
            if (micResumeTimerRef.current) clearTimeout(micResumeTimerRef.current);
            try { recognitionRef.current?.stop(); } catch { /* ignore */ }
            if (streamRaf.current) cancelAnimationFrame(streamRaf.current);
        };
    }, []);

    // --- ACTIONS ---
    const executeCommand = useCallback(async (text) => {
        if (!text.trim()) return;
        const timestamp = new Date().toLocaleTimeString();
        setMessages(prev => [...prev, { id: getUniqueId(), text, sender: 'user', timestamp }]);
        setInputText("");
        if (!sessionIdRef.current) {
            sessionIdRef.current = `ui_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        }
        try { await axios.post(`${API_BASE_URL}/input`, { text, session_id: sessionIdRef.current }); }
        catch (err) {
            const status = err?.response?.status;
            const msg = (status === 401 || status === 403)
                ? "Authentication required."
                : "Connection Fault.";
            setMessages(prev => [...prev, { id: getUniqueId(), text: msg, sender: 'assistant', isError: true }]);
        }
    }, [getUniqueId]);

    const captureAndAnalyzeCamera = useCallback(async (question = '', requestId = '', mode = 'ask') => {
        const video = videoRef.current;
        if (!isCameraActive || !video || video.readyState < 2 || !video.videoWidth) {
            if (mode !== 'follow') {
                setMessages(prev => [...prev, {
                    id: requestId || getUniqueId(),
                    reqId: requestId || undefined,
                    text: "Your camera is currently off. Click the camera button to turn it on, then ask me what you see.",
                    sender: 'assistant',
                    timestamp: new Date().toLocaleTimeString(),
                    isFinal: true,
                }]);
            }
            return;
        }
        if (cameraInspectingRef.current) return;
        cameraInspectingRef.current = true;
        setCameraInspecting(true);
        try {
            const canvas = cameraCanvasRef.current || document.createElement('canvas');
            cameraCanvasRef.current = canvas;
            const maxDim = mode === 'follow' ? 640 : 960;
            const scale = Math.min(1, maxDim / Math.max(video.videoWidth, video.videoHeight));
            canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
            canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
            const ctx = canvas.getContext('2d', { alpha: false, willReadFrequently: false });
            if (!ctx) throw new Error('canvas_unavailable');
            ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
            const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.80));
            if (!blob) throw new Error('snapshot_failed');

            const form = new FormData();
            form.append('image', blob, 'camera_frame.jpg');
            form.append('mode', mode);
            if (question) form.append('question', question);
            if (requestId) form.append('request_id', requestId);
            if (sessionIdRef.current) form.append('session_id', sessionIdRef.current);

            const res = await axios.post(`${API_BASE_URL}/vision/camera/analyze`, form, { timeout: 60000 });
            if (res.data?.throttled && mode === 'follow') {
                setFollowMeActive(false);
                setCameraVlmBadge('PAUSED');
            }
            if (!res.data?.ok && mode !== 'follow') {
                setMessages(prev => [...prev, {
                    id: requestId || getUniqueId(),
                    reqId: requestId || undefined,
                    text: res.data?.answer || 'Could not analyze camera frame.',
                    sender: 'assistant',
                    timestamp: new Date().toLocaleTimeString(),
                    isFinal: true,
                }]);
            }
        } catch {
            if (mode !== 'follow') {
                setMessages(prev => [...prev, {
                    id: requestId || getUniqueId(),
                    reqId: requestId || undefined,
                    text: 'Camera analysis failed. Make sure the backend is running.',
                    sender: 'assistant',
                    timestamp: new Date().toLocaleTimeString(),
                    isFinal: true,
                }]);
            }
        } finally {
            cameraInspectingRef.current = false;
            setCameraInspecting(false);
        }
    }, [isCameraActive, getUniqueId]);

    // Motion-gated Follow Me loop (opt-in only; off by default; 160x90 lightweight diff every 5s)
    useEffect(() => {
        if (!isCameraActive || !followMeActive) {
            lastMotionFrameRef.current = null;
            return;
        }
        const timer = setInterval(() => {
            const video = videoRef.current;
            if (!video || video.readyState < 2 || !video.videoWidth || cameraInspectingRef.current) return;
            const probe = document.createElement('canvas');
            probe.width = 160;
            probe.height = 90;
            const pctx = probe.getContext('2d', { willReadFrequently: true });
            pctx.drawImage(video, 0, 0, 160, 90);
            const data = pctx.getImageData(0, 0, 160, 90).data;
            const gray = new Uint8Array(160 * 90);
            for (let i = 0, j = 0; i < data.length; i += 4, j += 1) {
                gray[j] = (data[i] * 77 + data[i + 1] * 150 + data[i + 2] * 29) >> 8;
            }
            const prev = lastMotionFrameRef.current;
            lastMotionFrameRef.current = gray;
            if (!prev) {
                captureAndAnalyzeCamera('', '', 'follow');
                return;
            }
            let diffSum = 0;
            for (let i = 0; i < gray.length; i += 1) {
                diffSum += Math.abs(gray[i] - prev[i]);
            }
            const meanDiff = diffSum / gray.length;
            if (meanDiff >= 12.0) {
                captureAndAnalyzeCamera('', '', 'follow');
            }
        }, 5000);
        return () => clearInterval(timer);
    }, [isCameraActive, followMeActive, captureAndAnalyzeCamera]);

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
            case 'TTS_START':
                isSpeakingRef.current = true;
                if (micResumeTimerRef.current) {
                    clearTimeout(micResumeTimerRef.current);
                    micResumeTimerRef.current = null;
                }
                if (recognitionRef.current) {
                    try { recognitionRef.current.stop(); } catch { /* ignore */ }
                    recognitionRef.current = null;
                }
                break;
            case 'TTS_END':
                isSpeakingRef.current = false;
                suppressMicUntilRef.current = Date.now() + 1200;
                if (keepListeningRef.current) {
                    if (micResumeTimerRef.current) clearTimeout(micResumeTimerRef.current);
                    micResumeTimerRef.current = setTimeout(() => {
                        micResumeTimerRef.current = null;
                        if (keepListeningRef.current && !isSpeakingRef.current && !recognitionRef.current) {
                            setMicRestartTick((t) => t + 1);
                        }
                    }, 1250);
                }
                break;
            case 'INTERACTION_FINAL': {
                if (payload?.text) {
                    lastAssistantTextRef.current = String(payload.text).toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
                }
                const meta = payload?.payload || payload || {};
                const taskMeta = (meta?.task_id && meta?.task_status === 'awaiting_approval' && meta?.approval_token)
                    ? {
                        taskId: meta.task_id,
                        status: meta.task_status,
                        approvalToken: meta.approval_token,
                        sessionId: meta.task_session_id || '',
                        stepDescription: meta.step_description || '',
                    }
                    : null;
                setMessages(prev => {
                    const targetIdx = prev.findLastIndex(m => m.reqId === resId || (m.sender === 'assistant' && !m.isFinal));
                    if (targetIdx !== -1) {
                        const newMessages = [...prev];
                        newMessages[targetIdx] = {
                            ...newMessages[targetIdx],
                            id: resId,
                            reqId: resId,
                            text: payload.text || newMessages[targetIdx].text,
                            pendingTask: taskMeta || newMessages[targetIdx].pendingTask,
                            isFinal: true,
                        };
                        return newMessages;
                    }
                    return [...prev, {
                        id: resId,
                        reqId: resId,
                        text: payload.text || "",
                        sender: 'assistant',
                        timestamp: new Date().toLocaleTimeString(),
                        pendingTask: taskMeta,
                        isFinal: true,
                    }];
                });
                break;
            }
            case 'CAMERA_ANALYZE_REQUEST':
                captureAndAnalyzeCamera(payload?.question || '', resId || '');
                break;
            case 'UI_CAMERA_CONTROL':
                if (payload.action === 'on' && !isCameraActive) navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 960 }, height: { ideal: 540 } } }).then(s => { setCameraStream(s); setIsCameraActive(true); }).catch(console.error);
                else if (payload.action === 'off' && isCameraActive) {
                    setFollowMeActive(false);
                    setCameraVlmBadge('');
                    lastMotionFrameRef.current = null;
                    if (cameraStream) cameraStream.getTracks().forEach(t => t.stop());
                    if (videoRef.current) videoRef.current.srcObject = null;
                    setCameraStream(null);
                    setIsCameraActive(false);
                    if (sessionIdRef.current) {
                        axios.delete(`${API_BASE_URL}/vision/camera/session`, {
                            params: { session_id: sessionIdRef.current },
                            timeout: 3000,
                        }).catch(() => {});
                    }
                }
                break;
        }
    }, [updateKernelState, updateTelemetry, updateAudioLevel, bufferStreamChunk, applyWsVoiceState, isCameraActive, cameraStream, captureAndAnalyzeCamera]);

    const toggleCamera = useCallback(async () => {
        if (isCameraActive) {
            setFollowMeActive(false);
            setCameraVlmBadge('');
            lastMotionFrameRef.current = null;
            if (cameraStream) cameraStream.getTracks().forEach(t => t.stop());
            if (videoRef.current) videoRef.current.srcObject = null;
            setCameraStream(null); setIsCameraActive(false);
            if (sessionIdRef.current) {
                axios.delete(`${API_BASE_URL}/vision/camera/session`, {
                    params: { session_id: sessionIdRef.current },
                    timeout: 3000,
                }).catch(() => {});
            }
        } else {
            try {
                const stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 960 }, height: { ideal: 540 } } });
                setCameraStream(stream);
                setIsCameraActive(true);
                axios.get(`${API_BASE_URL}/vision/camera/status`, { timeout: 4000 })
                    .then((res) => {
                        const d = res.data;
                        if (d?.thermal_policy?.allow_inference === false) setCameraVlmBadge('PAUSED');
                        else if (d?.tier1_vlm?.available) setCameraVlmBadge('VLM');
                        else if (d?.tier0_apple_vision) setCameraVlmBadge('OCR');
                    })
                    .catch(() => {});
            }
            catch (err) { console.error(err); }
        }
    }, [isCameraActive, cameraStream]);

    const handleApproveInline = useCallback(async (msgId, pendingTask) => {
        try {
            const res = await axios.post(
                `${API_BASE_URL}/tasks/${pendingTask.taskId}/approve`,
                {
                    confirmation_token: pendingTask.approvalToken,
                    session_id: pendingTask.sessionId || undefined,
                },
                { timeout: 30000 }
            );
            const task = res.data?.task;
            const summary = task?.final_summary || `Task ${pendingTask.taskId} ${task?.status || 'completed'}.`;
            setMessages(prev => prev.map(m =>
                m.id === msgId
                    ? { ...m, text: summary, pendingTask: null }
                    : m
            ));
            refreshTasks();
        } catch (err) {
            const detail = err?.response?.data?.detail || 'Approval failed.';
            setMessages(prev => prev.map(m =>
                m.id === msgId
                    ? { ...m, text: `${m.text} (${detail})`, pendingTask: null }
                    : m
            ));
        }
    }, [refreshTasks]);

    const handleCancelInline = useCallback(async (msgId, pendingTask) => {
        try {
            await axios.post(
                `${API_BASE_URL}/tasks/${pendingTask.taskId}/cancel`,
                { session_id: pendingTask.sessionId || undefined },
                { timeout: 10000 }
            );
            setMessages(prev => prev.map(m =>
                m.id === msgId
                    ? { ...m, text: `Cancelled task ${pendingTask.taskId}.`, pendingTask: null }
                    : m
            ));
            refreshTasks();
        } catch {
            setMessages(prev => prev.map(m =>
                m.id === msgId
                    ? { ...m, text: `Could not cancel task ${pendingTask.taskId}.`, pendingTask: null }
                    : m
            ));
        }
    }, [refreshTasks]);

    const startContinuousRecognition = useCallback(() => {
        const SpeechWithPolyfill = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SpeechWithPolyfill) return alert("Voice unsupported.");
        const launch = () => {
            if (!keepListeningRef.current || isSpeakingRef.current || recognitionRef.current) return;
            const recognition = new SpeechWithPolyfill();
            recognition.continuous = true;
            recognition.interimResults = false;
            recognition.maxAlternatives = 1;
            recognition.onstart = () => setIsRecording(true);
            recognition.onresult = (e) => {
                const chunks = [];
                for (let i = e.resultIndex || 0; i < e.results.length; i += 1) {
                    const res = e.results[i];
                    if (res && res.isFinal && res[0]?.transcript) {
                        chunks.push(res[0].transcript.trim());
                    }
                }
                let finalTranscript = chunks.join(' ').trim();
                if (!finalTranscript) return;
                // Half-duplex echo guard: ignore microphone input while MAX is speaking or in tail cooldown
                if (isSpeakingRef.current || Date.now() < suppressMicUntilRef.current) return;
                // Secondary self-echo filter: drop multi-word utterances that match MAX's last spoken reply
                const normalizedInput = finalTranscript.toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
                const lastSpoken = lastAssistantTextRef.current;
                if (lastSpoken && normalizedInput.split(' ').length >= 4 && lastSpoken.includes(normalizedInput)) {
                    return;
                }
                // Strip leading wake phrase ("hey max" / "hi max") so wake + command runs directly
                const wakeOnly = /^\s*(?:hey|hi|hello)\s+max[.,!?\s]*$/i.test(finalTranscript);
                if (!wakeOnly) {
                    finalTranscript = finalTranscript.replace(/^\s*(?:hey|hi|hello)\s+max[.,!?\s]+/i, '').trim();
                }
                if (finalTranscript) executeCommand(finalTranscript);
            };
            recognition.onerror = (ev) => {
                if (ev?.error === 'not-allowed' || ev?.error === 'service-not-allowed') {
                    keepListeningRef.current = false;
                    recognitionRef.current = null;
                    setIsRecording(false);
                }
            };
            recognition.onend = () => {
                recognitionRef.current = null;
                if (keepListeningRef.current && !isSpeakingRef.current) {
                    const waitMs = Math.max(250, suppressMicUntilRef.current - Date.now());
                    setTimeout(launch, waitMs);
                } else if (!keepListeningRef.current) {
                    setIsRecording(false);
                }
            };
            recognitionRef.current = recognition;
            try {
                recognition.start();
            } catch {
                recognitionRef.current = null;
                if (!keepListeningRef.current) setIsRecording(false);
            }
        };
        launch();
    }, [executeCommand]);

    useEffect(() => {
        if (micRestartTick > 0 && keepListeningRef.current && !isSpeakingRef.current && !recognitionRef.current) {
            startContinuousRecognition();
        }
    }, [micRestartTick, startContinuousRecognition]);

    const toggleVoice = useCallback(() => {
        if (keepListeningRef.current || isRecording || recognitionRef.current) {
            keepListeningRef.current = false;
            if (micResumeTimerRef.current) {
                clearTimeout(micResumeTimerRef.current);
                micResumeTimerRef.current = null;
            }
            try { recognitionRef.current?.stop(); } catch { /* ignore */ }
            recognitionRef.current = null;
            setIsRecording(false);
            return;
        }
        keepListeningRef.current = true;
        startContinuousRecognition();
    }, [isRecording, startContinuousRecognition]);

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
            TopBar={
                <TopBar
                    activeSection={activeSection}
                    onSelectSection={handleSelectSection}
                    assistantState={state.kernelStatus}
                    voiceLabel={voiceState.state}
                />
            }
            LeftPanelContent={
                <>
                    <CameraFeed
                        videoRef={videoRef}
                        isActive={isCameraActive}
                        inspecting={cameraInspecting}
                        followMe={followMeActive}
                        vlmBadge={cameraVlmBadge}
                        onToggleFollow={() => setFollowMeActive((prev) => !prev)}
                        onInspectCamera={() => captureAndAnalyzeCamera('what do you see?')}
                    />
                    <SystemMetrics />
                    <TopProcesses apps={sysOverview?.applications?.running} />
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
                    <div className="flex flex-col items-center gap-3 w-full max-w-xl shrink-0">
                        {/* Compact live voice status pill (only expands controls when active) */}
                        <div className="flex items-center gap-2 px-3 py-1 rounded-full bg-white/[0.03] border border-white/[0.07] text-[10px] tracking-widest uppercase">
                            <span className={`w-1.5 h-1.5 rounded-full ${
                                !voiceState.available ? 'bg-white/20' :
                                (voiceState.state === 'LISTENING' || voiceState.state === 'RECORDING') ? 'bg-emerald-400 animate-pulse' :
                                'bg-[#d4af37]/70'
                            }`} />
                            <span className="text-white/55 font-mono">
                                {voiceState.available ? voiceState.state : 'VOICE OFFLINE'}
                                {voiceState.muted ? ' · MUTED' : ''}
                            </span>
                            {voiceState.available && voiceState.state === 'IDLE' && (
                                <button
                                    onClick={startVoice}
                                    aria-label="Start wake-word listening"
                                    className="ml-1 text-[#d4af37] hover:text-[#f0d168] font-bold"
                                >
                                    LISTEN
                                </button>
                            )}
                            {voiceState.available && voiceState.state !== 'IDLE' && (
                                <>
                                    <button
                                        onClick={toggleMute}
                                        aria-label="Toggle voice mute"
                                        className="ml-1 text-white/60 hover:text-white"
                                        title={voiceState.muted ? 'Unmute' : 'Mute'}
                                    >
                                        {voiceState.muted ? <VolumeX size={12} /> : <Volume2 size={12} />}
                                    </button>
                                    <button
                                        onClick={interruptVoice}
                                        aria-label="Interrupt speech"
                                        className="text-white/60 hover:text-white"
                                    >
                                        INT
                                    </button>
                                    <button
                                        onClick={stopVoice}
                                        aria-label="Stop voice session"
                                        className="text-red-400/80 hover:text-red-300"
                                        title="Stop voice"
                                    >
                                        <Square size={10} />
                                    </button>
                                </>
                            )}
                        </div>
                        {voiceState.last_error && (
                            <div className="text-[10px] text-amber-400/85 max-w-sm text-center">{voiceState.last_error}</div>
                        )}
                        {previewUrl && (
                            <div className="flex items-center gap-2.5 px-2.5 py-1.5 rounded-xl bg-white/[0.03] border border-white/10">
                                <img src={previewUrl} alt="Selected visual input" className="h-10 w-10 rounded-lg border border-white/10 object-cover" />
                                <span className="text-[10px] text-white/60 font-mono">Image ready for local OCR / analysis</span>
                            </div>
                        )}
                        {visionError && (
                            <div className="text-[10px] text-amber-400/90 max-w-xs text-center">{visionError}</div>
                        )}
                        {visionResult && (visionResult.ocr_text || visionResult.description) && (
                            <div className="text-[10px] text-white/75 max-w-md text-center truncate px-3 py-1 rounded-full bg-white/[0.03] border border-white/10">
                                {visionResult.description || `OCR: ${visionResult.ocr_text}`}
                            </div>
                        )}
                        {controlState.state !== 'idle' && (
                            <div className="flex items-center gap-2 px-3 py-1 rounded-full bg-[#d4af37]/10 border border-[#d4af37]/30 text-[10px] tracking-widest uppercase">
                                <span className="text-[#d4af37]">
                                    CONTROL: {controlState.state.replace('_', ' ')}
                                </span>
                                {controlState.state === 'awaiting_approval' && (
                                    <button
                                        onClick={approvePending}
                                        aria-label="Approve pending action"
                                        className="px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-500/40 text-emerald-400 hover:bg-emerald-500/25"
                                    >
                                        APPROVE
                                    </button>
                                )}
                                {(controlState.state === 'awaiting_approval' || controlState.state === 'executing' || controlState.state === 'requested') && (
                                    <button
                                        onClick={cancelControl}
                                        aria-label="Cancel computer control action"
                                        className="px-2 py-0.5 rounded-full bg-red-500/15 border border-red-500/40 text-red-400 hover:bg-red-500/25"
                                    >
                                        CANCEL
                                    </button>
                                )}
                            </div>
                        )}
                        {showProactive && (
                            <div className="w-80 max-w-[92vw] p-2.5 rounded border border-white/10 bg-black/70 text-[10px] text-white/80 flex flex-col gap-2">
                                <div className="flex items-center justify-between gap-2">
                                    <span className="font-semibold tracking-wider text-[#d4af37]">PROACTIVE</span>
                                    <div className="flex items-center gap-1">
                                        <button
                                            onClick={() => updateProactivePrefs({ enabled: !proactiveStatus?.enabled })}
                                            className={`px-1.5 py-0.5 rounded border ${
                                                proactiveStatus?.enabled
                                                    ? 'border-emerald-500/40 text-emerald-400'
                                                    : 'border-white/15 text-white/60'
                                            }`}
                                        >
                                            {proactiveStatus?.enabled ? 'ON' : 'OFF'}
                                        </button>
                                        <button
                                            disabled={proactiveLoading || !proactiveStatus?.enabled}
                                            onClick={evaluateProactive}
                                            className="px-1.5 py-0.5 rounded border border-white/15 text-white/70 hover:text-white disabled:opacity-40"
                                        >
                                            CHECK
                                        </button>
                                    </div>
                                </div>
                                {proactiveError && <div className="text-amber-400">{proactiveError}</div>}
                                {!proactiveStatus?.enabled ? (
                                    <div className="text-white/40">Proactive suggestions are disabled by default. Enable to evaluate authorized context.</div>
                                ) : proactiveInsights.length === 0 ? (
                                    <div className="text-white/40">No active suggestions.</div>
                                ) : (
                                    <div className="max-h-40 overflow-y-auto flex flex-col gap-1.5">
                                        {proactiveInsights.slice(0, 6).map((ins) => (
                                            <div key={ins.insight_id} className="bg-white/5 rounded px-2 py-1.5 flex flex-col gap-1">
                                                <div className="flex items-center justify-between gap-2">
                                                    <span className="font-semibold truncate">{ins.title}</span>
                                                    <span className="text-[9px] text-white/40 uppercase shrink-0">{ins.status}</span>
                                                </div>
                                                <div className="text-[9px] text-white/60">{ins.reason}</div>
                                                <div className="text-[9px] text-white/40">conf {Math.round((ins.confidence || 0) * 100)}%</div>
                                                <div className="flex flex-wrap items-center gap-1 pt-0.5">
                                                    {ins.proposed_plan && !ins.linked_task_id && (
                                                        <button
                                                            onClick={() => previewTask(ins.insight_id)}
                                                            className="px-1.5 py-0.5 rounded border border-[#d4af37]/40 text-[#d4af37]"
                                                        >
                                                            PREVIEW
                                                        </button>
                                                    )}
                                                    {ins.status === 'active' && (
                                                        <>
                                                            <button onClick={() => markUseful(ins.insight_id)} className="px-1 py-0.5 rounded border border-white/15 text-white/60">USEFUL</button>
                                                            <button onClick={() => snoozeInsight(ins.insight_id)} className="px-1 py-0.5 rounded border border-white/15 text-white/60">SNOOZE</button>
                                                            <button onClick={() => dismissInsight(ins.insight_id)} className="px-1 py-0.5 rounded border border-red-500/30 text-red-400">DISMISS</button>
                                                        </>
                                                    )}
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                )}
                                {proactivePreview && (
                                    <div className="bg-white/10 rounded px-2 py-1.5 flex flex-col gap-1 border border-[#d4af37]/30">
                                        <div className="flex justify-between">
                                            <span className="font-semibold text-[#d4af37]">PLAN PREVIEW</span>
                                            <button onClick={() => setProactivePreview(null)} className="text-white/50">X</button>
                                        </div>
                                        {proactivePreview.steps?.map((st) => (
                                            <div key={st.step_id} className="text-[9px] text-white/70">
                                                {st.tool_id} ({st.risk_level}){st.requires_approval ? ' • approval req' : ''}
                                            </div>
                                        ))}
                                        <button
                                            disabled={!proactivePreview.ok}
                                            onClick={async () => {
                                                await approveInsightTask(proactivePreview.insight_id);
                                                refreshTasks();
                                            }}
                                            className="mt-0.5 px-2 py-0.5 rounded border border-emerald-500/40 text-emerald-400 disabled:opacity-40"
                                        >
                                            APPROVE TASK
                                        </button>
                                    </div>
                                )}
                            </div>
                        )}
                        {showSystem && (
                            <div className="w-80 max-w-[92vw] p-2.5 rounded border border-white/10 bg-black/70 text-[10px] text-white/80 flex flex-col gap-2">
                                <div className="flex items-center justify-between gap-2">
                                    <span className="font-semibold tracking-wider text-[#d4af37]">SYSTEM INTELLIGENCE</span>
                                    <div className="flex items-center gap-1">
                                        <button
                                            disabled={sysLoading}
                                            onClick={() => { refreshSystem(true); refreshLocalLlm(); }}
                                            className="px-1.5 py-0.5 rounded border border-white/15 hover:text-white disabled:opacity-40"
                                        >
                                            {sysLoading ? '...' : 'REFRESH'}
                                        </button>
                                        <button
                                            onClick={toggleMonitoring}
                                            className={`px-1.5 py-0.5 rounded border ${
                                                sysOverview?.monitoring_active
                                                    ? 'border-emerald-500/40 text-emerald-400'
                                                    : 'border-white/15 text-white/60'
                                            }`}
                                        >
                                            {sysOverview?.monitoring_active ? 'LIVE' : 'START'}
                                        </button>
                                    </div>
                                </div>
                                {sysError && <div className="text-amber-400">{sysError}</div>}
                                {sysOverview ? (
                                    <>
                                        <div className="grid grid-cols-2 gap-1.5 text-[10px]">
                                            <div className="bg-white/5 rounded px-2 py-1">
                                                <div className="text-white/40">CPU</div>
                                                <div>{sysOverview.hardware?.cpu?.available ? `${sysOverview.hardware.cpu.percent}%` : 'Unavailable'}</div>
                                            </div>
                                            <div className="bg-white/5 rounded px-2 py-1">
                                                <div className="text-white/40">MEMORY</div>
                                                <div>
                                                    {sysOverview.hardware?.memory?.available
                                                        ? `${(sysOverview.hardware.memory.available_bytes / 1073741824).toFixed(1)} GB free`
                                                        : 'Unavailable'}
                                                </div>
                                            </div>
                                            <div className="bg-white/5 rounded px-2 py-1">
                                                <div className="text-white/40">STORAGE</div>
                                                <div>
                                                    {sysOverview.hardware?.storage?.available
                                                        ? `${sysOverview.hardware.storage.free_percent}% free`
                                                        : 'Unavailable'}
                                                </div>
                                            </div>
                                            <div className="bg-white/5 rounded px-2 py-1">
                                                <div className="text-white/40">BATTERY</div>
                                                <div>
                                                    {sysOverview.hardware?.battery?.available
                                                        ? `${sysOverview.hardware.battery.percent}%${sysOverview.hardware.battery.charging ? ' ⚡' : ''}`
                                                        : 'No battery'}
                                                </div>
                                            </div>
                                        </div>
                                        <div className="bg-white/5 rounded px-2 py-1 flex flex-col gap-0.5">
                                            <div className="flex justify-between">
                                                <span className="text-white/40">ACTIVE APP</span>
                                                <span className="truncate max-w-[160px]">
                                                    {sysOverview.applications?.available
                                                        ? (sysOverview.applications.frontmost?.name || 'None')
                                                        : (sysOverview.applications?.error || 'Disabled')}
                                                </span>
                                            </div>
                                            <div className="flex justify-between text-white/50">
                                                <span>RUNNING</span>
                                                <span>{sysOverview.applications?.running_count ?? 0}</span>
                                            </div>
                                            {sysOverview.applications?.window_titles_enabled && sysOverview.applications?.window_titles_permitted === false && (
                                                <div className="text-amber-300/80 text-[9px]">
                                                    {sysOverview.applications.permission_note || 'Screen Recording permission required for window titles.'}
                                                </div>
                                            )}
                                        </div>
                                        {localLlmStatus && (
                                            <div className="bg-white/5 rounded px-2 py-1 flex flex-col gap-0.5">
                                                <div className="flex justify-between">
                                                    <span className="text-white/40">LOCAL LLM</span>
                                                    <span className={localLlmStatus.model_loaded ? 'text-emerald-400' : 'text-white/60'}>
                                                        {localLlmStatus.model_loaded ? 'LOADED' : 'UNLOADED'}
                                                    </span>
                                                </div>
                                                <div className="flex justify-between text-white/60">
                                                    <span>MODEL</span>
                                                    <span className="truncate max-w-[175px]">
                                                        {localLlmStatus.model_name || 'None'}
                                                    </span>
                                                </div>
                                                <div className="flex justify-between text-white/50">
                                                    <span>POWER / THERM</span>
                                                    <span>
                                                        {localLlmStatus.power_source || 'unknown'} / {localLlmStatus.thermal_status || 'unavailable'}
                                                    </span>
                                                </div>
                                                <div className="flex justify-between text-white/50">
                                                    <span>THREADS / RSS</span>
                                                    <span>
                                                        {localLlmStatus.n_threads ?? '-'}t / {localLlmStatus.process_rss_mb ?? '-'} MB
                                                    </span>
                                                </div>
                                                {(localLlmStatus.throttled || localLlmStatus.last_error) && (
                                                    <div className="text-amber-400/90 text-[9px] leading-tight pt-0.5">
                                                        {localLlmStatus.throttle_reason || localLlmStatus.last_error}
                                                    </div>
                                                )}
                                            </div>
                                        )}
                                        <div className="flex items-center justify-between gap-1 text-[9px]">
                                            <button
                                                onClick={() => updateSystemPrefs({ window_titles_enabled: !sysOverview.preferences?.window_titles_enabled })}
                                                className="px-1.5 py-0.5 rounded border border-white/15 text-white/70 hover:text-white"
                                            >
                                                TITLES: {sysOverview.preferences?.window_titles_enabled ? 'ON' : 'OFF'}
                                            </button>
                                            <button
                                                onClick={() => updateNotifPrefs({ enabled: !notifPrefs?.enabled })}
                                                className="px-1.5 py-0.5 rounded border border-white/15 text-white/70 hover:text-white"
                                            >
                                                ALERTS: {notifPrefs?.enabled ? 'ON' : 'OFF'}
                                            </button>
                                        </div>
                                        {Array.isArray(sysOverview.recent_events) && sysOverview.recent_events.length > 0 && (
                                            <div className="max-h-20 overflow-y-auto bg-white/5 rounded px-2 py-1 flex flex-col gap-0.5">
                                                {sysOverview.recent_events.slice(0, 4).map((ev) => (
                                                    <div key={ev.event_id} className="flex justify-between gap-2 text-[9px] text-white/60">
                                                        <span className="truncate">{ev.summary}</span>
                                                        <span className="uppercase shrink-0 text-white/40">{ev.severity}</span>
                                                    </div>
                                                ))}
                                            </div>
                                        )}
                                    </>
                                ) : (
                                    <div className="text-white/40">No system snapshot loaded yet.</div>
                                )}
                            </div>
                        )}
                        {showTasks && (
                            <div className="w-80 p-2 rounded border border-white/10 bg-black/60 text-[10px] text-white/80 flex flex-col gap-1.5">
                                <div className="flex items-center gap-1">
                                    <input
                                        value={taskInput}
                                        onChange={(e) => setTaskInput(e.target.value)}
                                        placeholder="Run task (e.g. open Notes)"
                                        className="flex-1 bg-white/5 border border-white/10 rounded px-2 py-0.5 text-[10px] text-white outline-none"
                                    />
                                    <button
                                        disabled={tasksLoading}
                                        onClick={async () => {
                                            const created = await createTask(taskInput);
                                            if (created) setTaskInput('');
                                        }}
                                        className="px-2 py-0.5 rounded border border-white/15 hover:text-white disabled:opacity-40"
                                    >
                                        RUN
                                    </button>
                                </div>
                                {tasksError && <div className="text-amber-400">{tasksError}</div>}
                                {activeTask && (
                                    <div className="bg-white/5 rounded px-2 py-1 flex flex-col gap-1">
                                        <div className="flex items-center justify-between">
                                            <span className="truncate font-semibold">{activeTask.goal}</span>
                                            <span className="text-white/50 uppercase">{activeTask.status.replace('_', ' ')}</span>
                                        </div>
                                        {activeTask.steps?.map((s) => (
                                            <div key={s.step_id} className="flex flex-col text-white/60">
                                                <div className="flex items-center justify-between">
                                                    <span className="truncate">{s.tool_id}</span>
                                                    <span className="uppercase">{s.status}</span>
                                                </div>
                                                {s.status === 'awaiting_approval' && s.params && (
                                                    <span className="text-[9px] text-amber-300/80 break-all">
                                                        {JSON.stringify(s.params)}
                                                    </span>
                                                )}
                                            </div>
                                        ))}
                                        <div className="flex items-center gap-1 pt-0.5">
                                            {activeTask.status === 'awaiting_approval' && (
                                                <button
                                                    disabled={tasksLoading}
                                                    onClick={() => approveTask(activeTask)}
                                                    className="px-1.5 py-0.5 rounded border border-emerald-500/40 text-emerald-400"
                                                >
                                                    APPROVE
                                                </button>
                                            )}
                                            {(activeTask.status === 'awaiting_approval' || activeTask.status === 'running' || activeTask.status === 'pending') && (
                                                <button
                                                    onClick={() => cancelTask(activeTask.task_id)}
                                                    className="px-1.5 py-0.5 rounded border border-red-500/40 text-red-400"
                                                >
                                                    CANCEL
                                                </button>
                                            )}
                                        </div>
                                    </div>
                                )}
                            </div>
                        )}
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
                        {showSettings && (
                            <div className="w-80 max-w-[92vw] p-3 rounded-lg border border-white/10 bg-black/75 text-[10px] text-white/80 flex flex-col gap-2">
                                <div className="flex items-center justify-between border-b border-white/10 pb-1.5">
                                    <span className="font-semibold tracking-wider text-[#d4af37]">SETTINGS &amp; PRIVACY</span>
                                    <button
                                        onClick={() => setShowOnboarding(true)}
                                        className="px-1.5 py-0.5 rounded border border-white/15 text-white/60 hover:text-white"
                                    >
                                        INTRO
                                    </button>
                                </div>
                                <div className="flex items-center justify-between">
                                    <span>Personal Memory</span>
                                    <button
                                        onClick={toggleMemory}
                                        className="px-2 py-0.5 rounded border border-white/15 text-white/80 hover:text-white"
                                    >
                                        {memoryStatus.enabled ? 'ON' : 'OFF'}
                                    </button>
                                </div>
                                <div className="flex items-center justify-between">
                                    <span>Proactive Suggestions</span>
                                    <button
                                        onClick={() => updateProactivePrefs({ enabled: !proactiveStatus?.enabled })}
                                        className="px-2 py-0.5 rounded border border-white/15 text-white/80 hover:text-white"
                                    >
                                        {proactiveStatus?.enabled ? 'ON' : 'OFF'}
                                    </button>
                                </div>
                                <div className="flex items-center justify-between">
                                    <span>System Monitoring</span>
                                    <button
                                        onClick={toggleMonitoring}
                                        className="px-2 py-0.5 rounded border border-white/15 text-white/80 hover:text-white"
                                    >
                                        {sysOverview?.monitoring_active ? 'LIVE' : 'OFF'}
                                    </button>
                                </div>
                                <div className="flex items-center justify-between">
                                    <span>Window Titles (Opt-In)</span>
                                    <button
                                        onClick={() => updateSystemPrefs({ window_titles_enabled: !sysOverview?.preferences?.window_titles_enabled })}
                                        className="px-2 py-0.5 rounded border border-white/15 text-white/80 hover:text-white"
                                    >
                                        {sysOverview?.preferences?.window_titles_enabled ? 'ON' : 'OFF'}
                                    </button>
                                </div>
                                <div className="flex items-center justify-between">
                                    <span>Local Notifications</span>
                                    <button
                                        onClick={() => updateNotifPrefs({ enabled: !notifPrefs?.enabled })}
                                        className="px-2 py-0.5 rounded border border-white/15 text-white/80 hover:text-white"
                                    >
                                        {notifPrefs?.enabled ? 'ON' : 'OFF'}
                                    </button>
                                </div>
                                <div className="pt-1.5 border-t border-white/10 text-[9px] text-white/45 leading-relaxed">
                                    macOS permissions (Microphone, Camera, Screen Recording, Accessibility) must be granted manually in System Settings &rarr; Privacy &amp; Security.
                                </div>
                            </div>
                        )}
                        <OnboardingModal isOpen={showOnboarding} onComplete={completeOnboarding} />
                        <CenterControls
                            onStart={() => window.location.reload()}
                            onMicToggle={toggleVoice}
                            onCamToggle={toggleCamera}
                            isMicActive={isRecording}
                            isCamActive={isCameraActive}
                            onSelectImage={selectFile}
                            onScreenshot={captureScreenshot}
                            visionLoading={visionLoading}
                            hasPreview={Boolean(previewUrl)}
                            onAnalyze={() => analyzeImage(inputText || 'Describe what you see.')}
                            onClearImage={clearSelection}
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
                    onApproveInline={handleApproveInline}
                    onCancelInline={handleCancelInline}
                />
            }
        />
    );
};

export default Home;
