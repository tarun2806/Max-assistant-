import React, { useMemo } from 'react';

/**
 * Calm, CPU-light Obsidian Glass presence indicator.
 * Replaces the heavy 600-particle 2D canvas loop with GPU-friendly CSS gradients & SVG rings.
 */
const AssistantOrb = ({ state = 'IDLE', size = 120, audioLevel = 0 }) => {
    const palette = useMemo(() => {
        switch (state) {
            case 'LISTENING':
                return {
                    core: 'rgba(52, 211, 153, 0.85)',
                    halo: 'rgba(52, 211, 153, 0.28)',
                    mid: 'rgba(110, 168, 254, 0.22)',
                    ring: 'rgba(52, 211, 153, 0.45)',
                    spin: 'og-orb-spin',
                };
            case 'THINKING':
                return {
                    core: 'rgba(226, 185, 111, 0.92)',
                    halo: 'rgba(226, 185, 111, 0.30)',
                    mid: 'rgba(110, 168, 254, 0.24)',
                    ring: 'rgba(226, 185, 111, 0.52)',
                    spin: 'og-orb-spin-fast',
                };
            case 'SPEAKING':
            case 'EXECUTING':
                return {
                    core: 'rgba(110, 168, 254, 0.9)',
                    halo: 'rgba(110, 168, 254, 0.30)',
                    mid: 'rgba(226, 185, 111, 0.24)',
                    ring: 'rgba(110, 168, 254, 0.48)',
                    spin: 'og-orb-spin',
                };
            case 'BOOTING':
                return {
                    core: 'rgba(226, 185, 111, 0.68)',
                    halo: 'rgba(226, 185, 111, 0.18)',
                    mid: 'rgba(110, 168, 254, 0.14)',
                    ring: 'rgba(255, 255, 255, 0.18)',
                    spin: 'og-orb-spin',
                };
            case 'ERROR':
                return {
                    core: 'rgba(248, 113, 113, 0.85)',
                    halo: 'rgba(248, 113, 113, 0.22)',
                    mid: 'rgba(245, 158, 11, 0.18)',
                    ring: 'rgba(248, 113, 113, 0.4)',
                    spin: '',
                };
            case 'IDLE':
            default:
                return {
                    core: 'rgba(226, 185, 111, 0.78)',
                    halo: 'rgba(226, 185, 111, 0.20)',
                    mid: 'rgba(110, 168, 254, 0.18)',
                    ring: 'rgba(226, 185, 111, 0.28)',
                    spin: 'og-orb-spin',
                };
        }
    }, [state]);

    const ampScale = useMemo(() => {
        if (state === 'SPEAKING' || state === 'EXECUTING' || state === 'LISTENING') {
            return 1 + Math.min(Math.max(audioLevel || 0, 0) / 140, 0.14);
        }
        return 1;
    }, [state, audioLevel]);

    const showEq = state === 'LISTENING' || state === 'SPEAKING';

    return (
        <div
            className="relative flex items-center justify-center select-none pointer-events-none shrink-0"
            style={{ width: size, height: size }}
            aria-hidden="true"
        >
            {/* Soft diffused ambient glow */}
            <div
                className="absolute inset-0 rounded-full blur-2xl transition-all duration-500 og-orb-breathe"
                style={{
                    background: `radial-gradient(circle, ${palette.halo} 0%, ${palette.mid} 45%, transparent 74%)`,
                    transform: `scale(${ampScale})`,
                }}
            />

            {/* Outer frosted hairline ring */}
            <svg
                className={`absolute inset-0 ${palette.spin}`}
                width={size}
                height={size}
                viewBox="0 0 100 100"
            >
                <circle
                    cx="50"
                    cy="50"
                    r="44"
                    fill="none"
                    stroke={palette.ring}
                    strokeWidth="0.8"
                    strokeDasharray={state === 'THINKING' ? '14 8 6 8' : '22 14'}
                    strokeLinecap="round"
                />
                <circle
                    cx="50"
                    cy="50"
                    r="36"
                    fill="none"
                    stroke="rgba(255,255,255,0.08)"
                    strokeWidth="0.6"
                />
            </svg>

            {/* Translucent glass sphere */}
            <div
                className="relative flex items-center justify-center rounded-full border transition-transform duration-200"
                style={{
                    width: size * 0.62,
                    height: size * 0.62,
                    borderColor: 'rgba(255,255,255,0.16)',
                    background: `radial-gradient(circle at 32% 28%, rgba(255,255,255,0.22), ${palette.halo} 42%, rgba(14,16,20,0.88) 78%)`,
                    boxShadow: `inset 0 1px 10px rgba(255,255,255,0.14), 0 8px 28px rgba(0,0,0,0.42)`,
                    transform: `scale(${ampScale})`,
                }}
            >
                {showEq ? (
                    <div className="flex items-center justify-center gap-1 h-6">
                        <span className="w-[3px] rounded-full og-eq-1" style={{ background: palette.core }} />
                        <span className="w-[3px] rounded-full og-eq-2" style={{ background: palette.core }} />
                        <span className="w-[3px] rounded-full og-eq-3" style={{ background: palette.core }} />
                        <span className="w-[3px] rounded-full og-eq-4" style={{ background: palette.core }} />
                    </div>
                ) : (
                    <div
                        className="rounded-full transition-colors duration-500"
                        style={{
                            width: Math.max(8, size * 0.14),
                            height: Math.max(8, size * 0.14),
                            background: palette.core,
                            boxShadow: `0 0 18px ${palette.core}`,
                        }}
                    />
                )}
            </div>
        </div>
    );
};

export default AssistantOrb;
