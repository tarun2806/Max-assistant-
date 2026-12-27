import React, { useContext } from 'react';
import { Video, VideoOff, Eye, Sparkles, Database, Shield, Activity } from 'lucide-react';
import { PerformanceContext } from '../../state/PerformanceContext';

const RightInspector = ({
    videoRef,
    isCameraActive,
    inspecting,
    followMe,
    vlmBadge,
    onToggleCamera,
    onToggleFollow,
    onInspectCamera,
    sysOverview,
    memoryStatus,
    activeTask,
    onOpenSection,
}) => {
    const { telemetry } = useContext(PerformanceContext);
    const battery = sysOverview?.hardware?.battery;
    const apps = sysOverview?.applications?.running || [];

    return (
        <>
            {/* Live Camera Preview */}
            <div className="og-card p-3 space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-white flex items-center gap-1.5">
                        <Eye size={13} className="text-[var(--og-accent)]" />
                        Live Vision
                    </span>
                    <div className="flex items-center gap-1.5">
                        {vlmBadge && (
                            <span className="px-1.5 py-0.5 rounded bg-white/[0.06] text-[10px] font-medium text-[var(--og-accent-text)]">
                                {vlmBadge}
                            </span>
                        )}
                        <span className={`text-[11px] ${isCameraActive ? 'text-[var(--og-ok)]' : 'text-[var(--og-text-dim)]'}`}>
                            {isCameraActive ? 'Live' : 'Standby'}
                        </span>
                    </div>
                </div>

                <div className="relative h-28 rounded-xl overflow-hidden border border-[var(--og-border)] bg-black/55 flex items-center justify-center">
                    {isCameraActive ? (
                        <video ref={videoRef} autoPlay playsInline muted className="w-full h-full object-cover" />
                    ) : (
                        <div className="flex flex-col items-center justify-center gap-1.5 text-center px-3">
                            <VideoOff size={18} className="text-[var(--og-text-dim)]" />
                            <span className="text-[11px] text-[var(--og-text-muted)]">Camera off</span>
                        </div>
                    )}
                </div>

                <div className="flex items-center gap-1.5">
                    <button
                        onClick={onToggleCamera}
                        className={`flex-1 py-1.5 text-[11px] ${isCameraActive ? 'og-btn-danger' : 'og-btn-secondary'}`}
                    >
                        {isCameraActive ? <VideoOff size={12} /> : <Video size={12} />}
                        {isCameraActive ? 'Stop' : 'Start Camera'}
                    </button>
                    {isCameraActive && (
                        <>
                            <button
                                onClick={onInspectCamera}
                                disabled={inspecting}
                                className="og-btn-primary py-1.5 px-2.5 text-[11px]"
                            >
                                {inspecting ? '…' : 'Ask'}
                            </button>
                            <button
                                onClick={onToggleFollow}
                                title="Toggle motion-gated scene following"
                                className={`og-btn-secondary py-1.5 px-2 text-[11px] ${
                                    followMe ? 'border-[var(--og-accent-border)] text-[var(--og-accent-text)] bg-[var(--og-accent-soft)]' : ''
                                }`}
                            >
                                <Sparkles size={12} />
                            </button>
                        </>
                    )}
                </div>
            </div>

            {/* Real Telemetry Snapshot */}
            <div className="og-card p-3 space-y-2.5">
                <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-white flex items-center gap-1.5">
                        <Activity size={13} className="text-[var(--og-accent)]" />
                        System
                    </span>
                    <button
                        onClick={() => onOpenSection('SYSTEM')}
                        className="text-[11px] text-[var(--og-text-muted)] hover:text-white cursor-pointer"
                    >
                        Details
                    </button>
                </div>

                <div className="space-y-2.5 text-xs">
                    <div>
                        <div className="flex justify-between mb-1">
                            <span className="text-[var(--og-text-muted)]">CPU Load</span>
                            <span className="tabular-nums font-mono text-white">{telemetry.cpu}%</span>
                        </div>
                        <div className="h-1.5 rounded-full bg-white/[0.08] overflow-hidden">
                            <div
                                className="h-full rounded-full transition-all duration-500"
                                style={{ width: `${Math.min(100, Math.max(0, telemetry.cpu))}%`, background: 'var(--og-accent)' }}
                            />
                        </div>
                    </div>
                    <div>
                        <div className="flex justify-between mb-1">
                            <span className="text-[var(--og-text-muted)]">RAM Usage</span>
                            <span className="tabular-nums font-mono text-white">{telemetry.ram}%</span>
                        </div>
                        <div className="h-1.5 rounded-full bg-white/[0.08] overflow-hidden">
                            <div
                                className="h-full rounded-full transition-all duration-500"
                                style={{ width: `${Math.min(100, Math.max(0, telemetry.ram))}%`, background: 'var(--og-info)' }}
                            />
                        </div>
                    </div>
                    {battery?.available && (
                        <div className="flex justify-between pt-2 border-t border-[var(--og-border)]">
                            <span className="text-[var(--og-text-muted)]">Battery</span>
                            <span className="tabular-nums font-mono text-[var(--og-ok)]">
                                {battery.percent}%{battery.charging ? ' · AC' : ''}
                            </span>
                        </div>
                    )}
                </div>
            </div>

            {/* Active Task / Approval Status */}
            <button
                onClick={() => onOpenSection('TASKS')}
                className="og-card p-3 text-left space-y-1.5 hover:bg-[var(--og-surface-hover)] transition-colors cursor-pointer"
            >
                <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-white flex items-center gap-1.5">
                        <Shield size={13} className={activeTask?.status === 'awaiting_approval' ? 'text-[var(--og-warn)]' : 'text-[var(--og-ok)]'} />
                        Tasks
                    </span>
                    <span className={`text-[11px] ${activeTask?.status === 'awaiting_approval' ? 'text-[var(--og-warn)] font-medium' : 'text-[var(--og-text-dim)]'}`}>
                        {activeTask ? activeTask.status.replace(/_/g, ' ') : 'Idle'}
                    </span>
                </div>
                <p className="text-[11px] text-[var(--og-text-muted)] truncate">
                    {activeTask ? activeTask.goal : 'All actions require approval'}
                </p>
            </button>

            {/* Memory Status */}
            <button
                onClick={() => onOpenSection('MEMORY')}
                className="og-card p-3 text-left flex items-center justify-between gap-2 hover:bg-[var(--og-surface-hover)] transition-colors cursor-pointer"
            >
                <span className="text-xs font-medium text-white flex items-center gap-1.5">
                    <Database size={13} className="text-[var(--og-accent)]" />
                    Memory
                </span>
                <span className="text-[11px] text-[var(--og-text-muted)]">
                    {memoryStatus?.enabled ? (memoryStatus.encrypted ? 'On · AES' : 'On') : 'Off'}
                </span>
            </button>

            {/* Running Apps Snapshot */}
            {apps.length > 0 && (
                <div className="og-card p-3 space-y-2">
                    <div className="text-[11px] font-semibold text-[var(--og-text-muted)]">Active Apps</div>
                    <div className="space-y-1">
                        {apps.slice(0, 4).map((app) => (
                            <div key={app.pid || app.name} className="flex items-center justify-between text-[11px] gap-2">
                                <span className="text-[var(--og-text)] truncate">{app.name}</span>
                                <span className={app.is_active ? 'text-[var(--og-accent-text)]' : 'text-[var(--og-text-dim)]'}>
                                    {app.is_active ? 'Active' : 'Idle'}
                                </span>
                            </div>
                        ))}
                    </div>
                </div>
            )}
        </>
    );
};

export default RightInspector;
