import React, { memo, useState, useEffect } from 'react';
import {
    Mic, MicOff, Camera, Video, VideoOff, Image as ImageIcon, Send,
    Volume2, VolumeX, Square, Shield, Check, X, Sparkles, Lock, AlertTriangle,
    MessageSquare
} from 'lucide-react';
import OrbitalCore from '../OrbitalCore';

const ConversationPanel = memo(({
    orbState,
    audioLevel,
    kernelStatus,
    voiceState,
    onStartVoice,
    onToggleMute,
    onInterruptVoice,
    onStopVoice,
    messages,
    scrollRef,
    inputText,
    setInputText,
    inputRef,
    onSend,
    onApproveInline,
    onCancelInline,
    isMicActive,
    onMicToggle,
    isCameraActive,
    onCamToggle,
    onSelectImage,
    onScreenshot,
    previewUrl,
    visionLoading,
    visionError,
    visionResult,
    onAnalyze,
    onClearImage,
    controlState,
    onApproveControl,
    onCancelControl,
    onOpenSection,
    activeTaskStatus = '',
}) => {
    const [isHistoryOpen, setIsHistoryOpen] = useState(false);

    useEffect(() => {
        if (!isHistoryOpen) return undefined;
        const onKey = (e) => {
            if (e.key === 'Escape') setIsHistoryOpen(false);
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [isHistoryOpen]);

    const isOffline = kernelStatus === 'ERROR';
    const isVoiceLive = voiceState.state === 'LISTENING' || voiceState.state === 'RECORDING';
    const isListening = Boolean(isMicActive || isVoiceLive);
    const isSpeaking = orbState === 'EXECUTING' || kernelStatus === 'SPEAKING';
    const isApproval = activeTaskStatus === 'awaiting_approval' || controlState.state === 'awaiting_approval';
    const orbitalState = isOffline
        ? 'ERROR'
        : isApproval
            ? 'APPROVAL'
            : orbState;

    const statusBadgeText = () => {
        if (isOffline) return 'Offline';
        if (isApproval) return 'Approval Required';
        if (isListening) return 'Listening';
        if (isSpeaking) return 'Speaking';
        if (orbState === 'THINKING') return 'Processing';
        if (activeTaskStatus === 'running') return 'Executing Task';
        if (isCameraActive) return 'Vision Active';
        if (orbState === 'BOOTING') return 'Initializing';
        return 'Idle · Ready';
    };

    const subtitleText = () => {
        if (isOffline) return 'Local backend unreachable — retrying automatically';
        if (isApproval) return 'Review and approve the pending action before MAX proceeds';
        if (isListening) return 'Listening locally for your voice command';
        if (isSpeaking) return 'Responding locally';
        if (orbState === 'THINKING') return 'Processing locally on your Mac';
        if (activeTaskStatus === 'running') return 'Executing approved task steps';
        if (isCameraActive) return 'Camera active · Local Vision ready';
        if (orbState === 'BOOTING') return 'Starting local services';
        return 'Ready when you are · Zero cloud inference';
    };

    const latestAssistantMsg = [...messages].reverse().find((m) => m.sender === 'assistant');

    const handleKeyDown = (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            onSend(inputText);
        }
    };

    return (
        <div className="relative flex flex-col h-full w-full min-h-0 overflow-hidden">
            {/* Minimal Floating Top Strip */}
            <div className="flex flex-wrap items-center justify-between gap-2 px-5 pt-3.5 pb-1 shrink-0 z-10">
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
                    <span>{statusBadgeText()}</span>
                </div>

                <div className="flex items-center gap-2 flex-wrap">
                    {/* Real Voice Status & Controls */}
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
                                onClick={onStartVoice}
                                aria-label="Start wake-word listening"
                                className="ml-1 text-[var(--og-accent-text)] hover:text-white font-semibold cursor-pointer"
                            >
                                Start
                            </button>
                        )}
                        {voiceState.available && voiceState.state !== 'IDLE' && (
                            <>
                                <button
                                    onClick={onToggleMute}
                                    aria-label="Toggle voice mute"
                                    title={voiceState.muted ? 'Unmute' : 'Mute'}
                                    className="ml-1 text-[var(--og-text-muted)] hover:text-white cursor-pointer"
                                >
                                    {voiceState.muted ? <VolumeX size={13} /> : <Volume2 size={13} />}
                                </button>
                                <button
                                    onClick={onInterruptVoice}
                                    aria-label="Interrupt speech"
                                    className="text-[var(--og-text-muted)] hover:text-white font-medium cursor-pointer"
                                >
                                    Stop TTS
                                </button>
                                <button
                                    onClick={onStopVoice}
                                    aria-label="Stop voice session"
                                    title="Stop voice"
                                    className="text-[var(--og-err)] hover:brightness-125 cursor-pointer"
                                >
                                    <Square size={11} />
                                </button>
                            </>
                        )}
                    </div>

                    {/* Collapsible Conversation Drawer Toggle */}
                    <button
                        onClick={() => setIsHistoryOpen((prev) => !prev)}
                        aria-expanded={isHistoryOpen}
                        aria-label="Toggle conversation history"
                        className={`og-pill cursor-pointer transition-colors ${
                            isHistoryOpen
                                ? 'bg-[var(--og-accent-soft)] border-[var(--og-accent-border)] text-[var(--og-accent-text)]'
                                : 'hover:bg-[var(--og-surface-hover)] hover:text-white'
                        }`}
                    >
                        <MessageSquare size={12} />
                        <span>Conversation</span>
                        {messages.length > 0 && (
                            <span className="px-1.5 py-0.5 rounded-full bg-white/[0.08] text-[10px] tabular-nums text-white">
                                {messages.length}
                            </span>
                        )}
                    </button>
                </div>
            </div>

            {/* Active Computer Control Approval Banner */}
            {controlState.state !== 'idle' && (
                <div className="mx-5 mt-2 p-3 rounded-xl border border-[rgba(245,158,11,0.35)] bg-[var(--og-warn-soft)] flex flex-wrap items-center justify-between gap-3 shrink-0 z-10">
                    <div className="flex items-center gap-2.5 text-xs text-white">
                        <Shield size={15} className="text-[var(--og-warn)] shrink-0" />
                        <span className="font-medium">
                            Computer Control: {controlState.state.replace(/_/g, ' ')}
                        </span>
                    </div>
                    <div className="flex items-center gap-2">
                        {controlState.state === 'awaiting_approval' && (
                            <button onClick={onApproveControl} aria-label="Approve pending action" className="og-btn-primary">
                                <Check size={13} /> Approve
                            </button>
                        )}
                        {(controlState.state === 'awaiting_approval' || controlState.state === 'executing' || controlState.state === 'requested') && (
                            <button onClick={onCancelControl} aria-label="Cancel computer control action" className="og-btn-danger">
                                <X size={13} /> Cancel
                            </button>
                        )}
                    </div>
                </div>
            )}

            {voiceState.last_error && (
                <div className="mx-5 mt-2 px-3 py-2 rounded-lg border border-[rgba(245,158,11,0.28)] bg-[var(--og-warn-soft)] text-xs text-[var(--og-warn)] flex items-center gap-2 shrink-0 z-10">
                    <AlertTriangle size={13} className="shrink-0" />
                    <span className="truncate">{voiceState.last_error}</span>
                </div>
            )}

            {/* Dominant Orbital Core Center Stage */}
            <div className="flex-1 flex flex-col items-center justify-center min-h-0 px-5 py-2 gap-3 text-center">
                <OrbitalCore
                    state={orbitalState}
                    audioLevel={audioLevel}
                    isListening={isListening}
                    isSpeaking={isSpeaking}
                    isVisionActive={isCameraActive}
                    taskStatus={isApproval ? 'awaiting_approval' : activeTaskStatus}
                    size="clamp(236px, 50vh, 480px)"
                />

                {/* Contextual Status Caption OR Latest Assistant Response */}
                {latestAssistantMsg ? (
                    <div className="w-full max-w-lg og-card px-4 py-2.5 text-left space-y-2">
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-[11px] font-semibold text-[var(--og-accent-text)]">MAX</span>
                            <button
                                onClick={() => setIsHistoryOpen(true)}
                                className="text-[11px] text-[var(--og-text-muted)] hover:text-white cursor-pointer"
                            >
                                View thread
                            </button>
                        </div>
                        <p className="text-xs leading-relaxed text-white line-clamp-2">
                            {latestAssistantMsg.text}
                        </p>
                        {latestAssistantMsg.pendingTask && (
                            <div className="flex items-center gap-2 pt-1">
                                <button
                                    onClick={() => onApproveInline(latestAssistantMsg.id, latestAssistantMsg.pendingTask)}
                                    className="og-btn-primary py-1 px-2.5 text-[11px]"
                                >
                                    <Check size={12} /> Approve
                                </button>
                                <button
                                    onClick={() => onCancelInline(latestAssistantMsg.id, latestAssistantMsg.pendingTask)}
                                    className="og-btn-secondary py-1 px-2.5 text-[11px]"
                                >
                                    <X size={12} /> Deny
                                </button>
                            </div>
                        )}
                    </div>
                ) : (
                    <div className="space-y-1">
                        <p className="text-sm font-medium text-white tracking-tight">
                            {statusBadgeText()}
                        </p>
                        <p className="text-xs text-[var(--og-text-muted)]">
                            {subtitleText()}
                        </p>
                    </div>
                )}

                {/* Compact Suggested Quick Actions */}
                {!latestAssistantMsg && (
                    <div className="flex flex-wrap items-center justify-center gap-2 pt-1 max-w-lg">
                        {[
                            { label: 'System status', cmd: 'Check my system status' },
                            { label: 'Time in Tokyo', cmd: 'What is the current time in Japan?' },
                            { label: 'Live Vision', action: () => onOpenSection('VISION') },
                            { label: 'Tasks', action: () => onOpenSection('TASKS') },
                        ].map((item) => (
                            <button
                                key={item.label}
                                onClick={() => (item.action ? item.action() : onSend(item.cmd))}
                                className="og-pill py-1.5 px-3 text-xs text-[var(--og-text)] hover:bg-[var(--og-surface-hover)] hover:border-[var(--og-border-strong)] transition-colors cursor-pointer"
                            >
                                <Sparkles size={11} className="text-[var(--og-accent)]" />
                                {item.label}
                            </button>
                        ))}
                    </div>
                )}
            </div>

            {/* Selected Image / Vision Preview Strip */}
            {(previewUrl || visionError || (visionResult && (visionResult.ocr_text || visionResult.description))) && (
                <div className="mx-5 mb-2 flex flex-wrap items-center gap-2.5 px-3 py-2 rounded-xl bg-[var(--og-surface)] border border-[var(--og-border)] shrink-0 z-10">
                    {previewUrl && (
                        <>
                            <img src={previewUrl} alt="Selected visual input" className="h-9 w-9 rounded-lg border border-[var(--og-border)] object-cover" />
                            <span className="text-xs text-[var(--og-text-muted)] flex-1 min-w-0 truncate">Image ready for local analysis</span>
                            <button onClick={onAnalyze} disabled={visionLoading} className="og-btn-primary py-1 px-2.5 text-[11px]">
                                {visionLoading ? 'Analyzing…' : 'Analyze'}
                            </button>
                            <button
                                onClick={onClearImage}
                                aria-label="Clear selected image"
                                className="p-1 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
                            >
                                <X size={14} />
                            </button>
                        </>
                    )}
                    {visionError && <span className="text-xs text-[var(--og-warn)]">{visionError}</span>}
                    {!previewUrl && visionResult && (visionResult.ocr_text || visionResult.description) && (
                        <span className="text-xs text-[var(--og-text-muted)] truncate">
                            {visionResult.description || `OCR: ${visionResult.ocr_text}`}
                        </span>
                    )}
                </div>
            )}

            {/* Anchored Floating Command Composer */}
            <div className="px-5 pb-4 pt-1 shrink-0 z-10">
                <div className="og-card-strong max-w-2xl mx-auto flex items-center gap-2 px-3 py-2 rounded-2xl shadow-xl">
                    <button
                        onClick={onSelectImage}
                        aria-label="Upload image for local analysis"
                        title="Attach image"
                        className="p-2 rounded-xl text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] transition-colors cursor-pointer"
                    >
                        <ImageIcon size={16} />
                    </button>
                    <button
                        onClick={onScreenshot}
                        aria-label="Capture screenshot"
                        title="Capture screenshot"
                        className="p-2 rounded-xl text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] transition-colors cursor-pointer"
                    >
                        <Camera size={16} />
                    </button>
                    <button
                        onClick={onCamToggle}
                        aria-label={isCameraActive ? 'Turn camera off' : 'Turn camera on'}
                        title={isCameraActive ? 'Camera on — click to turn off' : 'Activate camera'}
                        className={`p-2 rounded-xl transition-colors cursor-pointer ${
                            isCameraActive
                                ? 'bg-[var(--og-ok-soft)] text-[var(--og-ok)]'
                                : 'text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06]'
                        }`}
                    >
                        {isCameraActive ? <Video size={16} /> : <VideoOff size={16} />}
                    </button>

                    <div className="h-5 w-px bg-[var(--og-border)] mx-0.5" />

                    <input
                        ref={inputRef}
                        id="max-composer-input"
                        name="max-composer-input"
                        type="text"
                        value={inputText}
                        onChange={(e) => setInputText(e.target.value)}
                        onKeyDown={handleKeyDown}
                        placeholder={isMicActive ? 'Listening — or type a command…' : 'Ask MAX or give a command…'}
                        aria-label="Message MAX"
                        className="flex-1 min-w-0 bg-transparent text-[13px] text-white placeholder:text-[var(--og-text-dim)] outline-none py-1.5 px-1"
                    />

                    <span className="hidden sm:inline-flex items-center px-1.5 py-0.5 rounded-md border border-[var(--og-border)] bg-white/[0.03] text-[11px] font-mono text-[var(--og-text-dim)]">
                        ⌘K
                    </span>

                    <button
                        onClick={onMicToggle}
                        aria-label={isMicActive ? 'Stop microphone' : 'Start microphone'}
                        title={isMicActive ? 'Stop listening' : 'Speak'}
                        className={`p-2 rounded-xl border transition-all cursor-pointer ${
                            isMicActive
                                ? 'bg-[var(--og-err)] text-white border-red-400 animate-pulse'
                                : 'bg-[var(--og-accent-soft)] border-[var(--og-accent-border)] text-[var(--og-accent-text)] hover:brightness-110'
                        }`}
                    >
                        {isMicActive ? <Mic size={16} /> : <MicOff size={16} />}
                    </button>

                    <button
                        onClick={() => onSend(inputText)}
                        disabled={!inputText.trim()}
                        aria-label="Send message"
                        className="og-btn-primary p-2 rounded-xl"
                    >
                        <Send size={15} />
                    </button>
                </div>
            </div>

            {/* Collapsible Conversation History Drawer */}
            {isHistoryOpen && (
                <div className="absolute inset-0 z-30 flex justify-end">
                    <div
                        onClick={() => setIsHistoryOpen(false)}
                        className="absolute inset-0 bg-black/45 backdrop-blur-xs"
                    />
                    <aside
                        role="dialog"
                        aria-label="Conversation history"
                        className="relative w-full max-w-md h-full bg-[rgba(15,18,24,0.94)] backdrop-blur-2xl border-l border-[var(--og-border-strong)] flex flex-col shadow-2xl"
                    >
                        <div className="flex items-center justify-between px-4 py-3.5 border-b border-[var(--og-border)]">
                            <div className="flex items-center gap-2">
                                <MessageSquare size={15} className="text-[var(--og-accent)]" />
                                <h2 className="text-sm font-semibold text-white">Conversation</h2>
                                <span className="text-xs text-[var(--og-text-dim)] tabular-nums">
                                    {messages.length}
                                </span>
                            </div>
                            <button
                                onClick={() => setIsHistoryOpen(false)}
                                aria-label="Close conversation history"
                                className="p-1.5 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
                            >
                                <X size={16} />
                            </button>
                        </div>

                        <div ref={scrollRef} className="flex-1 overflow-y-auto custom-scrollbar p-4 space-y-3 min-h-0">
                            {messages.length === 0 ? (
                                <div className="h-full flex flex-col items-center justify-center text-center gap-2 py-8">
                                    <Lock size={18} className="text-[var(--og-ok)]" />
                                    <div className="text-xs font-medium text-white">No messages yet</div>
                                    <p className="text-[11px] text-[var(--og-text-muted)] max-w-xs">
                                        Your conversation stays completely local on this Mac.
                                    </p>
                                </div>
                            ) : (
                                messages.map((msg) => {
                                    const isUser = msg.sender === 'user';
                                    return (
                                        <div key={msg.id} className={`flex flex-col gap-1 ${isUser ? 'items-end' : 'items-start'}`}>
                                            <div
                                                className={`max-w-[90%] px-3.5 py-2.5 text-xs leading-relaxed break-words [overflow-wrap:anywhere] border ${
                                                    isUser
                                                        ? 'rounded-2xl rounded-tr-sm bg-[var(--og-accent-soft)] border-[var(--og-accent-border)] text-white'
                                                        : msg.isError
                                                            ? 'rounded-2xl rounded-tl-sm bg-[var(--og-err-soft)] border-[rgba(248,113,113,0.3)] text-[var(--og-err)]'
                                                            : 'rounded-2xl rounded-tl-sm bg-[var(--og-surface)] border-[var(--og-border)] text-[var(--og-text)]'
                                                }`}
                                            >
                                                {!isUser && (
                                                    <div className="flex items-center justify-between gap-3 mb-1">
                                                        <span className="text-[11px] font-semibold text-[var(--og-accent-text)]">MAX</span>
                                                        {msg.timestamp && (
                                                            <span className="text-[10px] text-[var(--og-text-dim)] tabular-nums">{msg.timestamp}</span>
                                                        )}
                                                    </div>
                                                )}
                                                <div className="whitespace-pre-wrap">{msg.text}</div>

                                                {msg.pendingTask && (
                                                    <div className="mt-2.5 p-2.5 rounded-xl border border-[rgba(245,158,11,0.34)] bg-[var(--og-warn-soft)] space-y-2">
                                                        <div className="text-[11px] font-semibold text-white flex items-center gap-1.5">
                                                            <Shield size={12} className="text-[var(--og-warn)]" />
                                                            Approval Required
                                                        </div>
                                                        {msg.pendingTask.stepDescription && (
                                                            <p className="text-[11px] text-[var(--og-text)]">{msg.pendingTask.stepDescription}</p>
                                                        )}
                                                        <div className="flex items-center gap-2">
                                                            <button
                                                                onClick={() => onApproveInline(msg.id, msg.pendingTask)}
                                                                className="og-btn-primary py-1 px-2.5 text-[11px]"
                                                            >
                                                                <Check size={12} /> Approve
                                                            </button>
                                                            <button
                                                                onClick={() => onCancelInline(msg.id, msg.pendingTask)}
                                                                className="og-btn-secondary py-1 px-2.5 text-[11px]"
                                                            >
                                                                <X size={12} /> Deny
                                                            </button>
                                                        </div>
                                                    </div>
                                                )}
                                            </div>
                                            {isUser && msg.timestamp && (
                                                <span className="text-[10px] text-[var(--og-text-dim)] px-1 tabular-nums">{msg.timestamp}</span>
                                            )}
                                        </div>
                                    );
                                })
                            )}
                        </div>
                    </aside>
                </div>
            )}
        </div>
    );
});

export default ConversationPanel;
