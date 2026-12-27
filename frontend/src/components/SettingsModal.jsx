import React, { useEffect } from 'react';
import { X, Shield, Lock } from 'lucide-react';

/**
 * Obsidian Glass modal wrapper for Settings & Privacy.
 * Delegates all state to real backend-connected props (no mock controls).
 */
const SettingsModal = ({ isOpen, onClose, children }) => {
    useEffect(() => {
        if (!isOpen) return;
        const onKey = (e) => {
            if (e.key === 'Escape') onClose?.();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [isOpen, onClose]);

    if (!isOpen) return null;

    return (
        <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="max-settings-modal-title"
            className="fixed inset-0 z-50 flex items-center justify-center p-4"
        >
            <div
                onClick={onClose}
                className="absolute inset-0 bg-black/72 backdrop-blur-md"
            />
            <div className="relative w-full max-w-xl og-card-strong overflow-hidden shadow-2xl">
                <div className="flex items-center justify-between px-6 py-4 border-b border-[var(--og-border)]">
                    <div className="flex items-center gap-2.5">
                        <div className="w-8 h-8 rounded-lg flex items-center justify-center bg-[var(--og-accent-soft)] text-[var(--og-accent-text)]">
                            <Shield size={16} />
                        </div>
                        <div>
                            <h2 id="max-settings-modal-title" className="text-sm font-semibold text-white">
                                Settings &amp; Privacy
                            </h2>
                            <p className="text-[11px] text-[var(--og-text-muted)] flex items-center gap-1">
                                <Lock size={10} className="text-[var(--og-ok)]" /> Local-only configuration
                            </p>
                        </div>
                    </div>
                    <button
                        onClick={onClose}
                        aria-label="Close settings"
                        className="p-1.5 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] transition-colors cursor-pointer"
                    >
                        <X size={16} />
                    </button>
                </div>
                <div className="p-6 max-h-[75vh] overflow-y-auto custom-scrollbar">
                    {children}
                </div>
            </div>
        </div>
    );
};

export default SettingsModal;
