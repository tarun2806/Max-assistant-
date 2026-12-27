import React from 'react';
import { Sparkles, RefreshCw, Check, X, AlertTriangle, Shield } from 'lucide-react';

const ProactivePanel = ({
    status,
    insights,
    preview,
    setPreview,
    loading,
    error,
    onToggleEnabled,
    onEvaluate,
    onDismiss,
    onSnooze,
    onMarkUseful,
    onPreviewTask,
    onApproveInsightTask,
}) => {
    return (
        <div className="flex flex-col h-full overflow-y-auto custom-scrollbar p-5 gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="text-lg font-semibold text-white tracking-tight">Proactive Suggestions</h1>
                    <p className="text-xs text-[var(--og-text-muted)]">
                        Opt-in suggestions based on authorized local context. Nothing executes automatically.
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <button
                        disabled={loading || !status?.enabled}
                        onClick={onEvaluate}
                        className="og-btn-secondary"
                    >
                        <RefreshCw size={13} className={loading ? 'animate-spin' : ''} /> Evaluate Now
                    </button>
                    <button
                        onClick={onToggleEnabled}
                        className={status?.enabled ? 'og-btn-primary' : 'og-btn-secondary'}
                    >
                        <Sparkles size={13} />
                        {status?.enabled ? 'Enabled' : 'Off'}
                    </button>
                </div>
            </div>

            {error && (
                <div className="px-3.5 py-2.5 rounded-xl border border-[rgba(245,158,11,0.3)] bg-[var(--og-warn-soft)] text-xs text-[var(--og-warn)] flex items-center gap-2">
                    <AlertTriangle size={14} />
                    <span>{error}</span>
                </div>
            )}

            {!status?.enabled ? (
                <div className="og-card p-8 flex flex-col items-center justify-center text-center gap-3">
                    <div className="w-11 h-11 rounded-2xl flex items-center justify-center bg-white/[0.04] border border-[var(--og-border)] text-[var(--og-text-muted)]">
                        <Sparkles size={20} />
                    </div>
                    <div className="text-sm font-medium text-white">Proactive suggestions are off</div>
                    <p className="text-xs text-[var(--og-text-muted)] max-w-sm">
                        When enabled, MAX evaluates local context only on demand or under your rules, and always asks before executing tasks.
                    </p>
                    <button onClick={onToggleEnabled} className="og-btn-primary">
                        Enable Proactive Suggestions
                    </button>
                </div>
            ) : insights.length === 0 ? (
                <div className="og-card p-8 text-center text-xs text-[var(--og-text-muted)]">
                    No active suggestions right now. Click Evaluate Now to check authorized local context.
                </div>
            ) : (
                <div className="grid grid-cols-1 gap-3">
                    {insights.map((ins) => (
                        <div key={ins.insight_id} className="og-card p-4 space-y-2.5">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                                <div className="space-y-0.5 min-w-0">
                                    <h2 className="text-sm font-semibold text-white">{ins.title}</h2>
                                    <p className="text-xs text-[var(--og-text-muted)]">{ins.reason}</p>
                                </div>
                                <div className="flex items-center gap-1.5 shrink-0">
                                    <span className="og-pill tabular-nums">{Math.round((ins.confidence || 0) * 100)}%</span>
                                    <span className="og-pill uppercase text-[10px]">{ins.status}</span>
                                </div>
                            </div>
                            <div className="flex flex-wrap items-center gap-2 pt-1">
                                {ins.proposed_plan && !ins.linked_task_id && (
                                    <button onClick={() => onPreviewTask(ins.insight_id)} className="og-btn-primary py-1.5 px-3">
                                        Preview Plan
                                    </button>
                                )}
                                {ins.status === 'active' && (
                                    <>
                                        <button onClick={() => onMarkUseful(ins.insight_id)} className="og-btn-secondary py-1.5 px-3">
                                            Useful
                                        </button>
                                        <button onClick={() => onSnooze(ins.insight_id)} className="og-btn-secondary py-1.5 px-3">
                                            Snooze
                                        </button>
                                        <button onClick={() => onDismiss(ins.insight_id)} className="og-btn-danger py-1.5 px-3">
                                            Dismiss
                                        </button>
                                    </>
                                )}
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {preview && (
                <div className="og-card-strong p-4 border-[var(--og-accent-border)] space-y-3">
                    <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-[var(--og-accent-text)] flex items-center gap-1.5">
                            <Shield size={14} /> Plan Preview
                        </span>
                        <button
                            onClick={() => setPreview(null)}
                            aria-label="Close plan preview"
                            className="p-1 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
                        >
                            <X size={14} />
                        </button>
                    </div>
                    <div className="space-y-1.5">
                        {preview.steps?.map((st) => (
                            <div key={st.step_id} className="px-3 py-2 rounded-lg bg-white/[0.03] border border-[var(--og-border)] text-xs flex items-center justify-between gap-2">
                                <span className="font-mono text-white truncate">{st.tool_id}</span>
                                <span className="text-[11px] text-[var(--og-text-muted)] shrink-0">
                                    {st.risk_level}{st.requires_approval ? ' · Approval req' : ''}
                                </span>
                            </div>
                        ))}
                    </div>
                    <div className="flex items-center gap-2">
                        <button
                            disabled={!preview.ok}
                            onClick={() => onApproveInsightTask(preview.insight_id)}
                            className="og-btn-primary"
                        >
                            <Check size={13} /> Approve Task
                        </button>
                        <button onClick={() => setPreview(null)} className="og-btn-secondary">
                            Cancel
                        </button>
                    </div>
                </div>
            )}
        </div>
    );
};

export default ProactivePanel;
