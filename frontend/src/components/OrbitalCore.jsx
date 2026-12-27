import React, { useEffect, useId, useMemo, useState } from 'react';
import './OrbitalCore.css';

// Precision calibration ticks on the outer equatorial holographic dial
const DIAL_TICKS = Array.from({ length: 36 }, (_, i) => i * 10);

// Coherent curved energy filaments connecting outer intelligence plane to nucleus
const FILAMENT_ANGLES = [0, 72, 144, 216, 288];

function resolveVisualState({ state, isListening, isSpeaking, isVisionActive, taskStatus }) {
    const raw = String(state || '').toUpperCase();
    if (taskStatus === 'awaiting_approval' || raw === 'APPROVAL') return 'approval';
    if (raw === 'ERROR') return 'error';
    if (raw === 'OFFLINE') return 'offline';
    if (raw === 'WAKE' || raw === 'WAKE_DETECTED') return 'wake';
    if (isListening || raw === 'LISTENING' || raw === 'RECORDING') return 'listening';
    if (isSpeaking || raw === 'SPEAKING' || raw === 'RESPONDING') return 'responding';
    if (raw === 'THINKING' || raw === 'PROCESSING') return 'processing';
    if (taskStatus === 'running' || raw === 'EXECUTING') return 'executing';
    if (isVisionActive || raw === 'VISION') return 'vision';
    return 'idle';
}

const OrbitalCore = ({
    state = 'IDLE',
    audioLevel = 0,
    isListening = false,
    isSpeaking = false,
    isVisionActive = false,
    taskStatus = '',
    size = 460,
    compact = false,
}) => {
    const uid = useId().replace(/:/g, '');
    const [isHidden, setIsHidden] = useState(
        typeof document !== 'undefined' ? document.visibilityState === 'hidden' : false
    );

    useEffect(() => {
        if (typeof document === 'undefined') return undefined;
        const onVisibility = () => setIsHidden(document.visibilityState === 'hidden');
        document.addEventListener('visibilitychange', onVisibility);
        return () => document.removeEventListener('visibilitychange', onVisibility);
    }, []);

    const visualState = useMemo(
        () => resolveVisualState({ state, isListening, isSpeaking, isVisionActive, taskStatus }),
        [state, isListening, isSpeaking, isVisionActive, taskStatus]
    );

    // Real audio amplitude displacement — calm when silent
    const amp = useMemo(() => {
        if (!(isListening || isSpeaking || visualState === 'listening' || visualState === 'responding')) {
            return 1;
        }
        const level = Number.isFinite(audioLevel) ? Math.max(0, Math.min(100, audioLevel)) : 0;
        if (level < 3) return 1;
        return Number((1 + (level / 100) * 0.14).toFixed(3));
    }, [audioLevel, isListening, isSpeaking, visualState]);

    const showEq = !compact && (visualState === 'listening' || visualState === 'responding');
    const showVisionScan = !compact && (visualState === 'vision' || isVisionActive);
    const showExecArc = !compact && (visualState === 'executing' || visualState === 'processing');

    const gradGold = `oc-gold-${uid}`;
    const gradCyan = `oc-cyan-${uid}`;
    const gradStreak = `oc-streak-${uid}`;
    const glowFilter = `oc-glow-${uid}`;

    const styleVars = {
        '--oc-size': typeof size === 'number' ? `${size}px` : size,
        '--oc-amp': amp,
    };

    return (
        <div
            className={`orbital-core-stage ${compact ? 'is-compact' : ''} ${isHidden ? 'oc-paused' : ''}`}
            data-state={visualState}
            style={styleVars}
            aria-hidden="true"
        >
            {/* Atmospheric volumetric corona */}
            <div className="oc-corona" />

            {/* Subtle expanding radial energy waves */}
            <div className="oc-wave oc-wave-1" />
            <div className="oc-wave oc-wave-2" />

            {/* Precision equatorial holographic dial & connecting filaments */}
            <svg className="oc-holo-svg" viewBox="0 0 200 200">
                <defs>
                    <linearGradient id={gradGold} x1="0%" y1="0%" x2="100%" y2="100%">
                        <stop offset="0%" stopColor="var(--oc-accent-bright)" stopOpacity="0.95" />
                        <stop offset="55%" stopColor="var(--oc-accent)" stopOpacity="0.38" />
                        <stop offset="100%" stopColor="var(--oc-accent)" stopOpacity="0.0" />
                    </linearGradient>
                    <linearGradient id={gradCyan} x1="100%" y1="0%" x2="0%" y2="100%">
                        <stop offset="0%" stopColor="var(--oc-cyan)" stopOpacity="0.9" />
                        <stop offset="55%" stopColor="var(--oc-secondary)" stopOpacity="0.34" />
                        <stop offset="100%" stopColor="var(--oc-secondary)" stopOpacity="0.0" />
                    </linearGradient>
                    <linearGradient id={gradStreak} x1="0%" y1="50%" x2="100%" y2="50%">
                        <stop offset="0%" stopColor="var(--oc-accent-bright)" stopOpacity="0.0" />
                        <stop offset="78%" stopColor="var(--oc-accent-bright)" stopOpacity="0.65" />
                        <stop offset="100%" stopColor="#fff9eb" stopOpacity="1" />
                    </linearGradient>
                    <filter id={glowFilter} x="-30%" y="-30%" width="160%" height="160%">
                        <feGaussianBlur stdDeviation="1.8" result="blur" />
                        <feMerge>
                            <feMergeNode in="blur" />
                            <feMergeNode in="SourceGraphic" />
                        </feMerge>
                    </filter>
                </defs>

                {/* Whisper-quiet precision calibration ring */}
                <g className="oc-dial-spin">
                    <circle
                        cx="100"
                        cy="100"
                        r="92"
                        fill="none"
                        stroke="rgba(255,255,255,0.06)"
                        strokeWidth="0.5"
                    />
                    {DIAL_TICKS.map((deg) => (
                        <line
                            key={deg}
                            x1="100"
                            y1={deg % 30 === 0 ? '6' : '8.5'}
                            x2="100"
                            y2="11"
                            stroke={deg % 90 === 0 ? 'rgba(226,185,111,0.48)' : 'rgba(255,255,255,0.14)'}
                            strokeWidth={deg % 30 === 0 ? '0.9' : '0.45'}
                            transform={`rotate(${deg} 100 100)`}
                        />
                    ))}
                </g>

                {/* Partial equatorial precision arcs */}
                <g className="oc-dial-counter">
                    <circle
                        cx="100"
                        cy="100"
                        r="84"
                        fill="none"
                        stroke={`url(#${gradGold})`}
                        strokeWidth="0.85"
                        strokeDasharray="110 420"
                        strokeLinecap="round"
                    />
                    <circle
                        cx="100"
                        cy="100"
                        r="84"
                        fill="none"
                        stroke={`url(#${gradCyan})`}
                        strokeWidth="0.7"
                        strokeDasharray="76 454"
                        strokeDashoffset="-265"
                        strokeLinecap="round"
                    />
                </g>

                {/* Fine connecting energy filaments */}
                <g className="oc-filament-group">
                    {FILAMENT_ANGLES.map((deg) => (
                        <path
                            key={deg}
                            d="M 100 56 Q 128 74 146 100"
                            fill="none"
                            stroke="rgba(226,185,111,0.16)"
                            strokeWidth="0.55"
                            strokeDasharray="2 3"
                            transform={`rotate(${deg} 100 100)`}
                        />
                    ))}
                </g>

                {/* Optical Vision Scan / Processing Progress Arcs */}
                {showVisionScan && (
                    <g className="oc-scan-sweep">
                        <circle
                            cx="100"
                            cy="100"
                            r="96"
                            fill="none"
                            stroke="rgba(56,189,248,0.58)"
                            strokeWidth="1.2"
                            strokeDasharray="72 532"
                            strokeLinecap="round"
                            filter={`url(#${glowFilter})`}
                        />
                        <circle
                            cx="100"
                            cy="100"
                            r="96"
                            fill="none"
                            stroke="rgba(52,211,153,0.54)"
                            strokeWidth="1.2"
                            strokeDasharray="54 550"
                            strokeDashoffset="-302"
                            strokeLinecap="round"
                        />
                    </g>
                )}

                {showExecArc && (
                    <g className="oc-scan-sweep">
                        <circle
                            cx="100"
                            cy="100"
                            r="74"
                            fill="none"
                            stroke="var(--oc-accent-bright)"
                            strokeWidth="1.15"
                            strokeDasharray="110 355"
                            strokeLinecap="round"
                            filter={`url(#${glowFilter})`}
                        />
                    </g>
                )}
            </svg>

            {/* 6 Independently Inclined 3D Orbital Planes (mix of partial arcs, streaks & rings) */}
            <div className="oc-rig">
                {/* Plane 1: Primary champagne-gold partial arc + bright travelling light streak */}
                <div className="oc-plane oc-p1">
                    <div className="oc-arc-spin oc-arc-spin-1">
                        <svg className="oc-plane-svg" viewBox="0 0 200 200">
                            <circle
                                cx="100" cy="100" r="96"
                                fill="none"
                                stroke={`url(#${gradGold})`}
                                strokeWidth="1.5"
                                strokeDasharray="365 240"
                                strokeLinecap="round"
                                filter={`url(#${glowFilter})`}
                            />
                            <circle
                                cx="100" cy="100" r="96"
                                fill="none"
                                stroke={`url(#${gradStreak})`}
                                strokeWidth="2.4"
                                strokeDasharray="48 557"
                                strokeLinecap="round"
                            />
                            <circle cx="196" cy="100" r="3.4" fill="#fff7e2" filter={`url(#${glowFilter})`} />
                        </svg>
                    </div>
                </div>

                {/* Plane 2: Secondary cyan-blue partial arc + luminous cyan node */}
                <div className="oc-plane oc-p2">
                    <div className="oc-arc-spin oc-arc-spin-2">
                        <svg className="oc-plane-svg" viewBox="0 0 200 200">
                            <circle
                                cx="100" cy="100" r="96"
                                fill="none"
                                stroke={`url(#${gradCyan})`}
                                strokeWidth="1.35"
                                strokeDasharray="315 290"
                                strokeLinecap="round"
                                filter={`url(#${glowFilter})`}
                            />
                            <circle cx="196" cy="100" r="2.8" fill="var(--oc-cyan)" filter={`url(#${glowFilter})`} />
                        </svg>
                    </div>
                </div>

                {/* Plane 3: Segmented precision holographic ring + twin nodes */}
                <div className="oc-plane oc-p3">
                    <div className="oc-arc-spin oc-arc-spin-3">
                        <svg className="oc-plane-svg" viewBox="0 0 200 200">
                            <circle
                                cx="100" cy="100" r="96"
                                fill="none"
                                stroke="rgba(226,185,111,0.3)"
                                strokeWidth="0.85"
                                strokeDasharray="18 14 48 16 8 20"
                                strokeLinecap="round"
                            />
                            <circle cx="4" cy="100" r="2.2" fill="var(--oc-accent-bright)" />
                            <circle cx="100" cy="196" r="1.8" fill="var(--oc-secondary)" />
                        </svg>
                    </div>
                </div>

                {/* Plane 4: Tight inner champagne arc */}
                <div className="oc-plane oc-p4">
                    <div className="oc-arc-spin oc-arc-spin-4">
                        <svg className="oc-plane-svg" viewBox="0 0 200 200">
                            <circle
                                cx="100" cy="100" r="96"
                                fill="none"
                                stroke={`url(#${gradGold})`}
                                strokeWidth="1.6"
                                strokeDasharray="240 365"
                                strokeLinecap="round"
                            />
                            <circle cx="196" cy="100" r="2.8" fill="var(--oc-accent-bright)" />
                        </svg>
                    </div>
                </div>

                {/* Plane 5: Fine inner dashed steel-blue orbital path */}
                <div className="oc-plane oc-p5">
                    <div className="oc-arc-spin oc-arc-spin-5">
                        <svg className="oc-plane-svg" viewBox="0 0 200 200">
                            <circle
                                cx="100" cy="100" r="96"
                                fill="none"
                                stroke="rgba(110,168,254,0.42)"
                                strokeWidth="1"
                                strokeDasharray="4 10"
                                strokeLinecap="round"
                            />
                            <circle cx="100" cy="4" r="2.4" fill="var(--oc-cyan)" />
                        </svg>
                    </div>
                </div>

                {/* Plane 6: Cross-meridian depth arc for convincing 3D volume */}
                <div className="oc-plane oc-p6">
                    <div className="oc-arc-spin oc-arc-spin-6">
                        <svg className="oc-plane-svg" viewBox="0 0 200 200">
                            <circle
                                cx="100" cy="100" r="96"
                                fill="none"
                                stroke={`url(#${gradCyan})`}
                                strokeWidth="1.1"
                                strokeDasharray="220 385"
                                strokeLinecap="round"
                            />
                            <circle cx="196" cy="100" r="2.2" fill="#e0f2fe" />
                        </svg>
                    </div>
                </div>
            </div>

            {/* Radiant Open-Core Holographic Nucleus */}
            <div className="oc-nucleus-shell">
                <div className="oc-fresnel-ring" />
                <div className="oc-plasma oc-plasma-a" />
                <div className="oc-plasma oc-plasma-b" />
                <div className="oc-iris" />
                <div className="oc-heart" />

                {showEq && (
                    <div className="oc-eq">
                        <span />
                        <span />
                        <span />
                        <span />
                        <span />
                    </div>
                )}
            </div>
        </div>
    );
};

export default OrbitalCore;
