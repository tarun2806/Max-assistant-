import { useState, useEffect, useCallback } from 'react';
import axios from 'axios';

/**
 * Consumes backend /voice/status and controls /voice/mute, /voice/stop, /voice/interrupt.
 * Never simulates working microphone capture or background browser wake-word listening.
 */
export function useVoiceStatus(apiBaseUrl) {
    const [voiceState, setVoiceState] = useState({
        available: false,
        state: 'IDLE',
        muted: false,
        session_id: null,
        last_error: null,
    });

    const refresh = useCallback(async () => {
        try {
            const res = await axios.get(`${apiBaseUrl}/voice/status`, { timeout: 2500 });
            if (res.data) setVoiceState(res.data);
        } catch {
            setVoiceState(prev => ({
                ...prev,
                available: false,
                last_error: 'Voice status unavailable',
            }));
        }
    }, [apiBaseUrl]);

    const applyWsVoiceState = useCallback((payload) => {
        if (!payload || typeof payload !== 'object') return;
        setVoiceState(prev => ({
            ...prev,
            available: true,
            state: payload.state || prev.state,
            muted: typeof payload.muted === 'boolean' ? payload.muted : prev.muted,
            session_id: payload.session_id || prev.session_id,
        }));
    }, []);

    const startVoice = useCallback(async () => {
        try {
            const res = await axios.post(`${apiBaseUrl}/voice/start`, {}, { timeout: 5000 });
            if (res.data) {
                setVoiceState(prev => ({ ...prev, ...res.data, available: true, last_error: null }));
            }
        } catch (err) {
            const detail = err?.response?.data?.detail || 'Unable to start voice listening';
            setVoiceState(prev => ({ ...prev, last_error: detail }));
        }
    }, [apiBaseUrl]);

    const toggleMute = useCallback(async () => {
        try {
            const nextMuted = !voiceState.muted;
            const res = await axios.post(`${apiBaseUrl}/voice/mute`, { muted: nextMuted }, { timeout: 2500 });
            if (res.data) setVoiceState(prev => ({ ...prev, ...res.data, available: true }));
        } catch {
            setVoiceState(prev => ({ ...prev, last_error: 'Unable to update mute state' }));
        }
    }, [apiBaseUrl, voiceState.muted]);

    const stopVoice = useCallback(async () => {
        try {
            const res = await axios.post(`${apiBaseUrl}/voice/stop`, {}, { timeout: 2500 });
            if (res.data) setVoiceState(prev => ({ ...prev, ...res.data, available: true }));
        } catch {
            setVoiceState(prev => ({ ...prev, last_error: 'Unable to stop voice session' }));
        }
    }, [apiBaseUrl]);

    const interruptVoice = useCallback(async () => {
        try {
            const res = await axios.post(`${apiBaseUrl}/voice/interrupt`, {}, { timeout: 2500 });
            if (res.data) setVoiceState(prev => ({ ...prev, ...res.data, available: true }));
        } catch {
            setVoiceState(prev => ({ ...prev, last_error: 'Unable to interrupt voice session' }));
        }
    }, [apiBaseUrl]);

    useEffect(() => {
        let active = true;
        axios.get(`${apiBaseUrl}/voice/status`, { timeout: 2500 })
            .then((res) => {
                if (active && res.data) setVoiceState(res.data);
            })
            .catch(() => {
                if (active) {
                    setVoiceState(prev => ({
                        ...prev,
                        available: false,
                        last_error: 'Voice status unavailable',
                    }));
                }
            });
        return () => {
            active = false;
        };
    }, [apiBaseUrl]);

    return {
        voiceState,
        refresh,
        applyWsVoiceState,
        startVoice,
        toggleMute,
        stopVoice,
        interruptVoice,
    };
}

export default useVoiceStatus;
