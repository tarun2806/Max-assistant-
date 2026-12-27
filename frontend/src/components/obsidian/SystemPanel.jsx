import React from 'react';
import { Cpu, HardDrive, Battery, Activity, RefreshCw, AlertTriangle, AppWindow } from 'lucide-react';

const MetricCard = ({ icon, label, value, sub, percent, barColor }) => {
    const CardIcon = icon;
    return (
    <div className="og-card p-4 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-[var(--og-text-muted)] flex items-center gap-1.5">
                <CardIcon size={14} className="text-[var(--og-accent)]" />
                {label}
            </span>
        </div>
        <div className="text-xl font-semibold text-white tabular-nums tracking-tight">{value}</div>
        {typeof percent === 'number' && (
            <div className="h-1.5 rounded-full bg-white/[0.08] overflow-hidden">
                <div
                    className="h-full rounded-full transition-all duration-500"
                    style={{ width: `${Math.max(0, Math.min(100, percent))}%`, background: barColor }}
                />
            </div>
        )}
        {sub && <div className="text-[11px] text-[var(--og-text-dim)]">{sub}</div>}
    </div>
    );
};

const SystemPanel = ({
    sysOverview,
    localLlmStatus,
    notifPrefs,
    loading,
    error,
    onRefresh,
    onToggleMonitoring,
    onUpdateSystemPrefs,
    onUpdateNotifPrefs,
}) => {
    const cpu = sysOverview?.hardware?.cpu;
    const mem = sysOverview?.hardware?.memory;
    const storage = sysOverview?.hardware?.storage;
    const battery = sysOverview?.hardware?.battery;
    const apps = sysOverview?.applications;

    const memFreeGb = mem?.available ? (mem.available_bytes / 1073741824).toFixed(1) : null;
    const memPct = mem?.available && mem?.total_bytes
        ? Math.round(((mem.total_bytes - mem.available_bytes) / mem.total_bytes) * 100)
        : (typeof mem?.percent === 'number' ? Math.round(mem.percent) : undefined);

    return (
        <div className="flex flex-col h-full overflow-y-auto custom-scrollbar p-5 gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="text-lg font-semibold text-white tracking-tight">System Intelligence</h1>
                    <p className="text-xs text-[var(--og-text-muted)]">
                        Real local hardware measurements, active apps, and model runtime status.
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <button onClick={onRefresh} disabled={loading} className="og-btn-secondary">
                        <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
                        {loading ? 'Refreshing…' : 'Refresh'}
                    </button>
                    <button
                        onClick={onToggleMonitoring}
                        className={sysOverview?.monitoring_active ? 'og-btn-primary' : 'og-btn-secondary'}
                    >
                        <Activity size={13} />
                        {sysOverview?.monitoring_active ? 'Monitoring Live' : 'Start Monitoring'}
                    </button>
                </div>
            </div>

            {error && (
                <div className="px-3.5 py-2.5 rounded-xl border border-[rgba(245,158,11,0.3)] bg-[var(--og-warn-soft)] text-xs text-[var(--og-warn)] flex items-center gap-2">
                    <AlertTriangle size={14} />
                    <span>{error}</span>
                </div>
            )}

            {sysOverview ? (
                <>
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                        <MetricCard
                            icon={Cpu}
                            label="CPU Load"
                            value={cpu?.available ? `${cpu.percent}%` : 'Unavailable'}
                            percent={cpu?.available ? cpu.percent : undefined}
                            barColor="var(--og-accent)"
                            sub={cpu?.available ? 'Live utilization' : 'Sensor unavailable'}
                        />
                        <MetricCard
                            icon={Activity}
                            label="Memory"
                            value={memFreeGb !== null ? `${memFreeGb} GB free` : 'Unavailable'}
                            percent={memPct}
                            barColor="var(--og-info)"
                            sub={memPct !== undefined ? `${memPct}% used` : 'Physical RAM'}
                        />
                        <MetricCard
                            icon={HardDrive}
                            label="Storage"
                            value={storage?.available ? `${storage.free_percent}% free` : 'Unavailable'}
                            percent={storage?.available ? 100 - storage.free_percent : undefined}
                            barColor="var(--og-ok)"
                            sub={storage?.available ? 'Local volume' : 'Unavailable'}
                        />
                        <MetricCard
                            icon={Battery}
                            label="Battery"
                            value={battery?.available ? `${battery.percent}%` : 'No Battery'}
                            percent={battery?.available ? battery.percent : undefined}
                            barColor={battery?.available && battery.percent < 20 ? 'var(--og-err)' : 'var(--og-ok)'}
                            sub={battery?.available ? (battery.charging ? 'Charging · AC' : 'On battery') : 'Desktop / AC'}
                        />
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                        {/* Local LLM Runtime */}
                        <div className="og-card p-4 space-y-3">
                            <div className="flex items-center justify-between">
                                <h2 className="text-sm font-semibold text-white">Local Inference Runtime</h2>
                                <span
                                    className={`og-pill border text-[11px] ${
                                        localLlmStatus?.model_loaded
                                            ? 'bg-[var(--og-ok-soft)] text-[var(--og-ok)] border-[rgba(52,211,153,0.28)]'
                                            : 'text-[var(--og-text-muted)]'
                                    }`}
                                >
                                    {localLlmStatus?.model_loaded ? 'Loaded' : 'Unloaded'}
                                </span>
                            </div>
                            {localLlmStatus ? (
                                <div className="space-y-2 text-xs">
                                    <div className="flex justify-between gap-2 py-1 border-b border-[var(--og-border)]">
                                        <span className="text-[var(--og-text-muted)]">Model</span>
                                        <span className="text-white font-mono truncate max-w-[220px]">{localLlmStatus.model_name || 'None'}</span>
                                    </div>
                                    <div className="flex justify-between gap-2 py-1 border-b border-[var(--og-border)]">
                                        <span className="text-[var(--og-text-muted)]">Power / Thermal</span>
                                        <span className="text-white">
                                            {localLlmStatus.power_source || 'unknown'} / {localLlmStatus.thermal_status || 'unavailable'}
                                        </span>
                                    </div>
                                    <div className="flex justify-between gap-2 py-1">
                                        <span className="text-[var(--og-text-muted)]">Threads / Process RSS</span>
                                        <span className="text-white tabular-nums font-mono">
                                            {localLlmStatus.n_threads ?? '-'}t / {localLlmStatus.process_rss_mb ?? '-'} MB
                                        </span>
                                    </div>
                                    {(localLlmStatus.throttled || localLlmStatus.last_error) && (
                                        <div className="p-2.5 rounded-lg bg-[var(--og-warn-soft)] border border-[rgba(245,158,11,0.28)] text-[11px] text-[var(--og-warn)]">
                                            {localLlmStatus.throttle_reason || localLlmStatus.last_error}
                                        </div>
                                    )}
                                </div>
                            ) : (
                                <div className="text-xs text-[var(--og-text-muted)]">Local LLM runtime status unavailable.</div>
                            )}
                        </div>

                        {/* Running Applications */}
                        <div className="og-card p-4 space-y-3">
                            <div className="flex items-center justify-between">
                                <h2 className="text-sm font-semibold text-white flex items-center gap-1.5">
                                    <AppWindow size={14} className="text-[var(--og-accent)]" />
                                    Applications
                                </h2>
                                <span className="text-xs text-[var(--og-text-muted)] tabular-nums">
                                    {apps?.running_count ?? 0} running
                                </span>
                            </div>

                            <div className="flex items-center justify-between text-xs py-1.5 border-b border-[var(--og-border)]">
                                <span className="text-[var(--og-text-muted)]">Active Window</span>
                                <span className="text-white truncate max-w-[200px]">
                                    {apps?.available ? (apps.frontmost?.name || 'None') : (apps?.error || 'Disabled')}
                                </span>
                            </div>

                            {apps?.window_titles_enabled && apps?.window_titles_permitted === false && (
                                <div className="text-[11px] text-[var(--og-warn)] bg-[var(--og-warn-soft)] border border-[rgba(245,158,11,0.25)] rounded-lg px-2.5 py-2">
                                    {apps.permission_note || 'Screen Recording permission required for window titles.'}
                                </div>
                            )}

                            <div className="max-h-36 overflow-y-auto custom-scrollbar space-y-1">
                                {(apps?.running || []).length === 0 ? (
                                    <div className="text-xs text-[var(--og-text-dim)] py-2">No application metadata available.</div>
                                ) : (
                                    apps.running.map((app) => (
                                        <div
                                            key={app.pid || app.name}
                                            className="flex items-center justify-between px-2.5 py-1.5 rounded-lg bg-white/[0.025] text-xs"
                                        >
                                            <span className="text-[var(--og-text)] truncate">{app.name}</span>
                                            <span className={`text-[11px] ${app.is_active ? 'text-[var(--og-accent-text)] font-medium' : 'text-[var(--og-text-dim)]'}`}>
                                                {app.is_active ? 'Active' : 'Background'}
                                            </span>
                                        </div>
                                    ))
                                )}
                            </div>
                        </div>
                    </div>

                    {/* Preferences & Recent Events */}
                    <div className="flex flex-wrap items-center gap-2">
                        <button
                            onClick={() => onUpdateSystemPrefs({ window_titles_enabled: !sysOverview.preferences?.window_titles_enabled })}
                            className="og-btn-secondary"
                        >
                            Window Titles: {sysOverview.preferences?.window_titles_enabled ? 'On' : 'Off'}
                        </button>
                        <button
                            onClick={() => onUpdateNotifPrefs({ enabled: !notifPrefs?.enabled })}
                            className="og-btn-secondary"
                        >
                            Local Alerts: {notifPrefs?.enabled ? 'On' : 'Off'}
                        </button>
                    </div>

                    {Array.isArray(sysOverview.recent_events) && sysOverview.recent_events.length > 0 && (
                        <div className="og-card p-4 space-y-2">
                            <h2 className="text-xs font-semibold uppercase tracking-wider text-[var(--og-text-muted)]">Recent Events</h2>
                            <div className="space-y-1.5">
                                {sysOverview.recent_events.slice(0, 6).map((ev) => (
                                    <div key={ev.event_id} className="flex items-center justify-between gap-3 text-xs py-1 border-b border-[var(--og-border)] last:border-0">
                                        <span className="text-[var(--og-text)] truncate">{ev.summary}</span>
                                        <span className="text-[11px] uppercase text-[var(--og-text-dim)] shrink-0">{ev.severity}</span>
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </>
            ) : (
                <div className="og-card p-8 text-center text-xs text-[var(--og-text-muted)]">
                    No system snapshot loaded yet. Click Refresh to read live metrics from your Mac.
                </div>
            )}
        </div>
    );
};

export default SystemPanel;
