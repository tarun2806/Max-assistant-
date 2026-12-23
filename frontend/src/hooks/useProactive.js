import { useState, useRef, useCallback } from 'react';
import axios from 'axios';

/**
 * Integrates authenticated Phase 10 Proactive Intelligence endpoints (/proactive/*).
 * Suggestions are strictly separated from task execution; approval is always explicit.
 */
export function useProactive(apiBaseUrl) {
    const [status, setStatus] = useState(null);
    const [insights, setInsights] = useState([]);
    const [preview, setPreview] = useState(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(null);
    const busyRef = useRef(false);

    const refreshProactive = useCallback(async () => {
        if (busyRef.current) return;
        busyRef.current = true;
        setLoading(true);
        setError(null);
        try {
            const [stRes, inRes] = await Promise.all([
                axios.get(`${apiBaseUrl}/proactive/status`, { timeout: 10000 }),
                axios.get(`${apiBaseUrl}/proactive/insights`, { timeout: 10000 }),
            ]);
            setStatus(stRes.data || null);
            setInsights(inRes.data?.insights || []);
        } catch (err) {
            const code = err?.response?.status;
            if (code === 401 || code === 403) {
                setError('Authentication required to access proactive intelligence.');
            } else {
                setError(err?.response?.data?.detail || 'Proactive intelligence unavailable.');
            }
        } finally {
            setLoading(false);
            busyRef.current = false;
        }
    }, [apiBaseUrl]);

    const updatePrefs = useCallback(async (updates) => {
        setError(null);
        try {
            await axios.put(`${apiBaseUrl}/proactive/preferences`, updates, { timeout: 10000 });
            await refreshProactive();
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to update proactive preferences.');
        }
    }, [apiBaseUrl, refreshProactive]);

    const evaluateNow = useCallback(async () => {
        setError(null);
        try {
            await axios.post(`${apiBaseUrl}/proactive/evaluate`, {}, { timeout: 10000 });
            await refreshProactive();
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to evaluate insights.');
        }
    }, [apiBaseUrl, refreshProactive]);

    const dismissInsight = useCallback(async (insightId) => {
        setError(null);
        try {
            await axios.post(`${apiBaseUrl}/proactive/insights/${insightId}/dismiss`, {}, { timeout: 10000 });
            setPreview((prev) => (prev?.insight_id === insightId ? null : prev));
            await refreshProactive();
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to dismiss insight.');
        }
    }, [apiBaseUrl, refreshProactive]);

    const snoozeInsight = useCallback(async (insightId, durationS = 1800) => {
        setError(null);
        try {
            await axios.post(`${apiBaseUrl}/proactive/insights/${insightId}/snooze`, { duration_s: durationS }, { timeout: 10000 });
            await refreshProactive();
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to snooze insight.');
        }
    }, [apiBaseUrl, refreshProactive]);

    const markUseful = useCallback(async (insightId) => {
        setError(null);
        try {
            await axios.post(`${apiBaseUrl}/proactive/insights/${insightId}/useful`, {}, { timeout: 10000 });
            await refreshProactive();
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to record feedback.');
        }
    }, [apiBaseUrl, refreshProactive]);

    const previewTask = useCallback(async (insightId) => {
        setError(null);
        try {
            const res = await axios.get(`${apiBaseUrl}/proactive/insights/${insightId}/preview-task`, { timeout: 10000 });
            setPreview(res.data || null);
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to preview proposed task.');
        }
    }, [apiBaseUrl]);

    const approveTask = useCallback(async (insightId) => {
        setError(null);
        try {
            const res = await axios.post(`${apiBaseUrl}/proactive/insights/${insightId}/approve-task`, {}, { timeout: 20000 });
            setPreview(null);
            await refreshProactive();
            return res.data?.task || null;
        } catch (err) {
            setError(err?.response?.data?.detail || 'Failed to approve proposed task.');
            return null;
        }
    }, [apiBaseUrl, refreshProactive]);

    return {
        status,
        insights,
        preview,
        setPreview,
        loading,
        error,
        refreshProactive,
        updatePrefs,
        evaluateNow,
        dismissInsight,
        snoozeInsight,
        markUseful,
        previewTask,
        approveTask,
    };
}

export default useProactive;
