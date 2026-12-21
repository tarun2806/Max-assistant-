import { useState, useCallback } from 'react';

// Authoritative states defined by the System Kernel State Machine
export const KERNEL_STATES = {
    BOOTING: 'BOOTING',
    CONNECTING: 'CONNECTING',
    READY: 'READY',
    IDLE: 'IDLE',
    THINKING: 'THINKING',
    EXECUTING: 'EXECUTING',
    DEGRADED: 'DEGRADED',
    ERROR: 'ERROR',
    RECOVERING: 'RECOVERING',
    SHUTTING_DOWN: 'SHUTTING_DOWN',
    DIAGNOSTIC: 'DIAGNOSTIC',
    SPEAKING: 'SPEAKING', // UI-only extension
};

export const useAssistantState = () => {
    const [state, setState] = useState(KERNEL_STATES.BOOTING); 

    // Authoritative state updater - backend has full control
    const updateKernelState = useCallback((newState) => {
        if (KERNEL_STATES[newState]) {
            setState(prev => {
                if (prev !== newState) {
                    console.log(`🔄 UI State Transition: ${prev} → ${newState}`);
                }
                return newState;
            });
        } else {
            console.warn(`⚠️ Invalid state received: ${newState}`);
        }
    }, []);

    return { 
        state, 
        updateKernelState
    };
};
