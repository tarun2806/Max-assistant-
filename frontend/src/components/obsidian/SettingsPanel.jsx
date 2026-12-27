import React from 'react';
import { Shield, Lock, BookOpen, Cpu } from 'lucide-react';

const ToggleRow = ({ title, description, active, onLabel = 'On', offLabel = 'Off', onToggle }) => (
    <div className="flex items-center justify-between gap-4 py-3 border-b border-[var(--og-border)] last:border-0">
        <div className="space-y-0.5 min-w-0">
            <div className="text-xs font-semibold text-white">{title}</div>
            <p className="text-[11px] text-[var(--og-text-muted)] leading-relaxed">{description}</p>
        </div>
        <button
            onClick={onToggle}
            role="switch"
            aria-checked={Boolean(active)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors shrink-0 cursor-pointer ${
                active
                    ? 'bg-[var(--og-accent-soft)] border-[var(--og-accent-border)] text-[var(--og-accent-text)]'
                    : 'bg-[var(--og-surface)] border-[var(--og-border)] text-[var(--og-text-muted)] hover:text-white'
            }`}
        >
            {active ? onLabel : offLabel}
        </button>
    </div>
);

const SettingsPanel = ({
    memoryStatus,
    proactiveStatus,
    sysOverview,
    notifPrefs,
    localLlmStatus,
    onToggleMemory,
    onToggleProactive,
    onToggleMonitoring,
    onToggleWindowTitles,
    onToggleNotifications,
    onOpenOnboarding,
}) => {
    return (
        <div className="flex flex-col h-full overflow-y-auto custom-scrollbar p-5 gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="text-lg font-semibold text-white tracking-tight">Settings &amp; Permissions</h1>
                    <p className="text-xs text-[var(--og-text-muted)]">
                        Real privacy controls and local runtime configuration. Changes apply immediately.
                    </p>
                </div>
                <button onClick={onOpenOnboarding} className="og-btn-secondary">
                    <BookOpen size={13} /> Welcome Guide
                </button>
            </div>

            {/* Privacy & Capabilities */}
            <div className="og-card px-4 py-1">
                <ToggleRow
                    title="Personal Memory"
                    description="Store user-approved facts locally with AES encryption. Off by default."
                    active={memoryStatus?.enabled}
                    onToggle={onToggleMemory}
                />
                <ToggleRow
                    title="Proactive Suggestions"
                    description="Evaluate authorized local context for suggestions. Never auto-executes tasks."
                    active={proactiveStatus?.enabled}
                    onToggle={onToggleProactive}
                />
                <ToggleRow
                    title="System Monitoring"
                    description="Periodically sample real CPU, memory, storage, and battery readings locally."
                    active={sysOverview?.monitoring_active}
                    onLabel="Live"
                    offLabel="Off"
                    onToggle={onToggleMonitoring}
                />
                <ToggleRow
                    title="Window Titles (Opt-In)"
                    description="Read active window titles when Screen Recording permission is granted."
                    active={sysOverview?.preferences?.window_titles_enabled}
                    onToggle={onToggleWindowTitles}
                />
                <ToggleRow
                    title="Local Notifications"
                    description="Allow local desktop alerts for important events and approvals."
                    active={notifPrefs?.enabled}
                    onToggle={onToggleNotifications}
                />
            </div>

            {/* Local Policy & Model */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="og-card p-4 space-y-2">
                    <div className="flex items-center gap-2 text-xs font-semibold text-white">
                        <Lock size={14} className="text-[var(--og-ok)]" />
                        Inference Policy
                    </div>
                    <div className="text-sm font-semibold text-[var(--og-ok)]">LOCAL_ONLY</div>
                    <p className="text-[11px] leading-relaxed text-[var(--og-text-muted)]">
                        Prompts, audio, screenshots, and memory are never transmitted to external cloud AI services.
                    </p>
                </div>

                <div className="og-card p-4 space-y-2">
                    <div className="flex items-center gap-2 text-xs font-semibold text-white">
                        <Cpu size={14} className="text-[var(--og-accent)]" />
                        Loaded Text Model
                    </div>
                    <div className="text-xs font-mono text-white truncate">
                        {localLlmStatus?.model_name || 'Not loaded yet'}
                    </div>
                    <p className="text-[11px] leading-relaxed text-[var(--og-text-muted)]">
                        {localLlmStatus?.model_loaded
                            ? `Active on CPU (${localLlmStatus.n_threads ?? '-'} threads, ${localLlmStatus.process_rss_mb ?? '-'} MB RSS).`
                            : 'Model loads on demand to preserve macOS memory and battery.'}
                    </p>
                </div>
            </div>

            {/* macOS Permissions Guidance */}
            <div className="og-card p-4 space-y-2.5">
                <div className="flex items-center gap-2 text-xs font-semibold text-white">
                    <Shield size={14} className="text-[var(--og-accent)]" />
                    macOS Privacy &amp; Security Permissions
                </div>
                <p className="text-xs leading-relaxed text-[var(--og-text-muted)]">
                    MAX cannot modify macOS TCC permissions automatically. Grant or revoke access anytime in
                    <span className="text-white font-medium"> System Settings → Privacy &amp; Security</span>:
                </p>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                    {[
                        { name: 'Microphone', note: 'Required only for voice commands' },
                        { name: 'Camera', note: 'Required only for Live Vision' },
                        { name: 'Screen Recording', note: 'Required for screenshots & window titles' },
                        { name: 'Accessibility', note: 'Required for approved UI automation' },
                    ].map((p) => (
                        <div key={p.name} className="p-2.5 rounded-lg bg-white/[0.03] border border-[var(--og-border)]">
                            <div className="font-medium text-white">{p.name}</div>
                            <div className="text-[11px] text-[var(--og-text-dim)]">{p.note}</div>
                        </div>
                    ))}
                </div>
            </div>
        </div>
    );
};

export default SettingsPanel;
