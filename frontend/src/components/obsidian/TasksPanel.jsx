import React from 'react';
import { Play, Shield, Check, X, RefreshCw, AlertTriangle, ListChecks } from 'lucide-react';

const statusBadgeStyle = (status) => {
    switch (status) {
        case 'completed':
            return 'bg-[var(--og-ok-soft)] text-[var(--og-ok)] border-[rgba(52,211,153,0.28)]';
        case 'awaiting_approval':
            return 'bg-[var(--og-warn-soft)] text-[var(--og-warn)] border-[rgba(245,158,11,0.34)]';
        case 'running':
            return 'bg-[var(--og-info-soft)] text-[var(--og-info)] border-[rgba(110,168,254,0.3)]';
        case 'failed':
        case 'cancelled':
            return 'bg-[var(--og-err-soft)] text-[var(--og-err)] border-[rgba(248,113,113,0.3)]';
        default:
            return 'bg-white/[0.04] text-[var(--og-text-muted)] border-[var(--og-border)]';
    }
};

const TasksPanel = ({
    activeTask,
    loading,
    error,
    taskInput,
    setTaskInput,
    onCreateTask,
    onRefreshTasks,
    onApproveTask,
    onCancelTask,
}) => {
    const handleSubmit = async (e) => {
        e.preventDefault();
        if (!taskInput.trim() || loading) return;
        const created = await onCreateTask(taskInput);
        if (created) setTaskInput('');
    };

    return (
        <div className="flex flex-col h-full overflow-y-auto custom-scrollbar p-5 gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="text-lg font-semibold text-white tracking-tight">Tasks &amp; Automation</h1>
                    <p className="text-xs text-[var(--og-text-muted)]">
                        Plan and run permission-gated desktop and browser tasks. Consequential actions pause for approval.
                    </p>
                </div>
                <button onClick={onRefreshTasks} disabled={loading} className="og-btn-secondary">
                    <RefreshCw size={13} className={loading ? 'animate-spin' : ''} /> Refresh
                </button>
            </div>

            <form onSubmit={handleSubmit} className="og-card p-3.5 flex flex-wrap sm:flex-nowrap items-center gap-2.5">
                <input
                    value={taskInput}
                    onChange={(e) => setTaskInput(e.target.value)}
                    placeholder="Describe a task (e.g. Open Notes, inspect git status)…"
                    aria-label="New task goal"
                    className="og-input flex-1 min-w-[200px]"
                />
                <button type="submit" disabled={loading || !taskInput.trim()} className="og-btn-primary shrink-0">
                    <Play size={13} /> Run Task
                </button>
            </form>

            {error && (
                <div className="px-3.5 py-2.5 rounded-xl border border-[rgba(245,158,11,0.3)] bg-[var(--og-warn-soft)] text-xs text-[var(--og-warn)] flex items-center gap-2">
                    <AlertTriangle size={14} />
                    <span>{error}</span>
                </div>
            )}

            {activeTask ? (
                <div className="og-card p-4 space-y-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="space-y-1 min-w-0">
                            <div className="text-[11px] font-mono text-[var(--og-text-dim)]">{activeTask.task_id}</div>
                            <h2 className="text-sm font-semibold text-white break-words">{activeTask.goal}</h2>
                        </div>
                        <span className={`og-pill border uppercase text-[11px] ${statusBadgeStyle(activeTask.status)}`}>
                            {activeTask.status.replace(/_/g, ' ')}
                        </span>
                    </div>

                    {Array.isArray(activeTask.steps) && activeTask.steps.length > 0 && (
                        <div className="space-y-2">
                            <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--og-text-muted)]">
                                Execution Steps
                            </div>
                            <div className="space-y-2">
                                {activeTask.steps.map((step, idx) => (
                                    <div
                                        key={step.step_id || idx}
                                        className="p-3 rounded-xl bg-white/[0.03] border border-[var(--og-border)] space-y-1.5"
                                    >
                                        <div className="flex items-center justify-between gap-2">
                                            <span className="text-xs font-mono text-white truncate">
                                                {idx + 1}. {step.tool_id}
                                            </span>
                                            <span className={`og-pill border text-[10px] py-0.5 px-2 ${statusBadgeStyle(step.status)}`}>
                                                {step.status.replace(/_/g, ' ')}
                                            </span>
                                        </div>
                                        {step.status === 'awaiting_approval' && step.params && (
                                            <pre className="text-[11px] font-mono text-[var(--og-warn)] bg-black/35 p-2 rounded-lg border border-[rgba(245,158,11,0.22)] whitespace-pre-wrap break-all">
                                                {JSON.stringify(step.params, null, 2)}
                                            </pre>
                                        )}
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}

                    <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--og-border)]">
                        {activeTask.status === 'awaiting_approval' && (
                            <button
                                disabled={loading}
                                onClick={() => onApproveTask(activeTask)}
                                className="og-btn-primary"
                            >
                                <Check size={13} /> Approve Step
                            </button>
                        )}
                        {(activeTask.status === 'awaiting_approval' || activeTask.status === 'running' || activeTask.status === 'pending') && (
                            <button onClick={() => onCancelTask(activeTask.task_id)} className="og-btn-danger">
                                <X size={13} /> Cancel Task
                            </button>
                        )}
                        <span className="ml-auto text-[11px] text-[var(--og-text-dim)] flex items-center gap-1">
                            <Shield size={12} className="text-[var(--og-ok)]" /> Approval gated
                        </span>
                    </div>
                </div>
            ) : (
                <div className="og-card p-8 flex flex-col items-center justify-center text-center gap-2.5">
                    <div className="w-11 h-11 rounded-2xl flex items-center justify-center bg-white/[0.04] border border-[var(--og-border)] text-[var(--og-text-muted)]">
                        <ListChecks size={20} />
                    </div>
                    <div className="text-sm font-medium text-white">No active task</div>
                    <p className="text-xs text-[var(--og-text-muted)] max-w-sm">
                        Enter a goal above or ask MAX in Conversation. Every sensitive step will ask for your approval before running.
                    </p>
                </div>
            )}
        </div>
    );
};

export default TasksPanel;
