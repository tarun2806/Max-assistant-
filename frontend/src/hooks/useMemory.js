import { useState, useRef, useEffect, useCallback } from 'react';
import axios from 'axios';

/**
 * Integrates authenticated Personal Memory API endpoints (/memory/*).
 * Includes AbortController stale-response protection, in-flight action guard,
 * inline editing, and explicit confirmation for destructive deletes.
 */
export function useMemory(apiBaseUrl) {
    const [memoryStatus, setMemoryStatus] = useState({ enabled: false, encrypted: false, key_source: 'unknown', count: 0 });
    const [memories, setMemories] = useState([]);
    const [query, setQuery] = useState('');
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(null);
    const [clearToken, setClearToken] = useState(null);
    const abortRef = useRef(null);

    useEffect(() => () => {
        if (abortRef.current) abortRef.current.abort();
    }, []);

    const refreshMemory = useCallback(async (searchQuery = '') => {
        if (abortRef.current) abortRef.current.abort();
        const controller = new AbortController();
        abortRef.current = controller;

        setLoading(true);
        setError(null);
        try {
            const [stRes, listRes] = await Promise.all([
                axios.get(`${apiBaseUrl}/memory/status`, { signal: controller.signal, timeout: 10000 }),
                axios.get(`${apiBaseUrl}/memory`, {
                    params: searchQuery.trim() ? { q: searchQuery.trim() } : {},
                    signal: controller.signal,
                    timeout: 10000,
                }),
            ]);
            if (abortRef.current === controller) {
                setMemoryStatus(stRes.data || {});
                setMemories(listRes.data?.memories || []);
            }
        } catch (err) {
            if (!axios.isCancel(err) && err?.code !== 'ERR_CANCELED') {
                setError(err?.response?.data?.detail || 'Failed to load memory.');
            }
        } finally {
            if (abortRef.current === controller) {
                setLoading(false);
                abortRef.current = null;
            }
        }
    }, [apiBaseUrl]);

    const addMemory = useCallback(async (content, category = 'note') => {
        if (loading) return false;
        setError(null);
        try {
            await axios.post(`${apiBaseUrl}/memory`, { content, category }, { timeout: 10000 });
            await refreshMemory(query);
            return true;
        } catch (err) {
            setError(err?.response?.data?.detail || 'Could not save memory.');
            return false;
        }
    }, [apiBaseUrl, loading, query, refreshMemory]);

    const updateMemory = useCallback(async (id, content) => {
        if (loading || !id || !content?.trim()) return false;
        setError(null);
        try {
            await axios.put(`${apiBaseUrl}/memory/${id}`, { content: content.trim() }, { timeout: 10000 });
            await refreshMemory(query);
            return true;
        } catch (err) {
            setError(err?.response?.data?.detail || 'Could not update memory.');
            return false;
        }
    }, [apiBaseUrl, loading, query, refreshMemory]);

    const deleteMemory = useCallback(async (id) => {
        if (loading || !id) return;
        setError(null);
        try {
            await axios.delete(`${apiBaseUrl}/memory/${id}`, { timeout: 10000 });
            await refreshMemory(query);
        } catch (err) {
            setError(err?.response?.data?.detail || 'Could not delete memory.');
        }
    }, [apiBaseUrl, loading, query, refreshMemory]);

    const toggleMemory = useCallback(async () => {
        if (loading) return;
        setError(null);
        try {
            await axios.post(`${apiBaseUrl}/memory/toggle`, { enabled: !memoryStatus.enabled }, { timeout: 10000 });
            await refreshMemory(query);
        } catch (err) {
            setError(err?.response?.data?.detail || 'Could not toggle memory.');
        }
    }, [apiBaseUrl, loading, memoryStatus.enabled, query, refreshMemory]);

    const requestClearAll = useCallback(async () => {
        if (loading) return;
        setError(null);
        try {
            const res = await axios.post(`${apiBaseUrl}/memory/clear`, { confirmation_token: clearToken }, { timeout: 10000 });
            if (res.data?.state === 'awaiting_approval' && res.data?.confirmation_token) {
                setClearToken(res.data.confirmation_token);
            } else {
                setClearToken(null);
                await refreshMemory('');
            }
        } catch (err) {
            setError(err?.response?.data?.detail || 'Could not clear memories.');
            setClearToken(null);
        }
    }, [apiBaseUrl, clearToken, loading, refreshMemory]);

    const cancelClearAll = useCallback(() => setClearToken(null), []);

    return {
        memoryStatus,
        memories,
        query,
        setQuery,
        loading,
        error,
        clearToken,
        refreshMemory,
        addMemory,
        updateMemory,
        deleteMemory,
        toggleMemory,
        requestClearAll,
        cancelClearAll,
    };
}

export default useMemory;
