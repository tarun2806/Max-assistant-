import React from 'react';
import { Database, Search, Trash2, Edit3, Check, X, Lock, AlertTriangle } from 'lucide-react';

const MemoryPanel = ({
    memoryStatus,
    memories,
    query,
    setQuery,
    loading,
    error,
    clearToken,
    onRefresh,
    onToggleMemory,
    onUpdateMemory,
    onDeleteMemory,
    onRequestClearAll,
    onCancelClearAll,
    editingId,
    setEditingId,
    editingText,
    setEditingText,
    confirmDeleteId,
    setConfirmDeleteId,
}) => {
    return (
        <div className="flex flex-col h-full overflow-y-auto custom-scrollbar p-5 gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="text-lg font-semibold text-white tracking-tight">Personal Memory</h1>
                    <p className="text-xs text-[var(--og-text-muted)]">
                        Encrypted local context stored solely on this Mac. Only user-approved facts are saved.
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <span className="og-pill">
                        <Lock size={11} className="text-[var(--og-ok)]" />
                        <span>{memoryStatus.encrypted ? 'Encrypted' : 'Locked'} · {memoryStatus.key_source || 'local'}</span>
                    </span>
                    <button onClick={onToggleMemory} className={memoryStatus.enabled ? 'og-btn-primary' : 'og-btn-secondary'}>
                        Memory: {memoryStatus.enabled ? 'On' : 'Off'}
                    </button>
                </div>
            </div>

            <div className="og-card p-3 flex items-center gap-2">
                <Search size={15} className="text-[var(--og-text-dim)] ml-1 shrink-0" />
                <input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && onRefresh(query)}
                    placeholder="Search saved memories…"
                    aria-label="Search memories"
                    className="flex-1 bg-transparent text-[13px] text-white placeholder:text-[var(--og-text-dim)] outline-none"
                />
                <button onClick={() => onRefresh(query)} className="og-btn-secondary">
                    Search
                </button>
            </div>

            {error && (
                <div className="px-3.5 py-2.5 rounded-xl border border-[rgba(245,158,11,0.3)] bg-[var(--og-warn-soft)] text-xs text-[var(--og-warn)] flex items-center gap-2">
                    <AlertTriangle size={14} />
                    <span>{error}</span>
                </div>
            )}

            <div className="og-card p-4 flex flex-col gap-2.5">
                {loading ? (
                    <div className="py-8 text-center text-xs text-[var(--og-text-muted)]">Loading encrypted memories…</div>
                ) : memories.length === 0 ? (
                    <div className="py-8 flex flex-col items-center justify-center text-center gap-2">
                        <div className="w-10 h-10 rounded-xl flex items-center justify-center bg-white/[0.04] border border-[var(--og-border)] text-[var(--og-text-muted)]">
                            <Database size={18} />
                        </div>
                        <div className="text-sm font-medium text-white">No matching memories</div>
                        <p className="text-xs text-[var(--og-text-muted)] max-w-xs">
                            {memoryStatus.enabled
                                ? 'No saved records match your current search.'
                                : 'Personal memory is turned off. Enable it above when you want MAX to remember approved facts.'}
                        </p>
                    </div>
                ) : (
                    memories.map((m) => (
                        <div key={m.id} className="p-3 rounded-xl bg-white/[0.03] border border-[var(--og-border)] flex flex-col gap-2">
                            {editingId === m.id ? (
                                <div className="flex items-center gap-2">
                                    <input
                                        value={editingText}
                                        onChange={(e) => setEditingText(e.target.value)}
                                        aria-label="Edit memory content"
                                        className="og-input flex-1"
                                    />
                                    <button
                                        onClick={async () => {
                                            const ok = await onUpdateMemory(m.id, editingText);
                                            if (ok) {
                                                setEditingId(null);
                                                setEditingText('');
                                            }
                                        }}
                                        className="og-btn-primary"
                                    >
                                        <Check size={13} /> Save
                                    </button>
                                    <button
                                        onClick={() => {
                                            setEditingId(null);
                                            setEditingText('');
                                        }}
                                        className="og-btn-secondary"
                                    >
                                        <X size={13} />
                                    </button>
                                </div>
                            ) : (
                                <div className="flex items-start justify-between gap-3">
                                    <p className="text-xs leading-relaxed text-white break-words">{m.content}</p>
                                    <div className="flex items-center gap-1.5 shrink-0">
                                        <button
                                            onClick={() => {
                                                setEditingId(m.id);
                                                setEditingText(m.content);
                                                setConfirmDeleteId(null);
                                            }}
                                            aria-label={`Edit memory ${m.id}`}
                                            className="og-btn-secondary py-1 px-2 text-[11px]"
                                        >
                                            <Edit3 size={12} /> Edit
                                        </button>
                                        {confirmDeleteId === m.id ? (
                                            <>
                                                <button
                                                    onClick={() => {
                                                        setConfirmDeleteId(null);
                                                        onDeleteMemory(m.id);
                                                    }}
                                                    aria-label={`Confirm delete memory ${m.id}`}
                                                    className="og-btn-danger py-1 px-2 text-[11px]"
                                                >
                                                    Confirm
                                                </button>
                                                <button
                                                    onClick={() => setConfirmDeleteId(null)}
                                                    className="og-btn-secondary py-1 px-2 text-[11px]"
                                                >
                                                    Cancel
                                                </button>
                                            </>
                                        ) : (
                                            <button
                                                onClick={() => setConfirmDeleteId(m.id)}
                                                aria-label={`Delete memory ${m.id}`}
                                                className="og-btn-danger py-1 px-2 text-[11px]"
                                            >
                                                <Trash2 size={12} />
                                            </button>
                                        )}
                                    </div>
                                </div>
                            )}
                        </div>
                    ))
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-3 mt-1 border-t border-[var(--og-border)]">
                    <span className="text-[11px] text-[var(--og-text-dim)]">
                        {memories.length} {memories.length === 1 ? 'record' : 'records'} shown
                    </span>
                    <div className="flex items-center gap-2">
                        {clearToken && (
                            <button onClick={onCancelClearAll} className="og-btn-secondary">
                                Cancel
                            </button>
                        )}
                        <button onClick={onRequestClearAll} className="og-btn-danger">
                            <Trash2 size={13} />
                            {clearToken ? 'Confirm Clear All' : 'Clear All Memory'}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
};

export default MemoryPanel;
