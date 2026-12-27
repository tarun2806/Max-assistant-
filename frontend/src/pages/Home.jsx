import React, { useState, useEffect, useRef, useCallback, memo, useContext } from 'react';
import axios from 'axios';
import {
    Settings, Lock, Shield, Power, Volume2, VolumeX, Square,
    AlertTriangle, Check, X, Sparkles
} from 'lucide-react';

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
import OrbitalCore from '../components/OrbitalCore';
import { PerformanceContext } from '../state/PerformanceContext';
import MaxMainLayout from '../layouts/MaxMainLayout';

import ChatSidebar from '../components/obsidian/ChatSidebar';
import RightInspector from '../components/obsidian/RightInspector';
import VisionPanel from '../components/obsidian/VisionPanel';
import TasksPanel from '../components/obsidian/TasksPanel';
import MemoryPanel from '../components/obsidian/MemoryPanel';
import SystemPanel from '../components/obsidian/SystemPanel';
import ProactivePanel from '../components/obsidian/ProactivePanel';
import SettingsPanel from '../components/obsidian/SettingsPanel';

// --- CONSTANTS (preserved for native WKWebView & same-origin proxy integration) ---
const getApiBaseUrl = () => {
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
const AUTH_TOKEN = import.meta.env.DEV ? (import.meta.env.VITE_MAX_ACCESS_TOKEN || '') : '';
const WS_URL = getWsBaseUrl();
const WS_TICKET_URL = `${API_BASE_URL}/ws/ticket`;
const HEALTH_URL = `${API_BASE_URL}/status`;
if (AUTH_TOKEN) {
    axios.defaults.headers.common['Authorization'] = `Bearer ${AUTH_TOKEN}`;
}

const ONBOARDING_KEY = 'max_onboarding_done_v1';

const TopBar = memo(({ assistantState, voiceLabel, activeTask, onOpenSettings, onResetSession }) => {
    const isError = assistantState === 'ERROR';
    const isActiveVoice = voiceLabel === 'LISTENING' || voiceLabel === 'RECORDING';
    const isApproval = activeTask?.status === 'awaiting_approval';

    const statusLabel = isError
        ? 'Backend Disconnected'
        : isApproval
            ? 'Awaiting Approval'
            : isActiveVoice
                ? 'Listening'
                : 'Ready · Local Only';

    const dotClass = isError
        ? 'bg-[var(--og-err)]'
        : isApproval
            ? 'bg-[var(--og-warn)]'
            : isActiveVoice
                ? 'bg-[var(--og-accent)] animate-pulse'
                : 'bg-[var(--og-ok)]';

    return (
        <div className="flex items-center justify-between w-full h-full px-4 gap-3 min-w-max">
            <div className="flex items-center gap-2.5">
                <div className="w-6 h-6 rounded-lg bg-[var(--og-accent-soft)] border border-[var(--og-accent-border)] flex items-center justify-center">
                    <span className="text-[11px] font-bold text-[var(--og-accent-text)]">M</span>
                </div>
                <span className="text-[13px] font-semibold tracking-tight text-white">MAX</span>
                <span className="text-xs text-[var(--og-text-dim)] hidden sm:inline">Local Personal AI</span>
            </div>

            <div className="flex items-center gap-2">
                <span className="og-pill text-[var(--og-ok)] border-[rgba(52,211,153,0.28)] bg-[var(--og-ok-soft)]">
                    <Lock size={11} /> LOCAL_ONLY
                </span>
                <span className="og-pill text-white">
                    <span className={`w-1.5 h-1.5 rounded-full ${dotClass}`} />
                    {statusLabel}
                </span>
                <span className="og-pill hidden md:inline-flex">
                    <Shield size={11} className="text-[var(--og-accent)]" /> Approval Gated
                </span>
                <button
                    onClick={onOpenSettings}
                    aria-label="Open settings"
                    title="Settings"
                    className="og-btn-secondary p-1.5 rounded-lg"
                >
                    <Settings size={14} />
                </button>
                <button
                    onClick={onResetSession}
                    aria-label="End and reset session"
                    title="Reset session"
                    className="og-btn-secondary py-1 px-2.5 text-[11px] text-[var(--og-err)] border-[rgba(248,113,113,0.25)] hover:bg-[var(--og-err-soft)]"
                >
                    <Power size={12} />
                    <span className="hidden sm:inline">Reset</span>
                </button>
            </div>
        </div>
    );
});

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
    const [editingMemoryId, setEditingMemoryId] = useState(null);
    const [editingMemoryText, setEditingMemoryText] = useState('');
    const [confirmDeleteId, setConfirmDeleteId] = useState(null);
    const {
        activeTask, loading: tasksLoading, error: tasksError,
        refreshTasks, createTask, approveTask, cancelTask,
    } = useTasks(API_BASE_URL);
    const [taskInput, setTaskInput] = useState('');
    const {
        overview: sysOverview, notifPrefs, loading: sysLoading, error: sysError,
        refreshSystem, toggleMonitoring, updateSystemPrefs, updateNotifPrefs,
    } = useSystemIntel(API_BASE_URL);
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

    // Optional overlay panel (never replaces the center Orbital Core!)
    const [overlaySection, setOverlaySection] = useState(null);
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
            // Ignore storage errors
        }
        setShowOnboarding(false);
    }, []);

    const openOverlay = useCallback((section) => {
        setOverlaySection(section);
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

    useEffect(() => {
        if (!overlaySection) return undefined;
        const onKey = (e) => {
            if (e.key === 'Escape') setOverlaySection(null);
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [overlaySection]);

    const { updateTelemetry, updateAudioLevel, audioLevel } = useContext(PerformanceContext);
    const [messages, setMessages] = useState([]);
    const [inputText, setInputText] = useState('');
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
    const inputRef = useRef(null);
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

    useEffect(() => {
        const onKey = (e) => {
            if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
                e.preventDefault();
                setOverlaySection(null);
                setTimeout(() => inputRef.current?.focus(), 0);
            }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, []);

    useEffect(() => {
        refreshLocalLlm();
    }, [refreshLocalLlm]);

    const flushStreamBuffer = useCallback(() => {
        const snapshots = { ...streamBuffer.current };
        streamBuffer.current = {};
        setMessages((prev) => {
            const next = [...prev];
            Object.entries(snapshots).forEach(([resId, chunk]) => {
                const lastIdx = next.findLastIndex((m) => m.reqId === resId || (m.sender === 'assistant' && !m.isFinal));
                if (lastIdx !== -1) {
                    const last = next[lastIdx];
                    next[lastIdx] = { ...last, reqId: resId, text: (last.text || '') + chunk };
                } else {
                    next.push({
                        id: `stream-${resId}`,
                        reqId: resId,
                        text: chunk,
                        sender: 'assistant',
                        timestamp: new Date().toLocaleTimeString(),
                        isFinal: false,
                    });
                }
            });
            return next;
        });
        streamRaf.current = null;
    }, []);

    const bufferStreamChunk = useCallback((resId, chunk) => {
        streamBuffer.current[resId] = (streamBuffer.current[resId] || '') + chunk;
        if (!streamRaf.current) streamRaf.current = requestAnimationFrame(flushStreamBuffer);
    }, [flushStreamBuffer]);

    useEffect(() => {
        if (scrollRef.current) {
            scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
        }
    }, [messages]);

    useEffect(() => {
        cameraStreamRef.current = cameraStream;
        if (isCameraActive && videoRef.current && cameraStream) {
            videoRef.current.srcObject = cameraStream;
        }
    }, [isCameraActive, cameraStream, overlaySection]);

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
        const timer = setTimeout(() => setIsBooting(false), 1800);
        return () => {
            clearTimeout(timer);
            keepListeningRef.current = false;
            if (micResumeTimerRef.current) clearTimeout(micResumeTimerRef.current);
            try { recognitionRef.current?.stop(); } catch { /* ignore */ }
            if (streamRaf.current) cancelAnimationFrame(streamRaf.current);
        };
    }, []);

    const executeCommand = useCallback(async (text) => {
        if (!text.trim()) return;
        const timestamp = new Date().toLocaleTimeString();
        setMessages((prev) => [...prev, { id: getUniqueId(), text, sender: 'user', timestamp }]);
        setInputText('');
        if (!sessionIdRef.current) {
            sessionIdRef.current = `ui_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        }
        try {
            await axios.post(`${API_BASE_URL}/input`, { text, session_id: sessionIdRef.current });
        } catch (err) {
            const status = err?.response?.status;
            const msg = (status === 401 || status === 403)
                ? 'Authentication required.'
                : 'Connection Fault — could not reach the local MAX backend.';
            setMessages((prev) => [...prev, { id: getUniqueId(), text: msg, sender: 'assistant', isError: true }]);
        }
    }, [getUniqueId]);

    const captureAndAnalyzeCamera = useCallback(async (question = '', requestId = '', mode = 'ask') => {
        const video = videoRef.current;
        if (!isCameraActive || !video || video.readyState < 2 || !video.videoWidth) {
            if (mode !== 'follow') {
                setMessages((prev) => [...prev, {
                    id: requestId || getUniqueId(),
                    reqId: requestId || undefined,
                    text: 'Your camera is currently off. Turn on the camera, then ask me what you see.',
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
                setMessages((prev) => [...prev, {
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
                setMessages((prev) => [...prev, {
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
            if (diffSum / gray.length >= 12.0) {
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
            case 'TELEMETRY_UPDATE':
                updateTelemetry({
                    cpu: Math.round(payload.cpu_percent || 0),
                    ram: Math.round(payload.ram_percent || 0),
                    battery: payload.battery,
                });
                break;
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
                setMessages((prev) => {
                    const targetIdx = prev.findLastIndex((m) => m.reqId === resId || (m.sender === 'assistant' && !m.isFinal));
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
                        text: payload.text || '',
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
                if (payload.action === 'on' && !isCameraActive) {
                    navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 960 }, height: { ideal: 540 } } })
                        .then((s) => { setCameraStream(s); setIsCameraActive(true); })
                        .catch(console.error);
                } else if (payload.action === 'off' && isCameraActive) {
                    setFollowMeActive(false);
                    setCameraVlmBadge('');
                    lastMotionFrameRef.current = null;
                    if (cameraStream) cameraStream.getTracks().forEach((t) => t.stop());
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
            if (cameraStream) cameraStream.getTracks().forEach((t) => t.stop());
            if (videoRef.current) videoRef.current.srcObject = null;
            setCameraStream(null);
            setIsCameraActive(false);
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
            } catch (err) {
                console.error(err);
            }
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
            setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, text: summary, pendingTask: null } : m)));
            refreshTasks();
        } catch (err) {
            const detail = err?.response?.data?.detail || 'Approval failed.';
            setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, text: `${m.text} (${detail})`, pendingTask: null } : m)));
        }
    }, [refreshTasks]);

    const handleCancelInline = useCallback(async (msgId, pendingTask) => {
        try {
            await axios.post(
                `${API_BASE_URL}/tasks/${pendingTask.taskId}/cancel`,
                { session_id: pendingTask.sessionId || undefined },
                { timeout: 10000 }
            );
            setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, text: `Cancelled task ${pendingTask.taskId}.`, pendingTask: null } : m)));
            refreshTasks();
        } catch {
            setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, text: `Could not cancel task ${pendingTask.taskId}.`, pendingTask: null } : m)));
        }
    }, [refreshTasks]);

    const startContinuousRecognition = useCallback(() => {
        const SpeechWithPolyfill = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SpeechWithPolyfill) {
            setMessages((prev) => [...prev, {
                id: getUniqueId(),
                text: 'Browser speech recognition is unavailable in this runtime. Use the local Voice button or type your command.',
                sender: 'assistant',
                isError: true,
            }]);
            keepListeningRef.current = false;
            return;
        }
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
                if (isSpeakingRef.current || Date.now() < suppressMicUntilRef.current) return;
                const normalizedInput = finalTranscript.toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
                const lastSpoken = lastAssistantTextRef.current;
                if (lastSpoken && normalizedInput.split(' ').length >= 4 && lastSpoken.includes(normalizedInput)) {
                    return;
                }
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
    }, [executeCommand, getUniqueId]);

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

    const isOffline = state.kernelStatus === 'ERROR';
    const isVoiceLive = voiceState.state === 'LISTENING' || voiceState.state === 'RECORDING';
    const isListening = Boolean(isRecording || isVoiceLive);
    const isSpeaking = state.kernelStatus === 'SPEAKING';
    const isApproval = activeTask?.status === 'awaiting_approval' || controlState.state === 'awaiting_approval';

    const getOrbState = () => {
        if (isOffline) return 'ERROR';
        if (isApproval) return 'APPROVAL';
        if (isBooting) return 'BOOTING';
        if (isListening) return 'LISTENING';
        if (state.kernelStatus === 'THINKING') return 'THINKING';
        if (isSpeaking) return 'EXECUTING';
        return 'IDLE';
    };

    const statusLabel = isOffline
        ? 'Offline'
        : isApproval
            ? 'Approval Required'
            : isListening
                ? 'Listening'
                : isSpeaking
                    ? 'Speaking'
                    : state.kernelStatus === 'THINKING'
                        ? 'Processing'
                        : activeTask?.status === 'running'
                            ? 'Executing Task'
                            : isCameraActive
                                ? 'Vision Active'
                                : isBooting
                                    ? 'Initializing'
                                    : 'Idle · Ready';

    const subtitleText = isOffline
        ? 'Local backend unreachable — retrying automatically'
        : isApproval
            ? 'Review the pending action before MAX proceeds'
            : isListening
                ? 'Listening locally for your voice command'
                : isSpeaking
                    ? 'Responding locally'
                    : state.kernelStatus === 'THINKING'
                        ? 'Processing locally on your Mac'
                        : isCameraActive
                            ? 'Camera active · Local Vision ready'
                            : 'Ready when you are · Zero cloud inference';

    const renderOverlayContent = () => {
        switch (overlaySection) {
            case 'VISION':
                return (
                    <VisionPanel
                        videoRef={videoRef}
                        isCameraActive={isCameraActive}
                        onToggleCamera={toggleCamera}
                        inspecting={cameraInspecting}
                        followMe={followMeActive}
                        vlmBadge={cameraVlmBadge}
                        onToggleFollow={() => setFollowMeActive((prev) => !prev)}
                        onInspectCamera={() => captureAndAnalyzeCamera('what do you see?')}
                        previewUrl={previewUrl}
                        visionLoading={visionLoading}
                        visionError={visionError}
                        visionResult={visionResult}
                        onSelectImage={selectFile}
                        onScreenshot={captureScreenshot}
                        onAnalyze={() => analyzeImage(inputText || 'Describe what you see.')}
                        onClearImage={clearSelection}
                    />
                );
            case 'TASKS':
                return (
                    <TasksPanel
                        activeTask={activeTask}
                        loading={tasksLoading}
                        error={tasksError}
                        taskInput={taskInput}
                        setTaskInput={setTaskInput}
                        onCreateTask={createTask}
                        onRefreshTasks={refreshTasks}
                        onApproveTask={approveTask}
                        onCancelTask={cancelTask}
                    />
                );
            case 'MEMORY':
                return (
                    <MemoryPanel
                        memoryStatus={memoryStatus}
                        memories={memories}
                        query={memoryQuery}
                        setQuery={setMemoryQuery}
                        loading={memoryLoading}
                        error={memoryError}
                        clearToken={memoryClearToken}
                        onRefresh={refreshMemory}
                        onToggleMemory={toggleMemory}
                        onUpdateMemory={updateMemory}
                        onDeleteMemory={deleteMemory}
                        onRequestClearAll={requestClearAll}
                        onCancelClearAll={cancelClearAll}
                        editingId={editingMemoryId}
                        setEditingId={setEditingMemoryId}
                        editingText={editingMemoryText}
                        setEditingText={setEditingMemoryText}
                        confirmDeleteId={confirmDeleteId}
                        setConfirmDeleteId={setConfirmDeleteId}
                    />
                );
            case 'SYSTEM':
                return (
                    <SystemPanel
                        sysOverview={sysOverview}
                        localLlmStatus={localLlmStatus}
                        notifPrefs={notifPrefs}
                        loading={sysLoading}
                        error={sysError}
                        onRefresh={() => { refreshSystem(true); refreshLocalLlm(); }}
                        onToggleMonitoring={toggleMonitoring}
                        onUpdateSystemPrefs={updateSystemPrefs}
                        onUpdateNotifPrefs={updateNotifPrefs}
                    />
                );
            case 'PROACTIVE':
                return (
                    <ProactivePanel
                        status={proactiveStatus}
                        insights={proactiveInsights}
                        preview={proactivePreview}
                        setPreview={setProactivePreview}
                        loading={proactiveLoading}
                        error={proactiveError}
                        onToggleEnabled={() => updateProactivePrefs({ enabled: !proactiveStatus?.enabled })}
                        onEvaluate={evaluateProactive}
                        onDismiss={dismissInsight}
                        onSnooze={snoozeInsight}
                        onMarkUseful={markUseful}
                        onPreviewTask={previewTask}
                        onApproveInsightTask={async (insightId) => {
                            await approveInsightTask(insightId);
                            refreshTasks();
                        }}
                    />
                );
            case 'SETTINGS':
                return (
                    <SettingsPanel
                        memoryStatus={memoryStatus}
                        proactiveStatus={proactiveStatus}
                        sysOverview={sysOverview}
                        notifPrefs={notifPrefs}
                        localLlmStatus={localLlmStatus}
                        onToggleMemory={toggleMemory}
                        onToggleProactive={() => updateProactivePrefs({ enabled: !proactiveStatus?.enabled })}
                        onToggleMonitoring={toggleMonitoring}
                        onToggleWindowTitles={() => updateSystemPrefs({ window_titles_enabled: !sysOverview?.preferences?.window_titles_enabled })}
                        onToggleNotifications={() => updateNotifPrefs({ enabled: !notifPrefs?.enabled })}
                        onOpenOnboarding={() => {
                            setOverlaySection(null);
                            setShowOnboarding(true);
                        }}
                    />
                );
            default:
                return null;
        }
    };

    return (
        <>
            <MaxMainLayout
                TopBar={
                    <TopBar
                        assistantState={state.kernelStatus}
                        voiceLabel={voiceState.state}
                        activeTask={activeTask}
                        onOpenSettings={() => openOverlay('SETTINGS')}
                        onResetSession={() => window.location.reload()}
                    />
                }
                SidebarContent={
                    <ChatSidebar
                        messages={messages}
                        scrollRef={scrollRef}
                        inputText={inputText}
                        setInputText={setInputText}
                        inputRef={inputRef}
                        onSend={executeCommand}
                        onApproveInline={handleApproveInline}
                        onCancelInline={handleCancelInline}
                        isMicActive={isRecording}
                        onMicToggle={toggleVoice}
                        isCameraActive={isCameraActive}
                        onCamToggle={toggleCamera}
                        onSelectImage={selectFile}
                        onScreenshot={captureScreenshot}
                        previewUrl={previewUrl}
                        visionLoading={visionLoading}
                        visionError={visionError}
                        visionResult={visionResult}
                        onAnalyze={() => analyzeImage(inputText || 'Describe what you see.')}
                        onClearImage={clearSelection}
                    />
                }
                MainContent={
                    <div className="relative flex flex-col items-center justify-between h-full w-full px-6 py-4 overflow-hidden">
                        {/* Minimal Floating Top Pills */}
                        <div className="w-full flex flex-wrap items-center justify-between gap-2 shrink-0 z-10">
                            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-white/[0.04] border border-[var(--og-border)] text-[11px] font-medium text-[var(--og-text-muted)]">
                                <span
                                    className={`w-1.5 h-1.5 rounded-full ${
                                        isOffline
                                            ? 'bg-[var(--og-err)]'
                                            : isApproval
                                                ? 'bg-[var(--og-warn)]'
                                                : isListening
                                                    ? 'bg-[var(--og-ok)] animate-pulse'
                                                    : 'bg-[var(--og-accent)]'
                                    }`}
                                />
                                <span className="text-white font-semibold">MAX</span>
                                <span className="text-[var(--og-text-dim)]">·</span>
                                <span>{statusLabel}</span>
                            </div>

                            <div className="og-pill">
                                <span
                                    className={`w-1.5 h-1.5 rounded-full ${
                                        !voiceState.available
                                            ? 'bg-white/25'
                                            : isVoiceLive
                                                ? 'bg-[var(--og-ok)] animate-pulse'
                                                : 'bg-[var(--og-accent)]'
                                    }`}
                                />
                                <span>
                                    {voiceState.available ? `Voice · ${voiceState.state}` : 'Voice Offline'}
                                    {voiceState.muted ? ' (Muted)' : ''}
                                </span>
                                {voiceState.available && voiceState.state === 'IDLE' && (
                                    <button
                                        onClick={startVoice}
                                        aria-label="Start wake-word listening"
                                        className="ml-1 text-[var(--og-accent-text)] hover:text-white font-semibold cursor-pointer"
                                    >
                                        Start
                                    </button>
                                )}
                                {voiceState.available && voiceState.state !== 'IDLE' && (
                                    <>
                                        <button
                                            onClick={toggleMute}
                                            aria-label="Toggle voice mute"
                                            className="ml-1 text-[var(--og-text-muted)] hover:text-white cursor-pointer"
                                        >
                                            {voiceState.muted ? <VolumeX size={13} /> : <Volume2 size={13} />}
                                        </button>
                                        <button
                                            onClick={interruptVoice}
                                            aria-label="Interrupt speech"
                                            className="text-[var(--og-text-muted)] hover:text-white font-medium cursor-pointer"
                                        >
                                            Stop TTS
                                        </button>
                                        <button
                                            onClick={stopVoice}
                                            aria-label="Stop voice session"
                                            className="text-[var(--og-err)] hover:brightness-125 cursor-pointer"
                                        >
                                            <Square size={11} />
                                        </button>
                                    </>
                                )}
                            </div>
                        </div>

                        {/* Computer Control Approval Banner */}
                        {controlState.state !== 'idle' && (
                            <div className="w-full max-w-md mt-2 p-2.5 rounded-xl border border-[rgba(245,158,11,0.35)] bg-[var(--og-warn-soft)] flex flex-wrap items-center justify-between gap-2 shrink-0 z-10">
                                <span className="text-xs text-white font-medium flex items-center gap-1.5">
                                    <Shield size={14} className="text-[var(--og-warn)]" />
                                    {controlState.state.replace(/_/g, ' ')}
                                </span>
                                <div className="flex items-center gap-1.5">
                                    {controlState.state === 'awaiting_approval' && (
                                        <button onClick={approvePending} className="og-btn-primary py-1 px-2.5 text-[11px]">
                                            <Check size={12} /> Approve
                                        </button>
                                    )}
                                    {(controlState.state === 'awaiting_approval' || controlState.state === 'executing' || controlState.state === 'requested') && (
                                        <button onClick={cancelControl} className="og-btn-danger py-1 px-2.5 text-[11px]">
                                            <X size={12} /> Cancel
                                        </button>
                                    )}
                                </div>
                            </div>
                        )}

                        {/* ALWAYS-VISIBLE Dominant Orbital Core */}
                        <div className="flex-1 flex flex-col items-center justify-center min-h-0 gap-3 text-center">
                            <OrbitalCore
                                state={getOrbState()}
                                audioLevel={audioLevel}
                                isListening={isListening}
                                isSpeaking={isSpeaking}
                                isVisionActive={isCameraActive}
                                taskStatus={isApproval ? 'awaiting_approval' : activeTask?.status || ''}
                                size="clamp(220px, 54vh, 490px)"
                            />

                            <div className="space-y-1">
                                <p className="text-sm font-medium text-white tracking-tight">{statusLabel}</p>
                                <p className="text-xs text-[var(--og-text-muted)]">{subtitleText}</p>
                            </div>

                            {voiceState.last_error && (
                                <div className="px-3 py-1.5 rounded-lg border border-[rgba(245,158,11,0.28)] bg-[var(--og-warn-soft)] text-[11px] text-[var(--og-warn)] flex items-center gap-1.5">
                                    <AlertTriangle size={12} />
                                    <span>{voiceState.last_error}</span>
                                </div>
                            )}
                        </div>

                        {/* Subtle Bottom Engine Line */}
                        <div className="w-full flex items-center justify-center gap-3 text-[11px] text-[var(--og-text-dim)] shrink-0">
                            <span className="inline-flex items-center gap-1.5">
                                <Sparkles size={11} className="text-[var(--og-accent)]" />
                                {localLlmStatus?.model_name || 'Local GGUF on demand'}
                            </span>
                            <span>·</span>
                            <span>{localLlmStatus?.model_loaded ? 'Loaded' : 'Standby'}</span>
                        </div>
                    </div>
                }
                showInspector
                InspectorContent={
                    <RightInspector
                        videoRef={videoRef}
                        isCameraActive={isCameraActive}
                        inspecting={cameraInspecting}
                        followMe={followMeActive}
                        vlmBadge={cameraVlmBadge}
                        onToggleCamera={toggleCamera}
                        onToggleFollow={() => setFollowMeActive((prev) => !prev)}
                        onInspectCamera={() => captureAndAnalyzeCamera('what do you see?')}
                        sysOverview={sysOverview}
                        memoryStatus={memoryStatus}
                        activeTask={activeTask}
                        onOpenSection={openOverlay}
                    />
                }
            />

            {/* Clean Modal Overlay when clicking Right Inspector Cards or Settings */}
            {overlaySection && (
                <div className="fixed inset-0 z-40 flex items-center justify-center p-4">
                    <div
                        onClick={() => setOverlaySection(null)}
                        className="absolute inset-0 bg-black/68 backdrop-blur-sm"
                    />
                    <div
                        role="dialog"
                        aria-modal="true"
                        aria-label={overlaySection}
                        className="relative w-full max-w-3xl max-h-[82vh] og-card-strong overflow-hidden flex flex-col shadow-2xl"
                    >
                        <button
                            onClick={() => setOverlaySection(null)}
                            aria-label="Close panel"
                            className="absolute top-3.5 right-3.5 z-10 p-1.5 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
                        >
                            <X size={16} />
                        </button>
                        <div className="flex-1 overflow-y-auto custom-scrollbar min-h-0">
                            {renderOverlayContent()}
                        </div>
                    </div>
                </div>
            )}

            <OnboardingModal isOpen={showOnboarding} onComplete={completeOnboarding} />
        </>
    );
};

export default Home;
