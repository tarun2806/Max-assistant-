import React, { memo } from 'react';
import {
    MessageSquare, Mic, MicOff, Camera, Video, VideoOff, Image as ImageIcon,
    Send, Shield, Check, X, Lock
} from 'lucide-react';

const ChatSidebar = memo(({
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
}) => {
    const handleKeyDown = (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            onSend(inputText);
        }
    };

    return (
        <div className="flex flex-col h-full w-full min-h-0">
            {/* Header */}
            <div className="flex items-center justify-between px-1 pb-2.5 mb-2 border-b border-[var(--og-border)] shrink-0">
                <div className="flex items-center gap-2">
                    <MessageSquare size={14} className="text-[var(--og-accent)]" />
                    <span className="text-xs font-semibold text-white">Chat</span>
                </div>
                <span className="text-[11px] text-[var(--og-text-dim)] tabular-nums">
                    {messages.length > 0 ? `${messages.length} msg` : 'Local'}
                </span>
            </div>

            {/* Scrollable Messages */}
            <div ref={scrollRef} className="flex-1 overflow-y-auto custom-scrollbar pr-1 space-y-2.5 min-h-0">
                {messages.length === 0 ? (
                    <div className="h-full flex flex-col items-center justify-center text-center gap-2 px-4 py-8">
                        <div className="w-9 h-9 rounded-xl flex items-center justify-center bg-white/[0.04] border border-[var(--og-border)] text-[var(--og-ok)]">
                            <Lock size={15} />
                        </div>
                        <div className="text-xs font-medium text-white">Start a conversation</div>
                        <p className="text-[11px] leading-relaxed text-[var(--og-text-muted)]">
                            Messages stay private and local on your Mac.
                        </p>
                    </div>
                ) : (
                    messages.map((msg) => {
                        const isUser = msg.sender === 'user';
                        return (
                            <div key={msg.id} className={`flex flex-col gap-1 ${isUser ? 'items-end' : 'items-start'}`}>
                                <div
                                    className={`max-w-[92%] px-3 py-2 text-xs leading-relaxed break-words [overflow-wrap:anywhere] border ${
                                        isUser
                                            ? 'rounded-2xl rounded-tr-sm bg-[var(--og-accent-soft)] border-[var(--og-accent-border)] text-white'
                                            : msg.isError
                                                ? 'rounded-2xl rounded-tl-sm bg-[var(--og-err-soft)] border-[rgba(248,113,113,0.3)] text-[var(--og-err)]'
                                                : 'rounded-2xl rounded-tl-sm bg-[var(--og-surface)] border-[var(--og-border)] text-[var(--og-text)]'
                                    }`}
                                >
                                    {!isUser && (
                                        <div className="flex items-center justify-between gap-3 mb-0.5">
                                            <span className="text-[10px] font-semibold text-[var(--og-accent-text)]">MAX</span>
                                            {msg.timestamp && (
                                                <span className="text-[10px] text-[var(--og-text-dim)] tabular-nums">{msg.timestamp}</span>
                                            )}
                                        </div>
                                    )}
                                    <div className="whitespace-pre-wrap">{msg.text}</div>

                                    {msg.pendingTask && (
                                        <div className="mt-2 p-2 rounded-xl border border-[rgba(245,158,11,0.34)] bg-[var(--og-warn-soft)] space-y-1.5">
                                            <div className="text-[11px] font-semibold text-white flex items-center gap-1.5">
                                                <Shield size={12} className="text-[var(--og-warn)]" />
                                                Approval Required
                                            </div>
                                            {msg.pendingTask.stepDescription && (
                                                <p className="text-[11px] text-[var(--og-text)]">{msg.pendingTask.stepDescription}</p>
                                            )}
                                            <div className="flex items-center gap-1.5">
                                                <button
                                                    onClick={() => onApproveInline(msg.id, msg.pendingTask)}
                                                    className="og-btn-primary py-1 px-2 text-[11px]"
                                                >
                                                    <Check size={11} /> Approve
                                                </button>
                                                <button
                                                    onClick={() => onCancelInline(msg.id, msg.pendingTask)}
                                                    className="og-btn-secondary py-1 px-2 text-[11px]"
                                                >
                                                    <X size={11} /> Deny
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

            {/* Selected Image Preview */}
            {(previewUrl || visionError || (visionResult && (visionResult.ocr_text || visionResult.description))) && (
                <div className="mt-2 px-2.5 py-2 rounded-xl bg-[var(--og-surface)] border border-[var(--og-border)] flex flex-wrap items-center gap-2 shrink-0">
                    {previewUrl && (
                        <>
                            <img src={previewUrl} alt="Selected visual input" className="h-8 w-8 rounded-md border border-[var(--og-border)] object-cover" />
                            <button onClick={onAnalyze} disabled={visionLoading} className="og-btn-primary py-1 px-2 text-[11px]">
                                {visionLoading ? 'Analyzing…' : 'Analyze'}
                            </button>
                            <button onClick={onClearImage} aria-label="Clear selected image" className="p-1 text-[var(--og-text-muted)] hover:text-white cursor-pointer">
                                <X size={13} />
                            </button>
                        </>
                    )}
                    {visionError && <span className="text-[11px] text-[var(--og-warn)]">{visionError}</span>}
                    {!previewUrl && visionResult && (visionResult.ocr_text || visionResult.description) && (
                        <span className="text-[11px] text-[var(--og-text-muted)] truncate">
                            {visionResult.description || `OCR: ${visionResult.ocr_text}`}
                        </span>
                    )}
                </div>
            )}

            {/* Anchored Composer inside Left Chat */}
            <div className="mt-2.5 pt-2.5 border-t border-[var(--og-border)] space-y-2 shrink-0">
                <div className="flex items-center gap-1.5 rounded-xl border border-[var(--og-border-strong)] bg-[rgba(8,10,14,0.7)] px-2.5 py-1.5">
                    <input
                        ref={inputRef}
                        id="max-composer-input"
                        name="max-composer-input"
                        type="text"
                        value={inputText}
                        onChange={(e) => setInputText(e.target.value)}
                        onKeyDown={handleKeyDown}
                        placeholder={isMicActive ? 'Listening…' : 'Message MAX…'}
                        aria-label="Message MAX"
                        className="flex-1 min-w-0 bg-transparent text-xs text-white placeholder:text-[var(--og-text-dim)] outline-none py-1"
                    />
                    <button
                        onClick={() => onSend(inputText)}
                        disabled={!inputText.trim()}
                        aria-label="Send message"
                        className="og-btn-primary p-1.5 rounded-lg"
                    >
                        <Send size={13} />
                    </button>
                </div>

                <div className="flex items-center justify-between gap-1">
                    <div className="flex items-center gap-1">
                        <button
                            onClick={onSelectImage}
                            aria-label="Upload image for local analysis"
                            title="Attach image"
                            className="p-1.5 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
                        >
                            <ImageIcon size={14} />
                        </button>
                        <button
                            onClick={onScreenshot}
                            aria-label="Capture screenshot"
                            title="Capture screenshot"
                            className="p-1.5 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
                        >
                            <Camera size={14} />
                        </button>
                        <button
                            onClick={onCamToggle}
                            aria-label={isCameraActive ? 'Turn camera off' : 'Turn camera on'}
                            title={isCameraActive ? 'Camera on' : 'Activate camera'}
                            className={`p-1.5 rounded-lg cursor-pointer ${
                                isCameraActive ? 'bg-[var(--og-ok-soft)] text-[var(--og-ok)]' : 'text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06]'
                            }`}
                        >
                            {isCameraActive ? <Video size={14} /> : <VideoOff size={14} />}
                        </button>
                    </div>

                    <div className="flex items-center gap-1.5">
                        <span className="text-[10px] font-mono text-[var(--og-text-dim)]">⌘K</span>
                        <button
                            onClick={onMicToggle}
                            aria-label={isMicActive ? 'Stop microphone' : 'Start microphone'}
                            title={isMicActive ? 'Stop listening' : 'Speak'}
                            className={`p-1.5 rounded-lg border transition-all cursor-pointer ${
                                isMicActive
                                    ? 'bg-[var(--og-err)] text-white border-red-400 animate-pulse'
                                    : 'bg-[var(--og-accent-soft)] border-[var(--og-accent-border)] text-[var(--og-accent-text)]'
                            }`}
                        >
                            {isMicActive ? <Mic size={14} /> : <MicOff size={14} />}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
});

export default ChatSidebar;
