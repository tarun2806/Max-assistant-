import React from 'react';
import { Video, VideoOff, Eye, Camera, Image as ImageIcon, Sparkles, X, AlertTriangle } from 'lucide-react';

const VisionPanel = ({
    videoRef,
    isCameraActive,
    onToggleCamera,
    inspecting,
    followMe,
    vlmBadge,
    onToggleFollow,
    onInspectCamera,
    previewUrl,
    visionLoading,
    visionError,
    visionResult,
    onSelectImage,
    onScreenshot,
    onAnalyze,
    onClearImage,
}) => {
    return (
        <div className="flex flex-col h-full overflow-y-auto custom-scrollbar p-5 gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="text-lg font-semibold text-white tracking-tight">Live Vision</h1>
                    <p className="text-xs text-[var(--og-text-muted)]">
                        Explicit, local-only camera and image analysis. Camera never activates automatically.
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    {vlmBadge && (
                        <span className="og-pill text-[var(--og-accent-text)] border-[var(--og-accent-border)] bg-[var(--og-accent-soft)]">
                            {vlmBadge === 'VLM' ? 'Local VLM' : vlmBadge === 'OCR' ? 'Apple Vision OCR' : 'Throttled'}
                        </span>
                    )}
                    <button
                        onClick={onToggleCamera}
                        className={isCameraActive ? 'og-btn-danger' : 'og-btn-primary'}
                    >
                        {isCameraActive ? <VideoOff size={14} /> : <Video size={14} />}
                        {isCameraActive ? 'Stop Camera' : 'Activate Camera'}
                    </button>
                </div>
            </div>

            {/* Main Camera Stage */}
            <div className="og-card overflow-hidden flex flex-col">
                <div className="relative aspect-video max-h-[380px] bg-black/70 flex items-center justify-center">
                    {isCameraActive ? (
                        <video ref={videoRef} autoPlay playsInline muted className="w-full h-full object-cover" />
                    ) : (
                        <div className="flex flex-col items-center justify-center text-center gap-3 p-6">
                            <div className="w-12 h-12 rounded-2xl flex items-center justify-center bg-white/[0.05] border border-[var(--og-border)] text-[var(--og-text-muted)]">
                                <VideoOff size={22} />
                            </div>
                            <div className="space-y-1">
                                <div className="text-sm font-medium text-white">Camera is on standby</div>
                                <p className="text-xs text-[var(--og-text-muted)] max-w-xs">
                                    Activate the camera to ask MAX about objects, screens, or scenes right in front of you.
                                </p>
                            </div>
                            <button onClick={onToggleCamera} className="og-btn-primary">
                                <Video size={14} /> Turn On Camera
                            </button>
                        </div>
                    )}

                    {isCameraActive && (
                        <div className="absolute top-3 left-3 flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-black/65 backdrop-blur-md border border-white/10 text-[11px] font-medium text-white">
                            <span className="w-2 h-2 rounded-full bg-[var(--og-err)] animate-pulse" />
                            <span>Live</span>
                        </div>
                    )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-t border-[var(--og-border)] bg-white/[0.015]">
                    <div className="flex items-center gap-2 flex-wrap">
                        <button
                            onClick={onInspectCamera}
                            disabled={!isCameraActive || inspecting}
                            className="og-btn-primary"
                        >
                            <Eye size={14} />
                            {inspecting ? 'Analyzing Frame…' : 'What do you see?'}
                        </button>
                        <button
                            onClick={onToggleFollow}
                            disabled={!isCameraActive}
                            className={`og-btn-secondary ${followMe ? 'border-[var(--og-accent-border)] text-[var(--og-accent-text)] bg-[var(--og-accent-soft)]' : ''}`}
                        >
                            <Sparkles size={14} />
                            Follow Scene: {followMe ? 'On' : 'Off'}
                        </button>
                    </div>
                    <span className="text-[11px] text-[var(--og-text-dim)]">
                        {followMe ? 'Motion-gated every 5s' : 'On-demand snapshots only'}
                    </span>
                </div>
            </div>

            {/* Screenshot & Image Upload */}
            <div className="og-card p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <h2 className="text-sm font-semibold text-white">Image &amp; Screen Analysis</h2>
                        <p className="text-xs text-[var(--og-text-muted)]">Analyze a screenshot or local image file with Apple Vision OCR &amp; local VLM.</p>
                    </div>
                    <div className="flex items-center gap-2">
                        <button onClick={onSelectImage} className="og-btn-secondary">
                            <ImageIcon size={14} /> Choose Image
                        </button>
                        <button onClick={onScreenshot} className="og-btn-secondary">
                            <Camera size={14} /> Capture Screen
                        </button>
                    </div>
                </div>

                {visionError && (
                    <div className="px-3 py-2 rounded-lg border border-[rgba(245,158,11,0.3)] bg-[var(--og-warn-soft)] text-xs text-[var(--og-warn)] flex items-center gap-2">
                        <AlertTriangle size={13} />
                        <span>{visionError}</span>
                    </div>
                )}

                {previewUrl && (
                    <div className="flex flex-wrap items-center gap-3 p-3 rounded-xl bg-white/[0.03] border border-[var(--og-border)]">
                        <img src={previewUrl} alt="Selected visual input" className="h-20 w-20 rounded-lg border border-[var(--og-border)] object-cover" />
                        <div className="flex-1 min-w-0 space-y-1">
                            <div className="text-xs font-medium text-white">Ready for local analysis</div>
                            <p className="text-[11px] text-[var(--og-text-muted)]">Image stays on this Mac and is processed locally.</p>
                        </div>
                        <div className="flex items-center gap-2">
                            <button onClick={onAnalyze} disabled={visionLoading} className="og-btn-primary">
                                {visionLoading ? 'Analyzing…' : 'Analyze Image'}
                            </button>
                            <button onClick={onClearImage} aria-label="Clear selected image" className="og-btn-secondary p-2">
                                <X size={14} />
                            </button>
                        </div>
                    </div>
                )}

                {visionResult && (visionResult.description || visionResult.ocr_text) && (
                    <div className="p-3.5 rounded-xl bg-white/[0.03] border border-[var(--og-border)] space-y-2">
                        <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--og-accent-text)]">Analysis Result</div>
                        {visionResult.description && (
                            <p className="text-xs leading-relaxed text-white">{visionResult.description}</p>
                        )}
                        {visionResult.ocr_text && (
                            <pre className="text-[11px] font-mono text-[var(--og-text-muted)] whitespace-pre-wrap bg-black/30 p-2.5 rounded-lg border border-[var(--og-border)]">
                                {visionResult.ocr_text}
                            </pre>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
};

export default VisionPanel;
