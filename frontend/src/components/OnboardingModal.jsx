import React, { useEffect } from 'react';
import { Shield, Mic, Eye, Database, Sparkles, X, Lock } from 'lucide-react';

/**
 * First-run welcome and macOS permission guidance modal.
 * Never forces sensitive permissions on; users opt in explicitly later.
 */
const OnboardingModal = ({ isOpen, onComplete }) => {
    useEffect(() => {
        if (!isOpen) return;
        const onKey = (e) => {
            if (e.key === 'Escape') onComplete();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [isOpen, onComplete]);

    if (!isOpen) return null;

    const items = [
        {
            icon: Mic,
            title: 'Voice & Microphone',
            desc: 'Starts only when you activate the mic. Grant Microphone access in macOS Privacy & Security.',
        },
        {
            icon: Eye,
            title: 'Live Vision & Screen Recording',
            desc: 'Camera stays off until activated. Window titles and screenshots require Screen Recording permission.',
        },
        {
            icon: Database,
            title: 'Encrypted Personal Memory',
            desc: 'Off by default. Stored locally on your Mac with encryption only when you opt in.',
        },
        {
            icon: Sparkles,
            title: 'Proactive Suggestions',
            desc: 'Off by default. Suggestions never execute consequential actions without your approval.',
        },
    ];

    return (
        <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="max-onboarding-title"
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/72 backdrop-blur-md p-4"
        >
            <div className="w-full max-w-lg og-card-strong p-6 text-[var(--og-text)] flex flex-col gap-5 shadow-2xl">
                <div className="flex items-start justify-between gap-4">
                    <div className="space-y-1.5">
                        <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-[var(--og-ok-soft)] text-[var(--og-ok)] border border-[rgba(52,211,153,0.28)]">
                            <Lock size={11} /> Local-Only · Zero Cloud
                        </div>
                        <h2 id="max-onboarding-title" className="text-lg font-semibold tracking-tight text-white">
                            Welcome to MAX
                        </h2>
                        <p className="text-xs leading-relaxed text-[var(--og-text-muted)]">
                            Your private macOS desktop assistant. Sensitive sensors, memory, and automation stay off until you enable them.
                        </p>
                    </div>
                    <button
                        onClick={onComplete}
                        aria-label="Close welcome guide"
                        className="p-1.5 rounded-lg text-[var(--og-text-muted)] hover:text-white hover:bg-white/[0.06] transition-colors cursor-pointer"
                    >
                        <X size={16} />
                    </button>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {items.map((item) => {
                        const ItemIcon = item.icon;
                        return (
                        <div
                            key={item.title}
                            className="p-3 rounded-xl bg-white/[0.035] border border-[var(--og-border)] flex flex-col gap-1.5"
                        >
                            <div className="flex items-center gap-2">
                                <div className="w-7 h-7 rounded-lg flex items-center justify-center bg-[var(--og-accent-soft)] text-[var(--og-accent-text)]">
                                    <ItemIcon size={14} />
                                </div>
                                <div className="text-xs font-semibold text-white">{item.title}</div>
                            </div>
                            <p className="text-[11px] leading-relaxed text-[var(--og-text-muted)]">{item.desc}</p>
                        </div>
                        );
                    })}
                </div>

                <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/[0.025] border border-[var(--og-border)] text-[11px] text-[var(--og-text-muted)]">
                    <Shield size={13} className="text-[var(--og-ok)] shrink-0" />
                    <span>macOS permissions cannot be granted automatically—manage them in System Settings → Privacy &amp; Security.</span>
                </div>

                <div className="flex items-center justify-end gap-2 pt-2 border-t border-[var(--og-border)]">
                    <button onClick={onComplete} className="og-btn-secondary">
                        Skip for now
                    </button>
                    <button onClick={onComplete} className="og-btn-primary">
                        Get Started
                    </button>
                </div>
            </div>
        </div>
    );
};

export default OnboardingModal;
