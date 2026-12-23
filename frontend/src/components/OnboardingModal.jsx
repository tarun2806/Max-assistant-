import React from 'react';
import { Shield, Mic, Eye, Database, Sparkles, X } from 'lucide-react';

/**
 * First-run welcome and macOS permission guidance modal.
 * Never forces sensitive permissions on; users opt in explicitly later.
 */
const OnboardingModal = ({ isOpen, onComplete }) => {
    if (!isOpen) return null;

    return (
        <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="max-onboarding-title"
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4"
        >
            <div className="w-full max-w-md rounded-2xl bg-[#11151a] border border-white/10 shadow-2xl p-6 text-white/85 flex flex-col gap-4">
                <div className="flex items-start justify-between gap-3">
                    <div>
                        <h2 id="max-onboarding-title" className="text-base font-bold tracking-widest text-[#d4af37]">
                            WELCOME TO MAX
                        </h2>
                        <p className="text-xs text-white/50 mt-1">
                            Local-first macOS desktop assistant. Sensitive features stay off until you enable them.
                        </p>
                    </div>
                    <button
                        onClick={onComplete}
                        aria-label="Close welcome guide"
                        className="p-1 rounded text-white/40 hover:text-white"
                    >
                        <X size={16} />
                    </button>
                </div>

                <div className="flex flex-col gap-2.5 text-xs">
                    <div className="flex items-start gap-2.5 bg-white/[0.03] rounded-lg p-2.5 border border-white/5">
                        <Mic size={14} className="text-[#d4af37] mt-0.5 shrink-0" />
                        <div>
                            <div className="font-semibold text-white/90">Voice &amp; Microphone</div>
                            <div className="text-white/50">Starts only when you click START. Grant Microphone access in macOS Privacy &amp; Security.</div>
                        </div>
                    </div>
                    <div className="flex items-start gap-2.5 bg-white/[0.03] rounded-lg p-2.5 border border-white/5">
                        <Eye size={14} className="text-[#d4af37] mt-0.5 shrink-0" />
                        <div>
                            <div className="font-semibold text-white/90">Vision &amp; Screen Recording</div>
                            <div className="text-white/50">Screenshots and optional window titles require Screen Recording permission in macOS System Settings.</div>
                        </div>
                    </div>
                    <div className="flex items-start gap-2.5 bg-white/[0.03] rounded-lg p-2.5 border border-white/5">
                        <Database size={14} className="text-[#d4af37] mt-0.5 shrink-0" />
                        <div>
                            <div className="font-semibold text-white/90">Personal Memory</div>
                            <div className="text-white/50">Disabled by default. Stored locally with encryption when you opt in.</div>
                        </div>
                    </div>
                    <div className="flex items-start gap-2.5 bg-white/[0.03] rounded-lg p-2.5 border border-white/5">
                        <Sparkles size={14} className="text-[#d4af37] mt-0.5 shrink-0" />
                        <div>
                            <div className="font-semibold text-white/90">Proactive Suggestions</div>
                            <div className="text-white/50">Off by default. Suggestions never auto-execute consequential tasks without approval.</div>
                        </div>
                    </div>
                    <div className="flex items-center gap-2 text-[11px] text-white/40 pt-1">
                        <Shield size={12} className="text-emerald-500 shrink-0" />
                        <span>MAX cannot grant macOS permissions automatically; configure them manually in System Settings.</span>
                    </div>
                </div>

                <div className="flex items-center justify-end gap-2 pt-2 border-t border-white/10">
                    <button
                        onClick={onComplete}
                        className="px-3 py-1.5 rounded-lg border border-white/15 text-xs text-white/60 hover:text-white"
                    >
                        Skip for now
                    </button>
                    <button
                        onClick={onComplete}
                        className="px-4 py-1.5 rounded-lg bg-[#d4af37]/20 border border-[#d4af37]/50 text-xs font-semibold text-[#d4af37] hover:bg-[#d4af37]/30"
                    >
                        Get Started
                    </button>
                </div>
            </div>
        </div>
    );
};

export default OnboardingModal;
