import { useState, useRef, useCallback } from 'react';
import axios from 'axios';

/**
 * Integrates authenticated Phase 9 System Intelligence endpoints (/system/*).
 * Displays only real backend measurements and honest unavailable/permission states.
 */
export function useSystemIntel(apiBaseUrl) {
    const [overview, setOverview] = useState(null);
    const [notifPrefs, setNotifPrefs] = useState(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(null);
    const busyRef = useRef(false);

    const refreshSystem = useCallback(async (force = false) => {
        if (busyRef.current) return;
        busyRef.current = true;
        setLoading(true);
        setError(null);
        try {
            const [ovRes, npRes] = await Promise.all([
                axios.get(`${apiBaseUrl}/system/overview`, { params: { force }, timeout: 10000 }),
                axios.get(`${apiBaseUrl}/system/notifications/preferences`, { timeout: 10000 }),
            ]);
            setOverview(ovRes.data || null);
            setNotifPrefs(npRes.data || null);
        } catch (err) {
            const status = err?.response?.status;
            if (status === 401 || status === 403) {
                setError('Authentication required to read system intelligence.');
            } else {
                setError(err?.response?.data?.detail || 'System intelligence unavailable.');
            }
        } finally {
            setLoading(false);
            busyRef.current = false;
        }
    }, [apiBaseUrl]);

    const toggleMonitoring = useCallback(async () => {
        setError(null);
        const isActive = Boolean(overview?.monitoring_active);
        const endpoint = isActive ? '/system/monitoring/stop' : '/system/monitoring/start';
        try {
            await axios.post(`${apiBaseUrl}${endpoint}`, {}, { timeout: 10000 });
            await refreshSystem(true);
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to update monitoring state.');
        }
    }, [apiBaseUrl, overview, refreshSystem]);

    const updateSystemPrefs = useCallback(async (updates) => {
        setError(null);
        try {
            await axios.put(`${apiBaseUrl}/system/preferences`, updates, { timeout: 10000 });
            await refreshSystem(true);
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to update system preferences.');
        }
    }, [apiBaseUrl, refreshSystem]);

    const updateNotifPrefs = useCallback(async (updates) => {
        setError(null);
        try {
            const res = await axios.put(`${apiBaseUrl}/system/notifications/preferences`, updates, { timeout: 10000 });
            setNotifPrefs(res.data || null);
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to update notification preferences.');
        }
    }, [apiBaseUrl]);

    return {
        overview,
        notifPrefs,
        loading,
        error,
        refreshSystem,
        toggleMonitoring,
        updateSystemPrefs,
        updateNotifPrefs,
    };
}

export default useSystemIntel;
