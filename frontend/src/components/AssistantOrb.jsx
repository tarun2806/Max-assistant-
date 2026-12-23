import React, { useEffect, useRef, useMemo } from 'react';

const AssistantOrb = ({ state = 'IDLE', size = 500, audioLevel = 0 }) => {
    const canvasRef = useRef(null);
    const requestRef = useRef();
    const particlesRef = useRef([]);
    const frameRef = useRef(0);

    // --- COLOR PALETTE ---
    // Cyan (Core) -> Blue (Deep) -> Gold (Highlight)
    const getColors = (mode) => {
        switch(mode) {
             case 'THINKING': return { r: 180, g: 120, b: 255 }; // Violet/Gold mix
             case 'LISTENING': return { r: 0, g: 255, b: 200 }; // Bright Teal
             case 'SPEAKING': return { r: 0, g: 243, b: 255 }; // Cyan
             case 'IDLE':
             default: return { r: 0, g: 200, b: 255 }; // Deep Blue/Cyan
        }
    };

    // --- PHYSICS CONFIG ---
    // More organic, fluid motion
    const behavior = useMemo(() => {
        const c = getColors(state);
        switch (state) {
            case 'LISTENING':
                return { speed: 2.0, focus: 0.6, color: c, trail: 0.3, jitter: 0.1 };
            case 'THINKING':
                return { speed: 4.5, focus: 0.1, color: c, trail: 0.1, jitter: 2.0 };
            case 'SPEAKING':
            case 'EXECUTING': {
                // Audio reactive expansion
                const amp = Math.min(audioLevel / 50, 0.5); // Cap expansion
                return { speed: 1.0, focus: 0.8 + amp, color: c, trail: 0.2, jitter: 0.3 };
            }
            case 'IDLE':
            default:
                return { speed: 0.4, focus: 0.9, color: c, trail: 0.4, jitter: 0.05 };
        }
    }, [state, audioLevel]);

    // --- CANVAS LOOP ---
    useEffect(() => {
        const particleCount = 600; // High density
        const baseRadius = size * 0.25;

        // Init Particles
        if (particlesRef.current.length === 0) {
            for (let i = 0; i < particleCount; i++) {
                particlesRef.current.push({
                    angle: Math.random() * Math.PI * 2,
                    radius: baseRadius + (Math.random() * 50 - 25),
                    size: Math.random() * 1.5,
                    speed: 0.2 + Math.random() * 0.8,
                    offset: Math.random() * 100
                });
            }
        }

        const canvas = canvasRef.current;
        const ctx = canvas.getContext('2d');
        const cx = size / 2;
        const cy = size / 2;

        const render = () => {
            frameRef.current++;
            const t = frameRef.current * 0.01;
            const { speed, focus, color, trail, jitter } = behavior;

            // 1. TRAIL EFFECT (Motion Blur)
            // Instead of clearing, we fade out slightly. 
            // Lower trail = longer tails.
            ctx.fillStyle = `rgba(0, 0, 0, ${trail})`; 
            ctx.fillRect(0, 0, size, size); // Note: Assuming black background. If transparent needed, use clearRect but trails won't work well.
            // For transparent background support with trails, we need composite operations, but simplistic approach:
            // Because our UI is black, this works. If we want transparency, we must use clearRect and manual particle history (expensive).
            // We'll stick to clearRect for transparency safety, but simulate trails by drawing lines? 
            // BETTER: Just use standard clearRect for transparency, maximize particle count for density.
            ctx.clearRect(0,0,size,size);

            // Draw Glow
            const glow = ctx.createRadialGradient(cx, cy, baseRadius * 0.5, cx, cy, baseRadius * 2);
            glow.addColorStop(0, `rgba(${color.r}, ${color.g}, ${color.b}, 0.05)`);
            glow.addColorStop(1, 'rgba(0,0,0,0)');
            ctx.fillStyle = glow;
            ctx.fillRect(0,0,size,size);

            // Update & Draw
            particlesRef.current.forEach(p => {
                // Orbital Motion
                p.angle += 0.01 * p.speed * speed;
                
                // Radius Morphing (Breathing)
                // "Focus" defines how tight the sphere is.
                const targetR = baseRadius * focus;
                const rParams = targetR + Math.sin(t * 2 + p.offset) * (10 + jitter * 10);
                
                // Smoothly approach target radius
                p.radius += (rParams - p.radius) * 0.05;

                const x = cx + Math.cos(p.angle) * p.radius;
                const y = cy + Math.sin(p.angle) * p.radius;

                // Draw Particle
                const alpha = (Math.sin(p.angle * 3 + t) + 1) / 2 * 0.8; // Twinkle
                ctx.fillStyle = `rgba(${color.r}, ${color.g}, ${color.b}, ${alpha})`;
                ctx.beginPath();
                ctx.arc(x, y, p.size, 0, Math.PI * 2);
                ctx.fill();

                // Draw Connectors (Plexus Effect) - Only close particles
                // Optimization: Only check a few neighbors or just draw lines to center for "Thinking"
                if (state === 'THINKING' && Math.random() > 0.98) {
                    ctx.strokeStyle = `rgba(${color.r}, ${color.g}, ${color.b}, 0.1)`;
                    ctx.beginPath();
                    ctx.moveTo(x, y);
                    ctx.lineTo(cx, cy);
                    ctx.stroke();
                }
            });

            requestRef.current = requestAnimationFrame(render);
        };

        requestRef.current = requestAnimationFrame(render);
        return () => cancelAnimationFrame(requestRef.current);
    }, [size, behavior, state]);

    // Computed Styles for Overlay Layers
    const haloColor = `rgb(${behavior.color.r}, ${behavior.color.g}, ${behavior.color.b})`;

    return (
        <div className="relative flex items-center justify-center pointer-events-none" style={{ width: size, height: size }}>
            
            {/* CORE: Glowing Nucleus */}
            <div 
                className="absolute rounded-full transition-all duration-700 blur-xl mix-blend-screen"
                style={{
                    width: size * 0.15,
                    height: size * 0.15,
                    background: haloColor,
                    opacity: 0.6,
                    boxShadow: `0 0 ${audioLevel}px ${haloColor}`
                }}
            />

            {/* CANVAS: Particle Cloud */}
            <canvas ref={canvasRef} width={size} height={size} className="absolute inset-0 z-10" />

            {/* SVG: Technical Rings (Holographic HUD) */}
            <svg className="absolute z-20 opacity-80" width={size} height={size} viewBox="0 0 100 100">
                {/* Slow outer ring */}
                <circle cx="50" cy="50" r="45" fill="none" stroke={haloColor} strokeWidth="0.1"
                        strokeDasharray="10 20 10 20"
                        className="animate-[spin_60s_linear_infinite]" 
                        style={{ transformOrigin: 'center' }} />
                
                {/* Fast inner spinner */}
                {state === 'THINKING' && (
                    <circle cx="50" cy="50" r="35" fill="none" stroke={haloColor} strokeWidth="0.2"
                            strokeDasharray="5 5"
                            className="animate-[spin_4s_linear_infinite_reverse]" 
                            style={{ transformOrigin: 'center' }} />
                )}

                {/* Reactivity Ring */}
                <circle cx="50" cy="50" r="25" fill="none" stroke={haloColor} strokeWidth="0.3" strokeOpacity="0.5">
                    {state === 'SPEAKING' && (
                        <animate attributeName="r" values="25;30;25" dur="0.2s" repeatCount="indefinite" />
                    )}
                </circle>
            </svg>

        </div>
    );
};

export default AssistantOrb;
