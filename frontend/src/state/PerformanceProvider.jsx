import React, { useState, useCallback, useRef } from 'react';
import { PerformanceContext } from './PerformanceContext';

export const PerformanceProvider = ({ children }) => {
    // 1. Static/Low-freq config
    const [isLowPerf, setIsLowPerf] = useState(false);
    
    // 2. High-freq telemetry (Using a ref to avoid context re-render loops if needed, 
    // but we'll use state for individual component reactivity)
    const [telemetry, setTelemetry] = useState({ cpu: 0, ram: 45, battery: null });
    
    // 3. Batched Telemetry Update (Throttle to 2Hz for UI sanity)
    const lastUpdate = useRef(0);
    const telemetryBuffer = useRef(null);

    const updateTelemetry = useCallback((newTelemetry) => {
        telemetryBuffer.current = newTelemetry;
        const now = Date.now();
        
        if (now - lastUpdate.current > 500) { // Max 2 updates per second
            setTelemetry(prev => ({ ...prev, ...telemetryBuffer.current }));
            lastUpdate.current = now;
        }
    }, []);

    // 4. Global Cognitive Flags
    const [isSpeaking, setIsSpeaking] = useState(false);
    const [audioLevel, setAudioLevel] = useState(0);

    const updateAudioLevel = useCallback((level) => {
        setAudioLevel(level);
    }, []);

    return (
        <PerformanceContext.Provider value={{ 
            isLowPerf, 
            setIsLowPerf,
            telemetry,
            updateTelemetry,
            isSpeaking,
            setIsSpeaking,
            audioLevel,
            updateAudioLevel
        }}>
            {children}
        </PerformanceContext.Provider>
    );
};
